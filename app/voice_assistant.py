"""Console voice loop for JARVIS.

The desktop window uses the same pieces: one OpenWakeWord model, one
microphone stream, the shared recorder/recogniser and the Piper speaker.
This file stays small for terminals and microphone debugging.
"""

import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

# Project root directory
ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# JARVIS components
from app.assistant import JARVIS
from computer_control.folder_access import FolderAccessStore
from config.settings import Settings
from openwakeword.model import Model
from speech.recorder import VoiceRecorder
from speech.recognizer import SpeechRecognizer
from voice.speaker import Speaker

SAMPLE_RATE = Settings.SAMPLE_RATE
CHUNK_SIZE = Settings.WAKE_CHUNK_SIZE
WAKE_THRESHOLD = Settings.WAKE_THRESHOLD

RECORDING_PATH = Settings.RECORDING_PATH


class VoiceAssistant:
    def __init__(self):
        print("\nInitializing JARVIS components...\n")

        self.wake_model = Model(
            wakeword_models=[Settings.WAKE_WORD_MODEL],
            inference_framework="onnx"
        )
        self.recorder = VoiceRecorder()
        self.recognizer = SpeechRecognizer()
        self.speaker = Speaker()
        self.brain = JARVIS(folder_access=FolderAccessStore())

        print("\nJARVIS is ready!")

    # ------------------------------------------------------------------

    def _open_microphone(self):
        return sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=CHUNK_SIZE,
            device=Settings.VOICE_INPUT_DEVICE,
        )

    def listen_for_wake_word(self, microphone):
        name = (
            sd.query_devices(Settings.VOICE_INPUT_DEVICE)
            if Settings.VOICE_INPUT_DEVICE is not None
            else sd.query_devices(kind="input")
        )

        print(f"\nListening for 'Hey Jarvis' on: {name['name']}")

        last_detection = 0.0

        while True:
            audio, overflowed = microphone.read(CHUNK_SIZE)

            if overflowed:
                continue

            predictions = self.wake_model.predict(np.squeeze(audio))
            score = max(predictions.values()) if predictions else 0.0

            if score >= Settings.WAKE_SCORE_PRINT_THRESHOLD:
                print(f"  wake score: {score:.2f}")

            if (
                score >= WAKE_THRESHOLD
                and time.monotonic() - last_detection >= Settings.WAKE_COOLDOWN_SECONDS
            ):
                print("\nWake word detected!")
                last_detection = time.monotonic()
                self.wake_model.reset()
                return

    def _discard_audio(self, microphone, seconds=0.4):
        """Drop old audio and the start of the speaker's own voice."""

        end = time.monotonic() + seconds

        while time.monotonic() < end:
            try:
                microphone.read(CHUNK_SIZE)
            except Exception:
                return

    def record_command(self, microphone, announce=True):
        if announce:
            self.speaker.speak("Yes? I am listening.")

        self._discard_audio(microphone)

        recorded = self.recorder.record_from_stream(
            microphone,
            RECORDING_PATH,
            read_size=CHUNK_SIZE,
        )

        if not recorded:
            if announce:
                self.speaker.speak("Sorry, I did not hear anything.")
            return False

        return True

    def process_command(self, microphone, user_text):
        print(f"\nYou: {user_text}")

        if user_text.lower().strip() in ("exit", "quit", "shutdown"):
            self.speaker.speak("Goodbye. Shutting down JARVIS.")
            raise KeyboardInterrupt

        print("\nJARVIS is thinking...")

        response = self.brain.ask(user_text)

        print(f"\nJARVIS: {response}")

        # Speak in the language JARVIS used for this reply.
        self.speaker.speak(
            response, language=getattr(self.brain, "language", None)
        )

    def transcribe_recording(self):
        print("\nRecognizing your speech...")

        result = self.recognizer.transcribe(str(RECORDING_PATH))
        text = " ".join(str(result.get("text", "")).split())

        if not text:
            print("No speech detected.")
            self.speaker.speak("Sorry, I did not catch that.")
            return ""

        return text

    def run(self):
        self.speaker.speak("JARVIS is online.")

        # One stream lives for the whole session. It is used for the wake
        # word and for every command, so the microphone is not reopened for
        # each sentence.
        with self._open_microphone() as microphone:

            while True:
                self.listen_for_wake_word(microphone)
                self._discard_audio(microphone)

                deadline = (
                    time.monotonic() + Settings.CONVERSATION_TIMEOUT
                )

                while time.monotonic() < deadline:

                    if not self.record_command(
                        microphone, announce=False
                    ):
                        continue

                    text = self.transcribe_recording()

                    if not text:
                        continue

                    self.process_command(microphone, text)

                    if text.lower().strip() in (
                        "goodbye jarvis",
                        "goodbye",
                        "bye jarvis",
                    ):
                        break

                    print(
                        "\nListening for a follow-up "
                        "(no wake word needed)..."
                    )

                    # Half-duplex: the stream is not read while JARVIS speaks.
                    # The stream stays open; only old audio is dropped.
                    self._discard_audio(microphone)
                    deadline = (
                        time.monotonic() + Settings.CONVERSATION_TIMEOUT
                    )


if __name__ == "__main__":
    from app.crash_log import install as install_crash_log

    install_crash_log()

    try:
        jarvis = VoiceAssistant()
        jarvis.run()

    except KeyboardInterrupt:
        print("\nJARVIS has been stopped.")

    except Exception as error:
        print(f"\nJARVIS Error: {error}")
