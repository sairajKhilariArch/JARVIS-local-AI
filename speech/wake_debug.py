"""
Wake-word check.

Run this to see if your microphone works and what score "Hey Jarvis" gets:

    .venv/Scripts/python.exe -m speech.wake_debug

It shows the microphone level and the live wake-word score.
Press Ctrl+C to stop.
"""

import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings
from openwakeword.model import Model


def list_input_devices():
    print("\nInput devices:")

    for index, device in enumerate(sd.query_devices()):
        if device["max_input_channels"] > 0:
            print(f"  {index}: {device['name']}")


def main():
    list_input_devices()

    device = Settings.VOICE_INPUT_DEVICE
    chosen = (
        sd.query_devices(device) if device is not None
        else sd.query_devices(kind="input")
    )

    print(f"\nUsing microphone: {chosen['name']}")
    print("Say 'Hey Jarvis' a few times. Press Ctrl+C to stop.\n")

    model = Model(
        wakeword_models=[Settings.WAKE_WORD_MODEL],
        inference_framework="onnx",
    )

    peak_score = 0.0
    printed_at = 0.0
    silent_since = time.monotonic()
    warned = False

    try:
        with sd.InputStream(
            samplerate=Settings.SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=Settings.WAKE_CHUNK_SIZE,
            device=device,
        ) as microphone:

            while True:
                audio, overflowed = microphone.read(Settings.WAKE_CHUNK_SIZE)

                if overflowed:
                    continue

                audio = np.squeeze(audio)
                volume = float(np.sqrt(np.mean(audio.astype(np.float32) ** 2)))

                predictions = model.predict(audio)
                score = max(predictions.values())
                peak_score = max(peak_score, score)

                if time.monotonic() - printed_at < 0.25:
                    continue

                printed_at = time.monotonic()

                marker = ""
                if score >= Settings.WAKE_THRESHOLD:
                    marker = "  <-- DETECTED"

                print(
                    f"level {volume:6.0f}   wake score {score:0.2f}"
                    f"   best {peak_score:0.2f}{marker}"
                )

                if volume >= 5:
                    silent_since = time.monotonic()
                elif time.monotonic() - silent_since > 3 and not warned:
                    warned = True
                    print("  The microphone is silent. Check the Windows "
                          "microphone setting for desktop apps, or try "
                          "another device number in VOICE_INPUT_DEVICE.")

    except KeyboardInterrupt:
        print("\nStopped.")

    print(f"\nBest wake-word score in this session: {peak_score:0.2f}")
    print(f"Trigger level (WAKE_THRESHOLD): {Settings.WAKE_THRESHOLD}")


if __name__ == "__main__":
    main()
