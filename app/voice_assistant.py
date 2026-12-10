
import sys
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

    def listen_for_wake_word(self):
        device = Settings.VOICE_INPUT_DEVICE
        name = sd.query_devices(device) if device is not None else sd.query_devices(kind="input")

        print(f"\nListening for 'Hey Jarvis' on: {name['name']}")

        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=CHUNK_SIZE,
            device=device,
        ) as microphone:

            while True:
                audio, overflowed = microphone.read(CHUNK_SIZE)

                if overflowed:
                    continue

                predictions = self.wake_model.predict(
                    np.squeeze(audio)
                )

                score = max(predictions.values())

                if score >= Settings.WAKE_SCORE_PRINT_THRESHOLD:
                    print(f"  wake score: {score:.2f}")

                if score >= WAKE_THRESHOLD:
                    print("\nWake word detected!")
                    self.wake_model.reset()
                    return

    def record_command(self):
        self.speaker.speak("Yes? I am listening.")

        recorded = self.recorder.record(RECORDING_PATH)

        if not recorded:
            self.speaker.speak("Sorry, I did not hear anything.")
            return False

        return True

    def process_command(self):
        if not self.record_command():
            return
        print("\nRecognizing your speech...")

        result = self.recognizer.transcribe(
            str(RECORDING_PATH)
        )

        user_text = result["text"]

        if not user_text:
            print("No speech detected.")
            self.speaker.speak("Sorry, I did not catch that.")
            return

        print(f"\nYou: {user_text}")

        if user_text.lower().strip() in ["exit", "quit", "shutdown"]:
            self.speaker.speak("Goodbye. Shutting down JARVIS.")
            raise KeyboardInterrupt

        print("\nJARVIS is thinking...")

        response = self.brain.ask(user_text)

        print(f"\nJARVIS: {response}")

        # Speak in the language JARVIS used for this reply.
        self.speaker.speak(
            response, language=getattr(self.brain, "language", None)
        )

    def run(self):
        self.speaker.speak("JARVIS is online.")

        while True:
            self.listen_for_wake_word()
            self.process_command()


if __name__ == "__main__":
    try:
        jarvis = VoiceAssistant()
        jarvis.run()

    except KeyboardInterrupt:
        print("\nJARVIS has been stopped.")

    except Exception as error:
        print(f"\nJARVIS Error: {error}")
