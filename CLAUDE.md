# YouTube Shorts Generator – Projekt-Kontext für Claude

## Learnings & Projektdokumentation

Die vollständige Projekt-Dokumentation mit allen Fixes, Code-Patterns und Learnings liegt in Obsidian:
`C:\Users\felix\Documents\Obsidian\Second Brain\Second Brain\02 Projekte\YouTube Shorts Generator – Projekt-Log & Learnings.md`

**Lies diese Datei am Anfang jeder Session in diesem Projekt**, bevor du Änderungen vorschlägst. Sie enthält:
- Alle bereits gelösten Probleme + deren Fixes (verhindert, dass du dieselben Fehler nochmal machst)
- Wichtige Code-Patterns (FFmpeg-Pfade, Subtitle-Workaround, Playwright-Patterns, etc.)
- Bot-Detection-Kontext (TikTok Shadowban-Risiken)
- Offene Punkte / Next Steps

## Stack & Architektur

- `app.py` — Flask-Server, Job-Queue (Background-Threads + Polling)
- `downloader.py` — yt-dlp, 1080p H.264
- `analyzer.py` — Groq Whisper (chunked) + NVIDIA Llama 3.3 70B (Highlights)
- `video_editor.py` — FFmpeg Two-Pass (Video + Untertitel)
- `uploader.py` — TikTok/Instagram via Playwright + instagrapi

## Kritische Regeln

- **Alle Pfade immer absolut** via `os.path.dirname(os.path.abspath(__file__))` — niemals relative Pfade, Flask debug=True ändert das CWD
- **Kein ffprobe** — nur `ffmpeg -i` + stderr-Regex-Parsing
- **Subtitle-Filter**: immer `subprocess cwd=output_dir` + nur Dateiname, nie absoluter Pfad
- **TikTok Upload**: kein JS in Browser-Kontext injizieren → Shadowban-Risiko
- **Playwright Popup**: nur nativer `locator.click()` (isTrusted=true), nie `page.evaluate()`
