# yt-shorts-generator

Lädt ein YouTube-Video herunter, transkribiert es, lässt ein LLM die besten Hook-Momente auswählen und schneidet daraus fertige Shorts (Untertitel inklusive).

## Stack

- **Backend:** Flask (`app.py`) mit Background-Job-Queue
- **Download:** `yt-dlp` (1080p H.264)
- **Transkription:** Groq Whisper (chunked)
- **Highlight-Auswahl:** NVIDIA Llama 3.3 70B
- **Schnitt + Untertitel:** FFmpeg (Two-Pass)
- **Upload:** TikTok via Playwright, Instagram via instagrapi

## Setup

```bash
pip install -r requirements.txt
playwright install chromium
cp .env.example .env   # API-Keys eintragen
```

Außerdem benötigt: **FFmpeg** im `PATH` (z.B. via `winget install Gyan.FFmpeg`).

## Run

```bash
python app.py
```

Dann `http://localhost:5000` öffnen, YouTube-URL einfügen, Shorts generieren lassen.

## Konfiguration

Alle Keys werden aus `.env` geladen — siehe [`.env.example`](.env.example) für die nötigen Variablen.

## Hinweis

Output-Ordner (`downloads/`, `shorts/`) sowie `cookies.txt` (für yt-dlp-Login) sind via `.gitignore` ausgeschlossen.
