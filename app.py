import sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.stderr.reconfigure(encoding='utf-8', errors='replace')

from flask import Flask, render_template, request, jsonify, send_from_directory
import os
import json
import threading
import uuid
from dotenv import load_dotenv

# Importiere unsere Module
from downloader import download_youtube_video
from analyzer import transcribe_video, find_highlight
from video_editor import create_short

load_dotenv()

app = Flask(__name__)
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_SHORTS_DIR = os.path.join(_BASE_DIR, 'shorts')
os.makedirs(_SHORTS_DIR, exist_ok=True)
app.config['SHORTS_FOLDER'] = _SHORTS_DIR

# Job-Queue für asynchrone Generierung
jobs = {}
jobs_lock = threading.Lock()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/shorts/<path:filename>')
def serve_video(filename):
    return send_from_directory(app.config['SHORTS_FOLDER'], filename)

def _run_generation(job_id: str, youtube_url: str):
    """Läuft im Background-Thread. Aktualisiert jobs[job_id] mit Status."""
    def update(phase):
        with jobs_lock:
            jobs[job_id]["phase"] = phase
        print(f"[Job {job_id[:8]}] {phase}")

    try:
        update("Lade Video herunter...")
        video_info = download_youtube_video(youtube_url)
        if not video_info:
            with jobs_lock:
                jobs[job_id] = {"status": "error", "error": "Fehler beim Download des Videos."}
            return

        update("Transkribiere Audio mit Groq Whisper...")
        transcript_data, full_text = transcribe_video(video_info['filepath'])
        if not transcript_data:
            with jobs_lock:
                jobs[job_id] = {"status": "error", "error": "Fehler bei der Transkription."}
            return

        update("Llama 3 analysiert die besten Highlights...")
        highlights = find_highlight(transcript_data)
        if not highlights:
            with jobs_lock:
                jobs[job_id] = {"status": "error", "error": "Konnte keine Highlights finden."}
            return

        # Video-ID als Präfix → eindeutige Dateinamen pro Video, keine Überschreibungen
        video_id = video_info.get('id', job_id[:8])
        # Nur alphanumerische Zeichen erlaubt (Sicherheit für Dateinamen)
        safe_prefix = ''.join(c for c in video_id if c.isalnum() or c in '-_')[:20]

        generated_shorts = []
        for i, h in enumerate(highlights):
            update(f"Rendere Short {i+1} von {len(highlights)}...")
            short_path = create_short(
                video_info['filepath'], transcript_data, h,
                index=i+1, prefix=safe_prefix, output_dir=_SHORTS_DIR
            )
            if short_path:
                # video_url relativ zu /shorts/ ableiten (nur Dateiname)
                filename = os.path.basename(short_path)
                generated_shorts.append({
                    "title": h.get("title", f"Highlight {i+1}"),
                    "hook_quote": h.get("hook_quote", ""),
                    "reasoning": h.get("reasoning", ""),
                    "video_url": f"/shorts/{filename}"
                })

        # Library aktualisieren
        library_file = os.path.join(_SHORTS_DIR, 'library.json')
        library_data = []
        if os.path.exists(library_file):
            try:
                with open(library_file, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
                    if content:
                        library_data = json.loads(content)
            except Exception as e:
                print(f"[Warnung] library.json defekt: {e}")

        for s in generated_shorts:
            library_data.append({
                "video_url": s["video_url"],
                "title": s["title"],
                "hook_quote": s["hook_quote"],
                "reasoning": s["reasoning"],
                "created_at": datetime.now().isoformat()
            })

        with open(library_file, 'w', encoding='utf-8') as f:
            json.dump(library_data, f, ensure_ascii=False, indent=2)

        with jobs_lock:
            jobs[job_id] = {"status": "done", "result": {"shorts": generated_shorts}}

    except Exception as e:
        import traceback
        traceback.print_exc()
        with jobs_lock:
            jobs[job_id] = {"status": "error", "error": str(e)}


@app.route('/api/generate', methods=['POST'])
def generate():
    data = request.json
    youtube_url = data.get('url')
    if not youtube_url:
        return jsonify({"error": "Keine URL angegeben."}), 400

    job_id = str(uuid.uuid4())
    with jobs_lock:
        jobs[job_id] = {"status": "running", "phase": "Starte...", "result": None, "error": None}

    thread = threading.Thread(target=_run_generation, args=(job_id, youtube_url), daemon=True)
    thread.start()

    print(f"[API] Job {job_id[:8]} gestartet für: {youtube_url}")
    return jsonify({"job_id": job_id})


@app.route('/api/status/<job_id>', methods=['GET'])
def get_status(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job nicht gefunden"}), 404
    return jsonify(job)

@app.route('/api/library', methods=['GET'])
def get_library():
    library_file = os.path.join(_SHORTS_DIR, 'library.json')
    if not os.path.exists(library_file):
        return jsonify({"shorts": []})

    try:
        library_data = []
        with open(library_file, 'r', encoding='utf-8') as f:
            content = f.read().strip()
            if content:
                library_data = json.loads(content)

        # Filtere Einträge, deren Video-Datei gelöscht wurde
        valid_shorts = []
        for s in library_data:
            # Dateiname aus URL extrahieren, gegen absoluten Shorts-Ordner prüfen
            filename = s["video_url"].lstrip('/').replace('shorts/', '', 1)
            if os.path.exists(os.path.join(_SHORTS_DIR, filename)):
                valid_shorts.append(s)
                
        # Wenn wir bereinigt haben, speichern wir die bereinigte Liste zurück
        if len(valid_shorts) != len(library_data):
            with open(library_file, 'w', encoding='utf-8') as f:
                json.dump(valid_shorts, f, ensure_ascii=False, indent=2)
                
        # Sortiere nach neuestem zuerst
        valid_shorts.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return jsonify({"shorts": valid_shorts})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

from apscheduler.schedulers.background import BackgroundScheduler
from datetime import datetime

# Starte den Scheduler im Hintergrund
scheduler = BackgroundScheduler()
scheduler.start()

def execute_scheduled_upload(platform, local_path, title):
    """Wird vom Scheduler zum gewünschten Zeitpunkt aufgerufen"""
    from uploader import upload_to_tiktok, upload_to_instagram
    print(f"\n[Scheduler] Führe geplanten Upload aus: {platform} - {title}")
    if platform == 'tiktok':
        upload_to_tiktok(local_path, title)
    elif platform == 'instagram':
        upload_to_instagram(local_path, title)

@app.route('/api/upload', methods=['POST'])
def upload():
    from datetime import timedelta
    data = request.json
    video_url = data.get('video_url')
    platform = data.get('platform')
    title = data.get('title', 'Neues Short! #viral')
    schedule_time_str = data.get('schedule_time')  # z.B. "2026-05-10T14:30"

    if not video_url:
        return jsonify({"error": "Keine Video-URL angegeben."}), 400

    filename = video_url.lstrip('/').replace('shorts/', '', 1)
    local_path = os.path.join(_SHORTS_DIR, filename)
    if not os.path.exists(local_path):
        return jsonify({"error": "Video existiert lokal nicht."}), 404

    # Schedule-String parsen
    run_date = None
    if schedule_time_str:
        try:
            run_date = datetime.strptime(schedule_time_str, '%Y-%m-%dT%H:%M')
        except Exception as e:
            return jsonify({"error": f"Datum-Format ungültig: {e}"}), 400
        now = datetime.now()
        if run_date < now:
            return jsonify({"error": "Das geplante Datum liegt in der Vergangenheit!"}), 400

    from uploader import upload_to_tiktok, upload_to_instagram

    # ─── TIKTOK: nutzt TikTok-eigenes Scheduling ───
    if platform == 'tiktok':
        if run_date:
            # TikTok-Constraints: min 20 Minuten Zukunft, max 10 Tage
            now = datetime.now()
            if run_date < now + timedelta(minutes=20):
                return jsonify({"error": "TikTok-Scheduling: Termin muss mindestens 20 Minuten in der Zukunft liegen."}), 400
            if run_date > now + timedelta(days=10):
                return jsonify({"error": "TikTok-Scheduling: Termin darf maximal 10 Tage in der Zukunft liegen."}), 400
        result = upload_to_tiktok(local_path, title, schedule=run_date)

    # ─── INSTAGRAM: kein natives Scheduling, weiter mit APScheduler ───
    elif platform == 'instagram':
        if run_date:
            scheduler.add_job(
                execute_scheduled_upload,
                'date',
                run_date=run_date,
                args=[platform, local_path, title]
            )
            return jsonify({"message": f"Instagram-Upload eingeplant für: {run_date.strftime('%d.%m.%Y %H:%M')} Uhr!"})
        result = upload_to_instagram(local_path, title)

    else:
        return jsonify({"error": "Unbekannte Plattform."}), 400

    if result.get('success'):
        return jsonify({"message": result.get('message')})
    else:
        return jsonify({"error": result.get('error')}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000, use_reloader=False)
