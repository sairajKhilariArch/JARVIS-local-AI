
import time

import numpy as np
import sounddevice as sd
import soundfile as sf

from config.settings import Settings


class VoiceRecorder:

    def __init__(self):

        self.sample_rate = Settings.SAMPLE_RATE
        self.silence_duration = Settings.RECORDING_SILENCE_DURATION
        self.max_duration = Settings.RECORDING_MAX_DURATION
        self.start_timeout = Settings.RECORDING_START_TIMEOUT
        self.threshold = Settings.RECORDING_THRESHOLD

        self.chunk_size = Settings.RECORDING_CHUNK_SIZE

    def record(self, output_path=None, stop_event=None):
        """Record one sentence.

        `stop_event` is an optional threading.Event. When it is set, the
        recording stops and no file is written, so the desktop interface can
        cancel a recording.
        """

        if output_path is None:
            output_path = Settings.RECORDING_PATH

        print("\nSpeak now...")

        frames = []
        speech_started = False
        silence_time = 0

        wait_start = time.monotonic()
        speech_start = None

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.chunk_size,
            device=Settings.VOICE_INPUT_DEVICE,
        ) as microphone:

            while True:

                if stop_event is not None and stop_event.is_set():
                    return False

                audio, overflowed = microphone.read(self.chunk_size)

                if overflowed:
                    continue

                audio = np.squeeze(audio)

                volume = np.sqrt(
                    np.mean(audio.astype(np.float32) ** 2)
                )

                if not speech_started:

                    if volume >= self.threshold:

                        speech_started = True
                        speech_start = time.monotonic()

                        print("Speech detected!")

                    elif time.monotonic() - wait_start >= self.start_timeout:

                        print("No speech detected.")
                        return False

                if speech_started:

                    frames.append(audio.copy())

                    if volume < self.threshold:
                        silence_time += self.chunk_size / self.sample_rate
                    else:
                        silence_time = 0

                    elapsed = time.monotonic() - speech_start

                    if silence_time >= self.silence_duration:
                        break

                    if elapsed >= self.max_duration:
                        break

        if not frames:
            return False

        recording = np.concatenate(frames)

        sf.write(
            str(output_path),
            recording,
            self.sample_rate
        )

        print("Recording saved:", output_path)

        return True


if __name__ == "__main__":

    recorder = VoiceRecorder()

    print("Voice recorder configuration loaded successfully!")
    print("Sample rate:", recorder.sample_rate)
    print("Recording duration limit:", recorder.max_duration, "seconds")
