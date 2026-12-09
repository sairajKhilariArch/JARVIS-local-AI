import time
import numpy as np
import sounddevice as sd
from openwakeword.model import Model


SAMPLE_RATE = 16000
CHUNK_SIZE = 1280
THRESHOLD = 0.5
COOLDOWN = 2.0


def main():
    print("=" * 45)
    print("       JARVIS WAKE WORD LISTENER")
    print("=" * 45)

    print("\nLoading Hey Jarvis model...")

    model = Model(
        wakeword_models=["hey_jarvis"],
        inference_framework="onnx"
    )

    print("Wake-word model loaded!")
    print("\nListening for 'Hey Jarvis'...")
    print("Speak clearly. Press Ctrl+C to stop.\n")

    last_detection = 0

    try:
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=CHUNK_SIZE
        ) as microphone:

            while True:
                audio, overflowed = microphone.read(CHUNK_SIZE)

                if overflowed:
                    continue

                audio = np.squeeze(audio)

                predictions = model.predict(audio)

                for wake_word, score in predictions.items():
                    if (
                        score >= THRESHOLD
                        and time.monotonic() - last_detection >= COOLDOWN
                    ):
                        print(f"\n[WAKE WORD DETECTED] {wake_word}")
                        print("JARVIS is activated!\n")

                        last_detection = time.monotonic()

    except KeyboardInterrupt:
        print("\n\nJARVIS wake listener stopped.")

    except Exception as error:
        print(f"\nListener error: {error}")


if __name__ == "__main__":
    main()
