"""Continuous microphone listener for JARVIS.

One background worker owns one microphone stream. It waits for the
"Hey Jarvis" wake word, records a command from the same stream, then waits
for the desktop interface to finish the answer and speech. The stream is
paused while JARVIS thinks and speaks, so it cannot hear its own voice.

The listener does not call the assistant or the speech recogniser. It sends a
WAV path to the interface, which keeps text and voice in one conversation.
"""

import queue
import threading
import time
from pathlib import Path

import numpy as np

from config.settings import Settings


STATE_LABELS = {
    "loading": "Starting voice",
    "stopped": "Voice off",
    "waiting": "Waiting for “Hey Jarvis”",
    "wake": "Wake word heard",
    "listening": "Listening",
    "processing": "Processing speech",
    "recovering": "Recovering microphone",
    "unavailable": "Microphone unavailable",
}


class ContinuousVoiceListener:
    """Wake word and command recording on one persistent input stream."""

    def __init__(
        self,
        events=None,
        recorder=None,
        model_factory=None,
        stream_factory=None,
        threshold=None,
        cooldown=None,
        conversation_timeout=None,
        recovery_attempts=None,
        recovery_delay=None,
        recording_path=None,
    ):

        self.events = events if events is not None else queue.Queue()

        self._recorder = recorder
        self._model_factory = model_factory
        self._stream_factory = stream_factory

        self.threshold = (
            float(threshold)
            if threshold is not None
            else float(Settings.WAKE_THRESHOLD)
        )
        self.cooldown = (
            float(cooldown)
            if cooldown is not None
            else float(Settings.WAKE_COOLDOWN_SECONDS)
        )
        self.conversation_timeout = (
            float(conversation_timeout)
            if conversation_timeout is not None
            else float(Settings.CONVERSATION_TIMEOUT)
        )
        self.recovery_attempts = (
            int(recovery_attempts)
            if recovery_attempts is not None
            else int(Settings.VOICE_RECOVERY_ATTEMPTS)
        )
        self.recovery_delay = (
            float(recovery_delay)
            if recovery_delay is not None
            else float(Settings.VOICE_RECOVERY_DELAY)
        )
        self.recording_path = Path(
            recording_path
            if recording_path is not None
            else Settings.RECORDING_PATH
        )

        self._lock = threading.RLock()
        self._thread = None
        self._stop = threading.Event()
        self._paused = False
        self._resume_event = threading.Event()
        self._record_stop = threading.Event()
        self._finish_event = threading.Event()
        self._stream_stopped = threading.Event()
        self._mode = "wake"
        self._state = "stopped"
        self._last_detection = 0.0
        self._continuous_deadline = None
        self._stream = None
        self._wake_model = None
        self._wake_overflows = 0
        self._restart_mode = None
        self._restart_serial = -1
        self._stop_serial = 0

    # ------------------------------------------------------------------
    # public control
    # ------------------------------------------------------------------

    @property
    def running(self):
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    @property
    def state(self):
        return self._state

    @property
    def mode(self):
        return self._mode

    @property
    def continuous(self):
        return self._mode == "continuous"

    def start(self, mode="wake"):
        """Start the worker. Returns False when it is already running."""

        mode = self._valid_mode(mode)

        with self._lock:
            if self.running:
                # A stop without a wait can still be finishing. Give the old
                # worker a moment before a new one is started.
                if self._stop.is_set():
                    try:
                        self._thread.join(timeout=1.0)
                    except Exception:
                        pass

                if self.running:
                    if self._stop.is_set():
                        # The old worker is still finishing. It will start
                        # again in the requested mode when it exits.
                        self._restart_mode = mode
                        self._restart_serial = self._stop_serial
                        self._mode = mode
                        return True

                    self.set_mode(mode)
                    return False

            self._stop.clear()
            self._paused = False
            self._resume_event.clear()
            self._record_stop.clear()
            self._stream_stopped.clear()
            self._mode = mode
            self._state = "stopped"
            self._continuous_deadline = (
                time.monotonic() + self.conversation_timeout
                if mode == "continuous"
                else None
            )

            self._thread = threading.Thread(
                target=self._run,
                name="jarvis-voice-listener",
                daemon=True,
            )
            self._thread.start()

        return True

    def stop(self, wait=True):
        """Stop listening and release the microphone."""

        with self._lock:
            thread = self._thread

        self._restart_mode = None
        self._stop_serial += 1
        self._stop.set()
        self._record_stop.set()
        self._paused = False
        self._resume_event.set()

        if (
            wait
            and thread is not None
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=3.0)

        return True

    def set_mode(self, mode):
        """Switch between wake-word and continuous conversation mode."""

        mode = self._valid_mode(mode)
        self._mode = mode

        if mode == "continuous":
            self._continuous_deadline = (
                time.monotonic() + self.conversation_timeout
            )

            if self.running:
                self._emit_state("listening", force=True)
        else:
            self._continuous_deadline = None

            if self.running:
                self._emit_state("waiting", force=True)

    def set_continuous(self, on):
        self.set_mode("continuous" if on else "wake")

    def pause(self, wait=False):
        """Pause listening before the Speak button records or JARVIS speaks."""

        self._paused = True
        self._record_stop.set()

        if wait:
            self._stream_stopped.wait(timeout=2.0)

        return True

    def finish_recording(self):
        """Stop the current command and send the speech collected so far."""

        if not self.running:
            return False

        self._finish_event.set()
        return True

    def resume(self):
        """Allow listening again after an answer and its speech."""

        self._paused = False
        self._record_stop.clear()
        self._resume_event.set()
        self._last_detection = time.monotonic()

        if self._mode == "continuous":
            self._continuous_deadline = (
                time.monotonic() + self.conversation_timeout
            )

        return True

    def after_reply(self):
        """A short name for the interface after speaking finishes."""

        return self.resume()

    # ------------------------------------------------------------------
    # worker
    # ------------------------------------------------------------------

    def _run(self):

        self._emit_state("loading", force=True)

        try:
            model = self._get_wake_model()
        except Exception as error:
            self._emit_state("unavailable", force=True, detail=str(error))
            self.events.put({
                "type": "voice_error",
                "message": (
                    "I could not load the wake word. "
                    f"{error}"
                ),
            })
            return

        attempts = 0
        fatal = False

        while not self._stop.is_set():

            # The Speak button can pause the worker while the wake model is
            # still loading. Do not open a second stream in that case.
            if self._paused:
                self._stream_stopped.set()
                self._wait_for_resume()
                continue

            microphone = None

            try:
                microphone = self._open_stream()

                with microphone:
                    self._stream = microphone
                    self._stream_stopped.clear()
                    attempts = 0

                    self._emit_state(
                        "listening" if self.continuous else "waiting",
                        force=True,
                    )

                    while not self._stop.is_set():
                        self._cycle(microphone, model)

            except Exception as error:

                if self._stop.is_set():
                    break

                attempts += 1
                self.events.put({
                    "type": "voice_recovering",
                    "message": (
                        "The microphone stopped. "
                        f"Recovering ({attempts}/{self.recovery_attempts}). "
                        f"{error}"
                    ),
                })
                self._emit_state(
                    "recovering", force=True, detail=str(error)
                )

                if attempts >= self.recovery_attempts:
                    fatal = True
                    self._emit_state(
                        "unavailable", force=True, detail=str(error)
                    )
                    self.events.put({
                        "type": "voice_error",
                        "message": (
                            "I could not keep the microphone open. "
                            f"{error}"
                        ),
                    })
                    break

                self._stop.wait(self.recovery_delay * attempts)

            finally:
                self._stream = None

                if microphone is not None:
                    try:
                        microphone.stop()
                    except Exception:
                        pass

        if not fatal:
            restart = self._restart_mode
            serial = self._restart_serial
            self._restart_mode = None

            if restart is not None and serial == self._stop_serial:
                self._stop.clear()
                self._paused = False
                self._resume_event.clear()
                self._record_stop.clear()
                self._mode = restart
                self._state = "stopped"
                self._run()
                return

            self._state = "stopped"
            self._emit_state("stopped", force=True)

    def _cycle(self, microphone, model):

        if self._stop.is_set():
            return

        if self._paused:
            self._stop_stream(microphone)
            self._wait_for_resume()

            if not self._stop.is_set() and not self._paused:
                self._start_stream(microphone)

            return

        if self._mode == "continuous":

            if self._continuous_expired():
                self._finish_continuous()
                return

            self._record_command(microphone)
            return

        self._emit_state("waiting")
        audio = self._read_wake_chunk(microphone)

        if audio is None:
            return

        if self._is_wake_word(audio, model):

            self._last_detection = time.monotonic()
            model.reset()

            self.events.put({"type": "wake"})
            self._emit_state("wake", force=True)

            self._record_command(microphone)

    def _record_command(self, microphone):

        self._record_stop.clear()
        self._finish_event.clear()
        self._emit_state(
            "listening",
            force=True,
            detail="continuous" if self.continuous else "wake",
        )

        try:
            def _heard():
                self.events.put({"type": "speech_detected"})

            try:
                recorded = self._get_recorder().record_from_stream(
                    microphone,
                    self.recording_path,
                    stop_event=self._record_stop,
                    finish_event=self._finish_event,
                    read_size=Settings.WAKE_CHUNK_SIZE,
                    on_speech=_heard,
                )
            except TypeError:
                recorded = self._get_recorder().record_from_stream(
                    microphone,
                    self.recording_path,
                    stop_event=self._record_stop,
                    finish_event=self._finish_event,
                    read_size=Settings.WAKE_CHUNK_SIZE,
                )
        except Exception as error:
            raise RuntimeError(
                f"I could not record from the microphone. {error}"
            ) from error

        if self._stop.is_set():
            return

        if not recorded:

            self.events.put({
                "type": "voice_timeout",
                "message": "I did not hear a command.",
            })

            if self._continuous_expired():
                self._finish_continuous()
            elif self.continuous:
                self._emit_state("listening", force=True)
                self._stop.wait(0.05)
            else:
                self._emit_state("waiting", force=True)

            return

        self._emit_state("processing", force=True)
        self.events.put({
            "type": "voice_command",
            "path": str(self.recording_path),
            "mode": self._mode,
        })

        # Do not read the microphone while the desktop interface transcribes,
        # thinks and speaks. This prevents echo and duplicate commands.
        self._paused = True
        self._stop_stream(microphone)
        self._wait_for_resume()

        if not self._stop.is_set():
            self._start_stream(microphone)

    def _wait_for_resume(self):

        while not self._stop.is_set():

            if not self._paused:
                break

            if self._resume_event.wait(timeout=0.05):
                self._resume_event.clear()

                if not self._paused:
                    self._last_detection = time.monotonic()
                    break

    # ------------------------------------------------------------------
    # audio helpers
    # ------------------------------------------------------------------

    def _open_stream(self):

        if self._stream_factory is not None:
            return self._stream_factory()

        import sounddevice as sd

        return sd.InputStream(
            samplerate=Settings.SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=Settings.WAKE_CHUNK_SIZE,
            device=Settings.VOICE_INPUT_DEVICE,
        )

    def _read_wake_chunk(self, microphone):

        try:
            audio, overflowed = microphone.read(Settings.WAKE_CHUNK_SIZE)
        except Exception:
            raise

        if overflowed:
            # One overflow is normal on a busy computer. Skip the block. A
            # run of overflows is treated as a broken stream and recovered.
            self._wake_overflows += 1

            if self._wake_overflows >= 5:
                self._wake_overflows = 0
                raise RuntimeError(
                    "The microphone audio overflowed repeatedly."
                )

            return None

        self._wake_overflows = 0

        audio = np.asarray(audio)

        if audio.size == 0:
            return None

        audio = np.squeeze(audio)

        if not np.all(np.isfinite(audio)):
            return None

        return audio

    def _is_wake_word(self, audio, model):

        predictions = model.predict(audio)
        score = max(predictions.values()) if predictions else 0.0
        now = time.monotonic()

        return (
            float(score) >= self.threshold
            and now - self._last_detection >= self.cooldown
        )

    def _stop_stream(self, microphone):

        try:
            microphone.stop()
        except Exception:
            pass

        self._stream_stopped.set()

    def _start_stream(self, microphone):

        try:
            microphone.start()
        except Exception as error:
            raise RuntimeError(
                f"I could not start the microphone again. {error}"
            ) from error

        self._stream_stopped.clear()

        if self._wake_model is not None:
            self._wake_model.reset()

    def _continuous_expired(self):

        return (
            self.continuous
            and self._continuous_deadline is not None
            and time.monotonic() >= self._continuous_deadline
        )

    def _finish_continuous(self):

        self._mode = "wake"
        self._continuous_deadline = None
        self.events.put({"type": "conversation_timeout"})
        self._emit_state("waiting", force=True)

    def _get_wake_model(self):

        if self._wake_model is not None:
            return self._wake_model

        if self._model_factory is not None:
            self._wake_model = self._model_factory()
        else:
            from openwakeword.model import Model

            self._wake_model = Model(
                wakeword_models=[Settings.WAKE_WORD_MODEL],
                inference_framework="onnx",
            )

        return self._wake_model

    def _get_recorder(self):

        if self._recorder is None:
            from speech.recorder import VoiceRecorder

            self._recorder = VoiceRecorder()

        return self._recorder

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------

    def _valid_mode(self, mode):

        if mode not in ("wake", "continuous"):
            raise ValueError(f"Unknown voice mode: {mode}")

        return mode

    def _emit_state(self, state, force=False, detail=""):

        if not force and state == self._state:
            return

        self._state = state

        self.events.put({
            "type": "voice_state",
            "state": state,
            "mode": self._mode,
            "text": STATE_LABELS.get(state, state),
            "detail": detail,
        })
