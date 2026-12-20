"""Small persistent store for Saarthi run monitoring state (Phase 3.4).

The store follows the existing JARVIS JSON persistence pattern. It holds only
safe monitoring metadata: run ID, project identity, bounded task text, last
known status, last processed completed step, monitoring state, and timestamp.
It never stores bearer tokens, step output, or private execution data.
"""

import json
import threading
import tempfile
import time
from pathlib import Path

from app.saarthi.client import RUN_STATUSES, SaarthiValidationError, validate_run_id
from config.settings import PROJECT_ROOT


DEFAULT_PATH = PROJECT_ROOT / "memory" / "saarthi_runs.json"
MAX_STORED_TASK_CHARS = 5000
_MAX_STORED_RECORDS = 200
_MONITORING_STATES = frozenset({"watching", "stopped", "terminal"})


def _safe_text(value, max_length):
    if not isinstance(value, str):
        return ""
    text = "".join(
        char if (char.isprintable() or char in "\r\n\t") else " "
        for char in value
    )
    if len(text) > max_length:
        text = text[:max_length]
    return text


def _safe_project(value):
    if not isinstance(value, dict):
        return None
    project = {
        "id": _safe_text(value.get("id"), 128),
        "name": _safe_text(value.get("name"), 64),
        "folder": _safe_text(value.get("folder"), 4000),
        "folder_path": _safe_text(value.get("folder_path"), 4000),
    }
    if not project["id"]:
        return None
    return project


def _clean_record(raw):
    if not isinstance(raw, dict):
        return None
    try:
        run_id = validate_run_id(raw.get("run_id"))
    except SaarthiValidationError:
        return None
    status = raw.get("last_status")
    if status not in RUN_STATUSES:
        status = ""
    state = raw.get("monitoring_state")
    if state not in _MONITORING_STATES:
        state = "stopped"
    step_seq = raw.get("last_step_seq", 0)
    if isinstance(step_seq, bool) or not isinstance(step_seq, int) or step_seq < 0:
        step_seq = 0
    last_update = raw.get("last_update", 0.0)
    if isinstance(last_update, bool) or not isinstance(last_update, (int, float)):
        last_update = 0.0
    return {
        "run_id": run_id,
        "project": _safe_project(raw.get("project")),
        "task_description": _safe_text(
            raw.get("task_description"), MAX_STORED_TASK_CHARS
        ),
        "last_status": status,
        "last_step_seq": step_seq,
        "last_step_action": _safe_text(raw.get("last_step_action"), 64),
        "monitoring_state": state,
        "last_update": float(last_update) or time.time(),
    }


class RunMonitorStore:
    """Persist safe run-monitoring state in one JSON file."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self._lock = threading.RLock()
        self._records = {}
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        rows = data.get("runs") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            rows = []
        records = {}
        for item in rows:
            cleaned = _clean_record(item)
            if cleaned is not None:
                records[cleaned["run_id"]] = cleaned
        self._records = records

    def _save(self):
        payload = {
            "version": 1,
            "runs": list(self._records.values()),
        }
        temp_path = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(self.path.parent),
                prefix=".saarthi_runs_",
                suffix=".tmp",
                delete=False,
            ) as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                temp_path = Path(handle.name)
            temp_path.replace(self.path)
        except OSError:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def get(self, run_id):
        with self._lock:
            record = self._records.get(run_id)
            return dict(record) if record is not None else None

    def records(self):
        with self._lock:
            return [dict(record) for record in self._records.values()]

    def upsert(self, record):
        cleaned = _clean_record(record)
        if cleaned is None:
            return False
        with self._lock:
            self._records[cleaned["run_id"]] = cleaned
            self._prune_locked()
            self._save()
        return True

    def _prune_locked(self):
        """Remove oldest terminal/stopped records beyond the configured limit.

        Watching records are never removed. Terminal and stopped records are
        removed oldest-first only when the total exceeds _MAX_STORED_RECORDS.
        """
        if len(self._records) <= _MAX_STORED_RECORDS:
            return
        terminal_ids = [
            (record["last_update"], rid)
            for rid, record in self._records.items()
            if record.get("monitoring_state") in ("terminal", "stopped")
        ]
        terminal_ids.sort()
        to_remove = len(self._records) - _MAX_STORED_RECORDS
        for _, rid in terminal_ids[:to_remove]:
            self._records.pop(rid, None)

    def prune(self):
        """Public entry point for pruning old records."""
        with self._lock:
            self._prune_locked()
            self._save()
        return True
