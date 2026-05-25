import sys
import os
import json
import subprocess
from openai import OpenAI
from dotenv import load_dotenv

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.stderr.reconfigure(encoding='utf-8', errors='replace')

load_dotenv()

# Konfiguriere den OpenAI Client für die NVIDIA API (Llama)
NVIDIA_API_KEY = os.getenv("NVIDIA_LLAMA_API_KEY")
llama_client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=NVIDIA_API_KEY
)

# Konfiguriere den OpenAI Client für die Groq API (Whisper)
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=GROQ_API_KEY
)

def _get_duration(ffmpeg_path: str, filepath: str) -> float:
    """Liest die Dauer aus FFmpeg-stderr (kein ffprobe nötig)."""
    import re
    try:
        r = subprocess.run(
            [ffmpeg_path, '-i', filepath],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
        err = r.stderr.decode('utf-8', errors='replace')
        m = re.search(r'Duration:\s*(\d+):(\d+):(\d+\.\d+)', err)
        if m:
            h, mn, s = m.groups()
            return int(h) * 3600 + int(mn) * 60 + float(s)
    except Exception as e:
        print(f"Duration-Parse Fehler: {e}")
    return 9999.0


def _transcribe_chunk(audio_path: str, chunk_start: float) -> list:
    """Schickt einen Audio-Chunk an Groq und gibt Segmente mit korrigierten Zeiten zurück."""
    import time as _time
    for attempt in range(3):
        try:
            with open(audio_path, 'rb') as f:
                transcription = groq_client.audio.transcriptions.create(
                    file=(os.path.basename(audio_path), f.read()),
                    model='whisper-large-v3',
                    response_format='verbose_json'
                )
            segments = []
            for seg in transcription.segments:
                text = seg.text.strip()
                if text:
                    segments.append({
                        'start': seg.start + chunk_start,
                        'end':   seg.end   + chunk_start,
                        'text':  text,
                        'words': []
                    })
            return segments
        except Exception as e:
            print(f"Groq Fehler (Versuch {attempt+1}/3): {e}")
            if attempt < 2:
                _time.sleep(5)
            else:
                raise
    return []


def transcribe_video(filepath: str):
    """
    Transkribiert das Video über die Groq Whisper API.
    Lange Videos werden in 5-Minuten-Chunks aufgeteilt.
    """
    import subprocess
    import uuid

    ffmpeg = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.venv', 'Scripts', 'ffmpeg.exe')

    duration = _get_duration(ffmpeg, filepath)
    CHUNK_SIZE = 300  # 5 Minuten pro Chunk → max ~6 MB bei 64kbps
    chunk_starts = [i for i in range(0, int(duration), CHUNK_SIZE)]

    print(f"Transkribiere '{filepath}' ({duration:.0f}s) in {len(chunk_starts)} Chunk(s)...")

    transcript_data = []
    full_text       = ""

    for idx, chunk_start in enumerate(chunk_starts):
        chunk_duration = min(CHUNK_SIZE, duration - chunk_start)
        uid        = str(uuid.uuid4())[:8]
        audio_path = os.path.join('downloads', f'chunk{idx}_{uid}.mp3')

        print(f"[Chunk {idx+1}/{len(chunk_starts)}] {chunk_start:.0f}s - {chunk_start+chunk_duration:.0f}s")

        # -ss nach -i = langsamer aber akkurater, produziert keine leeren Chunks
        result = subprocess.run([
            ffmpeg, '-y',
            '-i', filepath,
            '-ss', str(chunk_start),
            '-t', str(chunk_duration),
            '-vn', '-acodec', 'libmp3lame', '-ar', '16000', '-ac', '1', '-b:a', '64k',
            audio_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        file_size = os.path.getsize(audio_path) if os.path.exists(audio_path) else 0
        if result.returncode != 0 or file_size < 1000:
            err = result.stderr.decode('utf-8', errors='replace')
            print(f"FFmpeg Chunk-Fehler (Code {result.returncode}, {file_size}B): {err[:300]}")
            if os.path.exists(audio_path):
                os.remove(audio_path)
            continue  # Chunk überspringen, weiter mit nächstem

        try:
            segments = _transcribe_chunk(audio_path, chunk_start)
            transcript_data.extend(segments)
            full_text += ' '.join(s['text'] for s in segments) + ' '
        finally:
            try:
                if os.path.exists(audio_path):
                    os.remove(audio_path)
            except Exception as e:
                print(f"Konnte {audio_path} nicht loeschen: {e}")

    print(f"Transkription abgeschlossen: {len(transcript_data)} Segmente")
    return transcript_data, full_text.strip()

def _suggested_highlight_count(video_duration: float) -> int:
    """Wie viele Highlights soll das LLM suchen, abhängig von der Videolänge."""
    if video_duration < 180:    return 1   # < 3 min
    if video_duration < 360:    return 2   # 3-6 min
    if video_duration < 720:    return 3   # 6-12 min
    if video_duration < 1200:   return 5   # 12-20 min
    if video_duration < 1800:   return 7   # 20-30 min
    if video_duration < 3600:   return 9   # 30-60 min
    return 12                              # 1h+


def find_highlight(transcript_data: list):
    """
    Sendet das Transkript (mit Zeiten) an Llama 3 via NVIDIA API,
    um die besten viralen Clips zu finden. Anzahl skaliert mit Videolänge.
    """
    # Videodauer aus dem letzten Segment ableiten
    video_duration = transcript_data[-1]['end'] if transcript_data else 0
    max_highlights = _suggested_highlight_count(video_duration)

    transcript_text_with_times = ""
    for seg in transcript_data:
        transcript_text_with_times += f"[{seg['start']:.1f} - {seg['end']:.1f}] {seg['text']}\n"

    prompt = f"""
Du bist ein erstklassiger Social Media Producer für TikTok und YouTube Shorts.
Das Video ist {video_duration:.0f} Sekunden lang.

Deine Aufgabe: Finde die viralsten Ausschnitte im Video-Transkript.
- Suche **bis zu {max_highlights} Highlights** – aber nur, wenn sie WIRKLICH viral-tauglich sind.
- Lieber WENIGER und stärkere Highlights als viele schwache. Qualität schlägt Quantität.

WICHTIGE REGELN FÜR EINEN VIRALEN CLIP:
1. **DER HOOK (Die ersten 3-5 Sekunden):** Das ist das absolute Wichtigste! Der Ausschnitt MUSS mit einem extrem starken Satz beginnen. Gute Hooks sind:
   - Kontroverse oder völlig unerwartete Aussagen
   - Sehr persönliche, emotionale Einblicke oder Geständnisse
   - Starke offene Fragen, die Neugier wecken
   - "Storytelling"-Einstiege ("Hier ist der wahre Grund, warum...")
   Vermeide unbedingt langweilige Begrüßungen ("Hallo zusammen", "Also..."), langsames Aufbauen oder fehlenden Kontext.
2. **LÄNGE:** Jeder Ausschnitt muss das Potenzial für eine 60-90-sekündige, packende Story haben.
3. **KONTEXT:** Der Clip muss für einen neuen Zuschauer in sich geschlossen absolut Sinn ergeben.
4. **ÜBERSCHNEIDUNGEN:** Die Ausschnitte dürfen sich nicht überschneiden.
5. **VERTEILUNG:** Verteile die Highlights über das ganze Video – nicht alle aus dem ersten Drittel.

Transkript:
{transcript_text_with_times}

Antworte AUSSCHLIESSLICH im JSON-Format. Beispiel mit 2 Highlights – du kannst zwischen 1 und {max_highlights} liefern:
{{
  "highlights": [
    {{
      "start_time": 12.5,
      "end_time": 75.0,
      "hook_quote": "Der genaue Satz im Transkript, der den Hook bildet.",
      "reasoning": "Warum dieser spezielle Hook die Zuschauer sofort fesselt.",
      "title": "BOMBASTISCHER Viraler Titel 🚀 (1-2 Emojis) und exakt 5 reichweitenstarke Hashtags am Ende"
    }}
  ]
}}
"""

    print(f"Sende Transkript an Llama 3.3 70B (Video {video_duration:.0f}s, suche bis zu {max_highlights} Highlights)...")
    # Tokens skalieren mit erwarteter Anzahl: ~250 Tokens pro Highlight
    max_tokens = 400 + max_highlights * 250
    try:
        completion = llama_client.chat.completions.create(
            model="meta/llama-3.3-70b-instruct",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=max_tokens,
            response_format={"type": "json_object"}
        )
        
        response_text = completion.choices[0].message.content
        result = json.loads(response_text)
        
        highlights = result.get("highlights", [])
        
        for i, h in enumerate(highlights):
            start_time = float(h['start_time'])
            end_time   = float(h['end_time'])

            MIN_DURATION = 60.0
            MAX_DURATION = 90.0

            # 1) Start auf einen Segment-ANFANG snappen (nie mitten im Satz beginnen)
            #    – nimm das Segment, das den gewünschten start_time enthält oder danach beginnt
            snapped_start = start_time
            for seg in transcript_data:
                if seg['start'] <= start_time <= seg['end']:
                    # start_time liegt mitten in einem Segment → an dessen Anfang snappen
                    snapped_start = seg['start']
                    break
                if seg['start'] > start_time:
                    snapped_start = seg['start']
                    break
            start_time = max(0.0, snapped_start - 0.3)  # 300ms Puffer für saubere Anfänge

            # 2) Auf mindestens 60s verlängern – immer am Segment-Ende stoppen
            if (end_time - start_time) < MIN_DURATION:
                target_end = start_time + MIN_DURATION
                for seg in transcript_data:
                    if seg['end'] >= target_end:
                        end_time = seg['end']
                        break
                if end_time < target_end and len(transcript_data) > 0:
                    end_time = transcript_data[-1]['end']

            # 3) Auf maximal 90s kürzen – nächstes Segment-Ende davor wählen
            if (end_time - start_time) > MAX_DURATION:
                target_end = start_time + MAX_DURATION
                # Suche das größte Segment-Ende ≤ target_end (statt erst eines danach)
                best_end = None
                for seg in transcript_data:
                    if seg['end'] <= target_end and seg['end'] > start_time:
                        best_end = seg['end']
                    elif seg['end'] > target_end:
                        break
                end_time = best_end if best_end else target_end

            # 4) End-Snap: niemals mitten im Wort enden – auf nächstes Segment-Ende justieren
            for seg in transcript_data:
                if seg['start'] < end_time <= seg['end']:
                    end_time = seg['end']  # bis zum Ende des aktuellen Satzes
                    break

            h['start_time'] = start_time
            h['end_time']   = end_time

            print(f"Highlight {i+1}: {start_time:.1f}s → {end_time:.1f}s (Dauer: {end_time - start_time:.1f}s, snapped)")
            # UnicodeEncodeError verhindern bei Emojis im Terminal
            safe_title = str(h.get('title', 'Kein Titel')).encode('ascii', 'ignore').decode()
            print(f"Titel: {safe_title}")
        
        return highlights
        
    except Exception as e:
        print(f"Fehler bei der Llama-Analyse: {e}")
        return None

if __name__ == "__main__":
    # Test
    print("Führe dies als Modul in main.py aus.")
