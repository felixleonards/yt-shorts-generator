import os
from dotenv import load_dotenv
from downloader import download_youtube_video

# Lade Umgebungsvariablen (z.B. API Keys)
load_dotenv()

def main():
    print("Starte YouTube zu Shorts/Reels Generator...")
    youtube_url = input("Bitte gib den YouTube-Link ein: ")
    
    # Phase 1 - Video herunterladen
    print(f"\n[Phase 1] Lade Video von {youtube_url} herunter...")
    video_info = download_youtube_video(youtube_url)
    
    if not video_info:
        print("Abbruch: Fehler beim Download.")
        return
        
    print(f"Video gespeichert unter: {video_info['filepath']}")
    
    # Phase 2 - Transkription & Highlight-Erkennung
    print("\n[Phase 2] Analysiere Video nach Highlights (via Llama)...")
    from analyzer import transcribe_video, find_highlight
    
    transcript_data, full_text = transcribe_video(video_info['filepath'])
    if not transcript_data:
        print("Abbruch: Konnte Video nicht transkribieren.")
        return
        
    highlights = find_highlight(transcript_data)
    if not highlights:
        print("Abbruch: Konnte keine Highlights finden.")
        return

    # Phase 3 - Video zuschneiden und Untertitel hinzufügen
    print("\n[Phase 3] Generiere Shorts (9:16) mit Untertiteln...")
    from video_editor import create_short

    for i, highlight_info in enumerate(highlights):
        print(f"\nVerarbeite Highlight {i+1}: {highlight_info['start_time']}s bis {highlight_info['end_time']}s")
        short_path = create_short(video_info['filepath'], transcript_data, highlight_info, index=i+1)
        if short_path:
            print(f"Short {i+1} erstellt: {short_path}")
        else:
            print(f"Fehler bei Short {i+1}.")

    # TODO: Phase 4 - Hochladen auf TikTok
    print("\n[Phase 4] Lade Video auf TikTok hoch...")
    
    print("\nFertig!")


if __name__ == "__main__":
    main()
