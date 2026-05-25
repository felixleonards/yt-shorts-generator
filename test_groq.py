import os
from groq import Groq
from dotenv import load_dotenv

load_dotenv()
client = Groq()

try:
    with open("shorts/short_1.mp4", "rb") as file:
        transcription = client.audio.transcriptions.create(
            file=("test.mp4", file.read()),
            model="whisper-large-v3",
            response_format="verbose_json",
            timestamp_granularities=["word"]
        )
        print("WORDS:", hasattr(transcription, 'words'))
        if hasattr(transcription, 'words'):
            print(transcription.words[:3])
except Exception as e:
    print("Error:", e)
