
from pathlib import Path
from piper import PiperVoice
import wave

MODEL_PATH = Path("models/piper/en_US-lessac-medium.onnx")
OUTPUT_PATH = Path("jarvis_voice.wav")

print("Loading JARVIS voice...")

voice = PiperVoice.load(str(MODEL_PATH))

print("Generating speech...")

with wave.open(str(OUTPUT_PATH), "wb") as wav_file:
    voice.synthesize_wav(
        "Hello! I am JARVIS, your offline AI assistant. How can I help you today?",
        wav_file
    )

print("Playing generated voice...")

import soundfile as sf
import sounddevice as sd

audio, sample_rate = sf.read(str(OUTPUT_PATH), dtype="float32")
sd.play(audio, sample_rate)
sd.wait()

print("JARVIS voice test complete!")
