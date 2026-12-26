import time
from collections import deque
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf

from config.settings import Settings


def _diag(diagnostics, **values):
    """Add safe metadata to an optional diagnostics dict.

    Only numbers, booleans and short labels go in. Raw audio and
    transcription text never do.
    """

    if diagnostics is None:
        return

    try:
        diagnostics.update(values)
    except Exception:
        pass


class VoiceRecorder:
    """Record one command from a microphone stream.

    The normal `record` call opens its own stream for the Speak button. The
    continuous listener uses `record_from_stream` with the stream it already
    has open, so the microphone is never opened twice.
    """

    def __init__(self):

        self.sample_rate = Settings.SAMPLE_RATE
        self.silence_duration = Settings.RECORDING_SILENCE_DURATION
        self.max_duration = Settings.RECORDING_MAX_DURATION
        self.start_timeout = Settings.RECORDING_START_TIMEOUT
        self.threshold = Settings.RECORDING_THRESHOLD
        self.preroll_seconds = Settings.RECORDING_PREROLL_SECONDS

        self.chunk_size = Settings.RECORDING_CHUNK_SIZE

    def record(self, output_path=None, stop_event=None, finish_event=None, on_speech=None, diagnostics=None):
        """Record one sentence from a new microphone stream.

        `stop_event` is an optional threading.Event. When it is set, the
        recording stops and no file is written, so the desktop interface can
        cancel a recording.
        """

        if output_path is None:
            output_path = Settings.RECORDING_PATH

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.chunk_size,
            device=Settings.VOICE_INPUT_DEVICE,
        ) as microphone:

            return self.record_from_stream(
                microphone,
                output_path,
                stop_event=stop_event,
                finish_event=finish_event,
                on_speech=on_speech,
                diagnostics=diagnostics,
            )

    def record_from_stream(
        self,
        microphone,
        output_path=None,
        stop_event=None,
        finish_event=None,
        read_size=None,
        on_speech=None,
        diagnostics=None,
    ):
        """Record one sentence from an already open input stream.

        The same stream can be used for wake-word monitoring and recording.
        `read_size` must match the stream block size (the wake listener uses
        1280 samples).
        """

        if output_path is None:
            output_path = Settings.RECORDING_PATH

        output_path = Path(output_path)
        read_size = int(read_size or self.chunk_size)

        print("\nSpeak now...")

        _diag(
            diagnostics,
            microphone_device=Settings.VOICE_INPUT_DEVICE,
            speech_detected=False,
            failure="",
            recording_duration=0.0,
            audio_rms_peak=0.0,
        )

        frames = []
        peak_volume = 0.0
        speech_started = False
        silence_time = 0.0
        bad_reads = 0
        overflows = 0

        wait_start = time.monotonic()
        speech_start = None

        preroll_size = max(
            1,
            int(round(self.preroll_seconds * self.sample_rate / read_size)),
        )
        preroll = deque(maxlen=preroll_size)

        while True:

            if stop_event is not None and stop_event.is_set():
                # Cancel: keep no file unless frames were already collected
                # for a Send request.
                if frames:
                    break

                _diag(diagnostics, failure="cancelled")
                return False

            if finish_event is not None and finish_event.is_set():
                # Send: keep the speech that was already recorded.
                if frames:
                    break

                _diag(diagnostics, failure="empty_audio")
                return False

            try:
                audio, overflowed = microphone.read(read_size)
            except Exception:
                # A closed or disconnected microphone is a real error. The
                # caller must show it and decide how to recover.
                raise

            if overflowed:
                overflows += 1

                if overflows >= 10:
                    _diag(diagnostics, failure="microphone_overflow")
                    raise RuntimeError(
                        "The microphone audio overflowed repeatedly."
                    )

            audio = np.asarray(audio)

            if audio.size == 0:
                bad_reads += 1

                if bad_reads >= 10:
                    _diag(diagnostics, failure="microphone_empty_audio")
                    raise RuntimeError(
                        "The microphone returned empty audio."
                    )

                if stop_event is not None and stop_event.is_set():
                    return False if not frames else True
                if finish_event is not None and finish_event.is_set():
                    return bool(frames)
                continue

            audio = np.squeeze(audio)

            if not np.all(np.isfinite(audio)):
                bad_reads += 1

                if bad_reads >= 10:
                    _diag(diagnostics, failure="microphone_invalid_audio")
                    raise RuntimeError(
                        "The microphone returned invalid audio."
                    )

                continue

            volume = float(
                np.sqrt(np.mean(audio.astype(np.float32) ** 2))
            )

            if volume > peak_volume:
                peak_volume = volume

            if not speech_started:

                if volume >= self.threshold:

                    speech_started = True
                    speech_start = time.monotonic()
                    silence_time = 0.0
                    _diag(diagnostics, speech_detected=True)

                    # Keep the audio just before the first loud block, so a
                    # soft first syllable is not cut off.
                    frames.extend(frame.copy() for frame in preroll)
                    preroll.clear()
                    frames.append(audio.copy())

                    print("Speech detected!")

                    if on_speech is not None:
                        try:
                            on_speech()
                        except Exception:
                            pass

                else:

                    preroll.append(audio.copy())

                    if time.monotonic() - wait_start >= self.start_timeout:
                        print("No speech detected.")
                        _diag(
                            diagnostics,
                            failure="no_speech",
                            audio_rms_peak=round(peak_volume, 4),
                        )
                        return False

                    continue

            else:

                frames.append(audio.copy())

            if volume < self.threshold:
                silence_time += read_size / self.sample_rate
            else:
                silence_time = 0.0

            elapsed = time.monotonic() - speech_start

            if silence_time >= self.silence_duration:
                break

            if elapsed >= self.max_duration:
                break

        if not frames:
            _diag(
                diagnostics,
                failure="no_speech",
                audio_rms_peak=round(peak_volume, 4),
            )
            return False

        recording = np.concatenate(frames)

        if recording.size == 0:
            _diag(diagnostics, failure="empty_audio")
            return False

        output_path.parent.mkdir(parents=True, exist_ok=True)

        sf.write(
            str(output_path),
            recording,
            self.sample_rate,
        )

        _diag(
            diagnostics,
            recording_duration=round(
                int(recording.size) / float(self.sample_rate), 2
            ),
            audio_rms_peak=round(peak_volume, 4),
            speech_detected=bool(speech_started),
            failure="" if speech_started else "no_speech",
        )

        print("Recording saved:", output_path)

        return True


if __name__ == "__main__":

    recorder = VoiceRecorder()

    print("Voice recorder configuration loaded successfully!")
    print("Sample rate:", recorder.sample_rate)
    print("Recording duration limit:", recorder.max_duration, "seconds")
