import yt_dlp
import os

def download_youtube_video(url: str, output_path: str = "downloads"):
    """
    Lädt ein YouTube Video herunter (Video + Audio in bestmöglicher Qualität für Bearbeitung).
    """
    if not os.path.exists(output_path):
        os.makedirs(output_path)
        
    print(f"Starte Download für: {url}")
    
    ydl_opts = {
        # Wir bevorzugen H.264 (avc1) explizit – AV1-codierte Streams crashen unseren FFmpeg-Decoder
        'format': (
            'bestvideo[vcodec^=avc1][height<=1080][ext=mp4]+bestaudio[ext=m4a]/'
            'bestvideo[vcodec^=avc1][height<=1080]+bestaudio/'
            'bestvideo[vcodec!*=av01][height<=1080][ext=mp4]+bestaudio[ext=m4a]/'
            'bestvideo[vcodec!*=av01][height<=1080]+bestaudio/'
            'best[vcodec!*=av01][height<=1080]/best'
        ),
        'outtmpl': os.path.join(output_path, '%(title)s_%(id)s.%(ext)s'),
        'merge_output_format': 'mp4',
        'writesubtitles': True, # Versuchen, bestehende Untertitel direkt mitzunehmen
        'subtitleslangs': ['de', 'en'],
        'ffmpeg_location': os.path.join(os.path.dirname(os.path.abspath(__file__)), '.venv', 'Scripts', 'ffmpeg.exe'),
        'restrictfilenames': True, # Verhindert Unicode/Emoji-Fehler auf Windows
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info_dict = ydl.extract_info(url, download=True)
            video_title = info_dict.get('title', None)
            video_id = info_dict.get('id', None)
            filename = ydl.prepare_filename(info_dict)
            
            print(f"Download erfolgreich: {filename}")
            return {
                "title": video_title,
                "id": video_id,
                "filepath": filename
            }
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"Fehler beim Download: {e}")
        return None

if __name__ == "__main__":
    # Test-URL
    test_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    download_youtube_video(test_url)
