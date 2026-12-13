"""
Maya 2 Native service (runs in maya_engine/.venv, Python 3.12).

One small HTTP service on 127.0.0.1 only. It loads the official
maya-research/maya2-native weights once, answers POST
/v1/audio/speech with a WAV file, and reports health at GET /health.

Only one request runs at a time. A busy service answers 503 so the
agent falls back to Piper instead of queueing or piling up memory.

Supported languages here: en, hi, mr. Other languages are refused
with 400. Nothing is silently spoken with a wrong voice.

Run:
    maya_engine/.venv/Scripts/python.exe maya_engine/maya_service.py
"""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765
SUPPORTED = ("en", "hi", "mr")

_HERE = Path(__file__).resolve().parent
_SRC = _HERE / "src" / "maya2-native"
sys.path.insert(0, str(_SRC))

_state_lock = threading.Lock()
_engine = None
_load_error = ""
_busy = False
_load_seconds = None


def supported_languages():
    return list(SUPPORTED)


def _load_engine():
    """Load the official model once. Raises with a clear message."""
    global _engine, _load_error, _load_seconds
    if _engine is not None:
        return _engine
    t0 = time.perf_counter()
    try:
        from maya3.hub import resolve
        from maya3.api import MayaTTS

        ckpt, backbone_dir, mimi_dir, _cfg = resolve("maya-research/maya2-native")
        tts = MayaTTS(ckpt, backbone_dir, mimi_dir, device="cuda")
        tts.engine.start()
        _engine = tts
        _load_seconds = round(time.perf_counter() - t0, 1)
        return _engine
    except Exception as error:
        _load_error = str(error)
        raise


def _generate_wav(text, language, voice):
    """One request -> WAV bytes. Caller holds the busy flag."""
    tts = _load_engine()
    outcome = {}

    def on_event(kind, payload):
        if kind == "audio":
            outcome.setdefault("chunks", []).append(payload)

    # maya3 streaming events carry raw PCM frames; collect and wrap.
    import io
    import wave as wav_mod

    tts.engine.submit(text, language, voice=voice, on_event=on_event)
    chunks = outcome.get("chunks", [])
    if not chunks:
        raise RuntimeError("Maya engine produced no audio")

    # Frames arrive as PCM16 bytes at the model sample rate (24 kHz).
    buffer = io.BytesIO()
    with wav_mod.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        for chunk in chunks:
            if isinstance(chunk, (bytes, bytearray)):
                out.writeframes(bytes(chunk))
            else:
                import numpy as np

                arr = np.asarray(chunk).reshape(-1)
                if arr.dtype != "int16":
                    arr = (arr * 32767).clip(-32768, 32767).astype("int16")
                out.writeframes(arr.tobytes())
    return buffer.getvalue()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/health":
            self._send(404, {"error": "not found"})
            return
        ready = _engine is not None
        error = _load_error or None
        if _engine is None and not _load_error:
            # Health must stay cheap before first load; report not-ready
            # rather than loading a 5 GB model just for a ping.
            self._send(503, {"ready": False, "loading": True})
            return
        self._send(
            200 if ready else 503,
            {
                "ready": ready,
                "error": error,
                "load_seconds": _load_seconds,
                "languages": supported_languages(),
            },
        )

    def do_POST(self):
        global _busy
        if self.path != "/v1/audio/speech":
            self._send(404, {"error": "not found"})
            return

        with _state_lock:
            if _busy:
                self._send(503, {"error": "busy"})
                return
            _busy = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                request = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._send(400, {"error": "invalid JSON body"})
                return

            text = str(request.get("text") or "").strip()
            language = str(request.get("language") or "en").strip().lower()
            voice = str(request.get("voice") or "plain").strip() or "plain"

            if not text:
                self._send(400, {"error": "text is required"})
                return
            if language not in SUPPORTED:
                self._send(
                    400,
                    {
                        "error": (
                            f"Maya service speaks {', '.join(SUPPORTED)} only; "
                            f"got {language!r}."
                        )
                    },
                )
                return

            try:
                wav_data = _generate_wav(text, language, voice)
            except RuntimeError as error:
                message = str(error)
                if "memory" in message.lower():
                    self._send(503, {"error": f"out of memory: {message}"})
                else:
                    self._send(500, {"error": message})
                return
            except Exception as error:
                self._send(500, {"error": str(error)})
                return

            self._send(200, wav_data, content_type="audio/wav")
        finally:
            with _state_lock:
                _busy = False


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Maya service listening on http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
