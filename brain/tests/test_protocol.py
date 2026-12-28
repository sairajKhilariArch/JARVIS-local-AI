import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_brain_process_ready_ping_shutdown():
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    process = subprocess.Popen(
        [sys.executable, "-u", "brain/main.py"],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )

    try:
        ready = json.loads(process.stdout.readline())
        assert ready["type"] == "ready"
        assert ready["id"]

        process.stdin.write(
            json.dumps({"id": "body-ping", "type": "ping"}) + "\n"
        )
        process.stdin.flush()
        pong = json.loads(process.stdout.readline())
        assert pong == {"id": "body-ping", "type": "pong"}

        process.stdin.write(
            json.dumps({"id": "body-stop", "type": "shutdown"}) + "\n"
        )
        process.stdin.flush()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()

    errors = process.stderr.read()
    assert "Traceback" not in errors
