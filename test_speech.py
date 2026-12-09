
from faster_whisper import WhisperModel

MODEL_PATH = r"models\whisper-large-v3-turbo"

print("Loading JARVIS speech recognition...")

# Start with CPU to avoid CUDA configuration problems.
model = WhisperModel(
    MODEL_PATH,
    device="cpu",
    compute_type="int8"
)

print("Transcribing your voice...")

segments, info = model.transcribe(
    "microphone-test.wav",
    beam_size=3
)

print("Detected language:", info.language)

for segment in segments:
    print(segment.text)

print("JARVIS speech test complete!")

