import shutil
import os
import imageio_ffmpeg

ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
dest_path = os.path.join(".venv", "Scripts", "ffmpeg.exe")

print(f"Kopiere {ffmpeg_path} nach {dest_path}")
shutil.copy2(ffmpeg_path, dest_path)
print("Fertig!")
