"""
Maya 2 Native service (runs in maya_engine/.venv, Python 3.12).

Thin wrapper around Maya's own OpenAI-compatible server
(maya3.server). This file only:
- finds the official weights (maya-research/maya2-native on Hugging
  Face, downloaded once by huggingface_hub),
- starts maya3.server on 127.0.0.1:8765 with 1 seat,
- adds nothing of its own. Speech, loading and errors are Maya's.

/JARVIS client contract (voice/maya_engine.py):
- GET  /health              -> {"ready": true, ...} when loaded
- POST /v1/audio/speech     -> WAV bytes (OpenAI speech endpoint)

Supported languages here: en, hi, mr. The JARVIS side refuses
others before calling; nothing is spoken with a wrong voice.

Run:
    maya_engine/.venv/Scripts/python.exe maya_engine/maya_service.py
"""

import sys
import time
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765
REPO_ID = "maya-research/maya2-native"

_HERE = Path(__file__).resolve().parent
_SRC = _HERE / "src" / "maya2-native"
sys.path.insert(0, str(_SRC))


def _load():
    from maya3.hub import resolve

    t0 = time.perf_counter()
    resolved = resolve(REPO_ID)
    print(f"Maya weights resolved in {time.perf_counter() - t0:.1f}s", flush=True)
    return resolved


def main():
    resolved = _load()
    ckpt = resolved.get("ckpt") or resolved.get("model") or REPO_ID
    backbone_dir = resolved.get("backbone_dir")
    mimi_dir = resolved.get("mimi_dir")
    ecapa_dir = resolved.get("ecapa_dir")

    from maya3.server import main as server_main

    argv = [
        "maya3-server",
        "--ckpt", str(ckpt),
        "--host", HOST,
        "--port", str(PORT),
        "--device", "cuda",
        "--max-seats", "1",
    ]
    if backbone_dir:
        argv += ["--backbone-dir", str(backbone_dir)]
    if mimi_dir:
        argv += ["--mimi-dir", str(mimi_dir)]
    if ecapa_dir:
        argv += ["--ecapa-dir", str(ecapa_dir)]
    voices_json = resolved.get("voices_json")
    if voices_json:
        argv += ["--voices", str(voices_json)]

    print(f"Maya service on http://{HOST}:{PORT} (official maya3.server)", flush=True)
    server_main(argv[1:])


if __name__ == "__main__":
    main()
