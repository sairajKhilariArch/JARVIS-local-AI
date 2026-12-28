"""JSONL brain trace. A log failure never stops a task."""

import json
import os
import threading
import time
from pathlib import Path


class TraceLogger:
    def __init__(self, directory, filename="brain.jsonl"):
        self.path = Path(directory) / filename
        self._lock = threading.Lock()
        self.task_id = ""

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

    def set_task(self, task_id):
        self.task_id = str(task_id or "")

    def log(self, event, **fields):
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            "task_id": fields.pop("task_id", self.task_id),
            "event": str(event),
        }
        record.update(fields)

        try:
            line = json.dumps(record, ensure_ascii=False, default=str)
            with self._lock:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        except Exception:
            pass
