import json
import os
import subprocess
import time
from datetime import timedelta

def srt_time_format(seconds: float) -> str:
    """Konvertiert Sekunden in das SRT Zeitformat (HH:MM:SS,mmm)"""
    td = timedelta(seconds=seconds)
    # timedelta string is like "0:00:12.345000"
    td_str = str(td)
    # padding if hours is single digit
    if len(td_str.split(':')[0]) == 1:
        td_str = "0" + td_str
    # Replace dot with comma for milliseconds, and truncate to 3 digits
    if "." in td_str:
        time_part, ms_part = td_str.split('.')
        ms_part = ms_part[:3].ljust(3, '0')
        return f"{time_part},{ms_part}"
    else:
        return f"{td_str},000"

import textwrap

def generate_srt(transcript_data: list, start_time: float, end_time: float, output_path: str):
    """
    Generiert TikTok-Style SRT-Datei (1-3 Wörter gleichzeitig).
    """
    lines = []
    index = 1
    
    for segment in transcript_data:
        if segment['end'] > start_time and segment['start'] < end_time:
            seg_start = max(0, segment['start'] - start_time)
            seg_end = segment['end'] - start_time
            if segment['end'] > end_time:
                seg_end = end_time - start_time
                
            text = segment['text'].strip()
            words = text.split()
            if not words:
                continue
                
            # Interpoliere die Zeit pro Wort
            word_duration = (seg_end - seg_start) / len(words)
            
            current_chunk = []
            current_start = seg_start
            
            for i, word in enumerate(words):
                current_chunk.append(word)
                
                # Breche nach 3 Wörtern ab oder wenn es das letzte Wort ist
                if len(current_chunk) >= 3 or i == len(words) - 1:
                    chunk_end = seg_start + (i + 1) * word_duration
                    
                    lines.append(str(index))
                    lines.append(f"{srt_time_format(current_start)} --> {srt_time_format(chunk_end)}")
                    lines.append(" ".join(current_chunk))
                    lines.append("")
                    index += 1
                    
                    current_start = chunk_end
                    current_chunk = []
            
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write("\n".join(lines))
    print(f"SRT Datei gespeichert: {output_path}")

def _get_video_dimensions(ffmpeg_path: str, video_path: str):
    """Liest (Breite, Höhe) aus FFmpeg-stderr (kein ffprobe nötig). Fallback: 1920x1080."""
    import re
    try:
        r = subprocess.run(
            [ffmpeg_path, '-i', video_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
        err = r.stderr.decode('utf-8', errors='replace')
        # "Stream #0:0(...): Video: ... yuv420p(tv, ...), 1920x1080 [SAR ..."
        m = re.search(r'Video:.*?\s(\d{3,5})x(\d{3,5})', err)
        if m:
            w, h = int(m.group(1)), int(m.group(2))
            print(f"Video-Auflösung erkannt: {w}x{h}")
            return w, h
    except Exception as e:
        print(f"Dimensions-Parse Fehler: {e}")
    print("Nehme 1920x1080 als Fallback an")
    return 1920, 1080


def _run(cmd, cwd=None):
    """Führt einen Befehl aus. Gibt (ok, fehlertext) zurück."""
    try:
        subprocess.run(
            cmd, check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            cwd=cwd
        )
        return True, ""
    except subprocess.CalledProcessError as e:
        msg = e.stderr.decode('utf-8', errors='replace') if e.stderr else str(e)
        return False, msg
    except Exception as e:
        return False, str(e)


def _has_video_stream(ffmpeg_path: str, video_path: str) -> bool:
    """Prüft ob die Datei einen Video-Stream enthält (sonst nur Audio = schwarzer Screen)."""
    import re
    try:
        r = subprocess.run(
            [ffmpeg_path, '-i', video_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
        err = r.stderr.decode('utf-8', errors='replace')
        return bool(re.search(r'Stream #\d+:\d+.*?: Video:', err))
    except Exception:
        return True  # bei Fehler optimistisch annehmen


def create_short(video_path: str, transcript_data: list, highlight_info: dict, index: int, output_dir: str = "shorts", prefix: str = ""):
    """
    Schneidet das Video, croppt es auf 9:16 und brennt Untertitel ein.
    Two-Pass: erst Video ohne Untertitel (garantiert sicher), dann Untertitel drüber.
    """
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    start_time = float(highlight_info['start_time'])
    end_time   = float(highlight_info['end_time'])

    # Hard-Cap: niemals länger als 90 Sekunden (Sicherheitsnetz falls analyzer cap versagt)
    if end_time - start_time > 90.0:
        print(f"[!] Highlight zu lang ({end_time - start_time:.0f}s) – kürze auf 90s")
        end_time = start_time + 90.0
    duration = end_time - start_time

    file_id     = f"{prefix}_{index}" if prefix else str(index)
    srt_path    = os.path.join(output_dir, f"temp_subtitles_{file_id}.srt")
    temp_path   = os.path.join(output_dir, f"temp_raw_{file_id}.mp4")
    output_path = os.path.join(output_dir, f"short_{file_id}.mp4")

    generate_srt(transcript_data, start_time, end_time, srt_path)

    _base_dir = os.path.dirname(os.path.abspath(__file__))
    ffmpeg_path = os.path.join(_base_dir, '.venv', 'Scripts', 'ffmpeg.exe')

    vid_w, vid_h = _get_video_dimensions(ffmpeg_path, video_path)

    rough_start = max(0, start_time - 10)
    exact_start = start_time - rough_start

    print(f"[Pass 1] Schneide Short {index} (Dauer: {duration:.1f}s, Quelle: {vid_w}x{vid_h} → 1080x1920 mit Blur-BG)")

    # Reels/Shorts-Look: Original voll sichtbar in der Mitte, drumherum unscharfer Hintergrund
    # vom selben Video. Nichts wird abgeschnitten, alles bleibt sichtbar.
    filter_complex = (
        "[0:v]split=2[bg][fg];"
        # Hintergrund: Video so skalieren dass es 1080x1920 komplett füllt, dann croppen + blurren
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=25[bg2];"
        # Vordergrund: Video auf Breite 1080 skalieren (Höhe automatisch, gerade Zahl)
        "[fg]scale=1080:-2[fg2];"
        # Vordergrund mittig auf Hintergrund legen
        "[bg2][fg2]overlay=(W-w)/2:(H-h)/2"
    )

    cmd_pass1 = [
        ffmpeg_path, "-y",
        "-ss", str(rough_start),
        "-i", video_path,
        "-ss", str(exact_start),
        "-t", str(duration),
        "-filter_complex", filter_complex,
        "-c:a", "aac", "-b:a", "192k",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
        temp_path
    ]
    ok, err = _run(cmd_pass1)
    if not ok:
        print(f"[Pass 1] FFmpeg fehlgeschlagen:\n{err}")
        return None
    if not _has_video_stream(ffmpeg_path, temp_path):
        print(f"[Pass 1] WARNUNG: Output hat keinen Video-Stream! Vermutlich Codec-Problem im Quellvideo.")
        return None
    print(f"[Pass 1] Erfolgreich: {temp_path}")

    # Pass 2: Untertitel einbrennen
    # WICHTIG: FFmpeg Subtitle-Filter kann Windows-Pfade mit ":" nicht parsen.
    # Lösung: subprocess cwd auf output_dir setzen, dann nur Dateinamen ohne Pfad nutzen.
    sub_style = "Alignment=2,FontSize=16,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=3,Bold=1,MarginV=100"
    srt_name      = os.path.basename(srt_path)               # "temp_subtitles_1.srt"
    temp_name     = os.path.basename(temp_path)              # "temp_raw_1.mp4"
    out_name      = os.path.basename(output_path)            # "short_1.mp4"
    abs_ffmpeg    = os.path.abspath(ffmpeg_path)
    cwd_abs       = os.path.abspath(output_dir)

    print(f"[Pass 2] Brenne Untertitel ein...")
    cmd_pass2 = [
        abs_ffmpeg, "-y",
        "-i", temp_name,
        "-vf", f"subtitles={srt_name}:force_style='{sub_style}'",
        "-c:a", "copy",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
        out_name
    ]
    ok, err = _run(cmd_pass2, cwd=cwd_abs)
    pass2_has_video = ok and _has_video_stream(ffmpeg_path, output_path)
    if pass2_has_video:
        print(f"[Pass 2] Short {index} mit Untertiteln: {output_path}")
    else:
        if not ok:
            print(f"[Pass 2] Subtitle-Filter fehlgeschlagen:\n{err}")
        else:
            print(f"[Pass 2] Output hat keinen Video-Stream – Subtitle-Filter hat alle Frames verworfen.")
        print("[Pass 2] Behalte Version ohne Untertitel.")
        try:
            if os.path.exists(output_path):
                os.remove(output_path)
            os.rename(temp_path, output_path)
        except Exception as e:
            print(f"Rename fehlgeschlagen: {e}")
            return None
        temp_path = None  # nicht mehr löschen

    # Aufräumen
    for path in [srt_path, temp_path]:
        if path is None:
            continue
        for attempt in range(5):
            try:
                if os.path.exists(path):
                    os.remove(path)
                break
            except PermissionError:
                if attempt < 4:
                    time.sleep(0.3)

    return output_path
