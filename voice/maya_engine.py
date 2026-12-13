"""
Maya 2 Native engine for the Speech Agent.

Maya runs as its own small local service in a separate Python 3.12
environment (`maya_engine/` at the project root). JARVIS stays on
Python 3.14 and talks to it over the local network (127.0.0.1 only).
This keeps Maya's pinned torch/triton stack out of the main app, and
lets the service take its own GPU memory without touching the app.

Model weights come from the official source only:
maya-research/maya2-native on Hugging Face (one BF16 checkpoint,
about 5 GB). The service downloads nothing else on its own; the
first-run download is done by the install script.

Failure is honest: when the service is down, slow, or out of memory,
speak() returns False and the Speech Agent falls back to Piper.
"""

import json
import os
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

from voice.speech_agent import SpeechEngine

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = _PROJECT_ROOT / "maya_engine"
SERVICE_SCRIPT = ENGINE_DIR / "maya_service.py"
VENV_PYTHON = ENGINE_DIR / ".venv" / "Scripts" / "python.exe"
DEFAULT_BASE_URL = "http://127.0.0.1:8765"
_CACHE_DIR = ENGINE_DIR / "cache"

# Languages Maya genuinely supports for our three. Anything else is
# refused here, never silently spoken with a wrong voice.
SUPPORTED_LANGUAGES = ("en", "hi", "mr")

# Piper answers samples in well under a second; this service answers
# real sentences in a few seconds on a free GPU. The cap keeps a
# stuck service from holding the agent hostage.
_REQUEST_TIMEOUT = 120
_START_TIMEOUT = 600
_STOP_TIMEOUT = 20


def service_base_url():
    return os.environ.get("JARVIS_MAYA_URL", DEFAULT_BASE_URL).rstrip("/")


def engine_ready():
    """True when the service files and its Python exist on disk."""
    return SERVICE_SCRIPT.is_file() and VENV_PYTHON.is_file()


class MayaEngine(SpeechEngine):
    """Maya behind the shared SpeechEngine interface.

    load() starts the local service in the background if needed.
    unload() stops it, which frees its GPU memory for the LLM.
    Only one service process ever runs from this class.
    """

    engine_id = "maya"

    def __init__(
        self,
        base_url=None,
        voice_by_language=None,
        process_factory=None,
        http_get=None,
        http_post=None,
    ):
        self.base_url = (base_url or service_base_url()).rstrip("/")
        self._voice_by_language = dict(voice_by_language or {})
        self._process_factory = process_factory
        self._http_get = http_get or self._urlopen_get
        self._http_post = http_post or self._urlopen_post
        self._process = None
        self._lock = threading.RLock()
        self._metrics_lock = threading.Lock()
        self._latencies = []
        self._last_error = ""
        self._stopped = threading.Event()
        self._stop_requested = threading.Event()

    # -- facts ------------------------------------------------------------

    @property
    def loaded(self):
        process = self._process
        if process is not None and process.poll() is None:
            return True
        return self._service_up_fast()

    def _service_up_fast(self):
        try:
            with urllib.request.urlopen(
                self.base_url + "/health", timeout=1.5
            ) as response:
                return response.status == 200
        except Exception:
            return False

    def languages(self):
        return list(SUPPORTED_LANGUAGES)

    def installed(self):
        return engine_ready()

    # -- lifecycle ----------------------------------------------------------

    def load(self):
        """Start the service if needed. Returns True when it answers."""
        with self._lock:
            if self._service_up_fast():
                return True
            if not engine_ready():
                self._last_error = (
                    "Maya service files are missing. "
                    "Run maya_engine/install_maya.ps1 first."
                )
                return False

            process = self._process
            if process is None or process.poll() is not None:
                self._stopped.clear()
                self._process = self._spawn()

            deadline = time.monotonic() + _START_TIMEOUT
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    self._last_error = (
                        "Maya service stopped during startup. "
                        "See maya_engine/maya_service.log."
                    )
                    return False
                if self._service_up_fast():
                    self._last_error = ""
                    return True
                self._stopped.wait(0.5)
            self._last_error = "Maya service did not start in time."
            return False

    def _spawn(self):
        if self._process_factory is not None:
            return self._process_factory()
        log = open(ENGINE_DIR / "maya_service.log", "ab")
        return subprocess.Popen(
            [str(VENV_PYTHON), str(SERVICE_SCRIPT)],
            cwd=str(ENGINE_DIR),
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def unload(self):
        """Stop the service we started. Frees its GPU memory."""
        with self._lock:
            self._stopped.set()
            process = self._process
            self._process = None
            if process is None:
                return True
            try:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=_STOP_TIMEOUT)
                    except subprocess.TimeoutExpired:
                        process.kill()
            except Exception as error:
                self._last_error = f"Could not stop Maya service: {error}"
                return False
            return True

    def stop(self):
        """Stop current playback only. The service keeps running."""
        self._stop_requested.set()
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:
            pass
        return None

    # -- voice choice --------------------------------------------------------

    def set_voice(self, language, voice_id):
        """Remember the voice name for one language."""
        code = str(language or "").strip().lower()
        if code not in SUPPORTED_LANGUAGES:
            self._last_error = f"Maya does not support language {language!r}."
            return False
        if not str(voice_id or "").strip():
            return False
        self._voice_by_language[code] = str(voice_id)
        return True

    def voice_for(self, language):
        code = str(language or "").strip().lower()
        return self._voice_by_language.get(code, "plain")

    def preview_voice(self, language, voice_id):
        """Speak one short sample with the given voice name."""
        code = str(language or "").strip().lower()
        if code not in SUPPORTED_LANGUAGES:
            self._last_error = f"Maya does not support language {language!r}."
            return False
        previous = self._voice_by_language.get(code)
        self._voice_by_language[code] = str(voice_id)
        try:
            ok = self.speak(_preview_text(code), language=code)
            return bool(ok)
        finally:
            if previous is None:
                self._voice_by_language.pop(code, None)
            else:
                self._voice_by_language[code] = previous

    # -- speaking ------------------------------------------------------------

    def speak(self, text, language=None):
        """Ask the service for audio and play it. False tells the
        truth: no sound was played (service down, busy, or error)."""
        code = str(language or "en").strip().lower()
        if code not in SUPPORTED_LANGUAGES:
            self._last_error = f"Maya does not support language {language!r}."
            return False

        if not self.loaded and not self.load():
            return False

        self._stop_requested.clear()
        started = time.perf_counter()
        try:
            wav_data, _info = self._request_speech(text, code)
        except Exception as error:
            self._last_error = self._friendly_error(error)
            return False
        elapsed = time.perf_counter() - started
        with self._metrics_lock:
            self._latencies.append(elapsed)

        if not wav_data:
            self._last_error = "Maya service returned no audio."
            return False

        if self._stop_requested.is_set():
            self._last_error = "Speech stopped."
            return False
        try:
            played = _play_wav_bytes(wav_data)
        except Exception as error:
            self._last_error = f"Could not play Maya audio: {error}"
            return False
        if played:
            self._last_error = ""
        return bool(played)

    def _request_speech(self, text, code):
        body = json.dumps(
            {
                "model": "maya3",
                "input": text,
                "language": code,
                "voice": self.voice_for(code),
                "response_format": "wav",
            }
        ).encode("utf-8")
        return self._http_post(self.base_url + "/v1/audio/speech", body)

    def metrics(self):
        with self._metrics_lock:
            samples = list(self._latencies)
        if not samples:
            return {"requests": 0, "avg_latency_s": None}
        return {
            "requests": len(samples),
            "avg_latency_s": round(statistics.mean(samples), 3),
            "max_latency_s": round(max(samples), 3),
        }

    def _friendly_error(self, error):
        text = str(error)
        if "503" in text or "busy" in text.lower():
            return "Maya is busy right now; Piper will speak instead."
        if "memory" in text.lower() or "out of memory" in text.lower():
            return "Not enough GPU memory for Maya; Piper will speak instead."
        return f"Maya failed: {error}"

    # -- small HTTP helpers (swappable in tests) -----------------------------

    @staticmethod
    def _urlopen_get(url):
        with urllib.request.urlopen(url, timeout=_REQUEST_TIMEOUT) as response:
            return response.read(), response.status

    @staticmethod
    def _urlopen_post(url, body):
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=_REQUEST_TIMEOUT
            ) as response:
                return response.read(), response.status
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"Maya service error {error.code}: {detail}")


def _preview_text(code):
    return {
        "en": "Hello! I am JARVIS. This is my voice.",
        "hi": "नमस्ते! मैं जार्विस हूँ। यह मेरी आवाज़ है।",
        "mr": "नमस्कार! मी जार्विस आहे. हा माझा आवाज आहे.",
    }.get(code, "Hello! I am JARVIS. This is my voice.")


def _play_wav_bytes(wav_data):
    """Play WAV bytes with the same sound output the app already uses."""
    import io

    import sounddevice as sd

    with wave.open(io.BytesIO(wav_data), "rb") as wav:
        frames = wav.readframes(wav.getnframes())
        rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()

    if width == 2:
        import numpy as np

        audio = np.frombuffer(frames, dtype=np.int16).astype("float32") / 32768.0
    elif width == 4:
        import numpy as np

        audio = np.frombuffer(frames, dtype=np.int32).astype("float32") / 2147483648.0
    else:
        import numpy as np

        audio = np.frombuffer(frames, dtype=np.uint8).astype("float32")
        audio = (audio - 128.0) / 128.0

    if channels > 1:
        audio = audio.reshape(-1, channels)

    sd.play(audio, rate)
    sd.wait()
    return True
