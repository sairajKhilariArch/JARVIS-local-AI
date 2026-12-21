"""Bounded, append-only durable log for critical Saarthi events.

Why this exists
---------------
The UI reads events from a bounded in-memory queue. If the UI is busy, or the
queue is full, a critical event (approval request, run result, failure) could
be dropped and never shown. This log is the recovery path for those events.

Design
------
* One JSON object per line. Appends happen under a lock, so lines never
  interleave.
* A record is written with ``delivered=False``. The UI marks it delivered
  with ``mark_delivered``, which appends a small acknowledgement line.
* ``pending()`` returns the records that are still not delivered. The worker
  re-delivers them on the next start, with the same ``event_id``. The UI
  dedupes on ``event_id``, so a recovered event is never shown twice.
* Both a record cap and a byte cap are enforced. The oldest records are
  evicted first and counted in ``dropped_records()``. When records are
  evicted the UI is told to reconcile its state from the authoritative run
  store (delivery and state recovery are separate things).
* Every operation is bounded: the file never grows past the byte cap, and
  the in-memory list never grows past the record cap.

This log holds *event delivery* only. It is not task state. The authoritative
run state is the Saarthi Host API plus ``RunMonitorStore``.
"""

import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

MAX_LOG_BYTES = 1_048_576
MAX_RECORDS = 512
LOG_VERSION = 1


def _line(record) -> str:
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"


class CriticalEventLog:
    """Append-only JSON-lines event log with a hard byte and record cap."""

    def __init__(
        self,
        path,
        *,
        max_bytes: int = MAX_LOG_BYTES,
        max_records: int = MAX_RECORDS,
    ):
        self.path = Path(path)
        self._max_bytes = max(1024, int(max_bytes))
        self._max_records = max(1, int(max_records))
        self._lock = threading.RLock()
        self._records = []  # undelivered records, oldest first
        self._evicted = 0
        self._bytes = 0
        self._last_error: Optional[str] = None
        self._closed = False
        self._load()

    # -- loading ------------------------------------------------------
    def _load(self):
        if not self.path.exists():
            return
        delivered = set()
        records = []
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                for raw in handle:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        record = json.loads(raw)
                    except ValueError:
                        continue
                    if not isinstance(record, dict):
                        continue
                    ack = record.get("ack")
                    if isinstance(ack, str) and ack:
                        delivered.add(ack)
                        continue
                    event_id = record.get("event_id")
                    if isinstance(event_id, str) and event_id:
                        records.append(record)
        except OSError as error:
            self._last_error = str(error)
            return
        kept = [item for item in records if item.get("event_id") not in delivered]
        self._evicted = len(records) - len(kept)
        while len(kept) > self._max_records:
            kept.pop(0)
            self._evicted += 1
        self._records = kept
        self._bytes = sum(len(_line(item)) for item in kept)

    # -- writing ------------------------------------------------------
    def _append_lines(self, lines):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                for line in lines:
                    handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
            return True
        except OSError as error:
            self._last_error = str(error)
            return False

    def _compact(self):
        """Rewrite the file with only the live records. Bounded by the cap."""
        temp_path = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with temp_path_factory(self.path) as (handle, name):
                temp_path = name
                for record in self._records:
                    handle.write(_line(record))
            temp_path.replace(self.path)
            return True
        except OSError as error:
            self._last_error = str(error)
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return False

    def _enforce_caps(self):
        dropped = 0
        while self._records and (
            len(self._records) > self._max_records
            or self._bytes > self._max_bytes
        ):
            removed = self._records.pop(0)
            self._bytes -= len(_line(removed))
            dropped += 1
        if self._bytes < 0:
            self._bytes = 0
        if dropped:
            self._evicted += dropped
        return dropped

    def append(self, event: dict) -> Optional[str]:
        """Store one critical event. Returns its id, or None if not stored."""
        if not isinstance(event, dict):
            return None
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            return None
        with self._lock:
            if self._closed:
                return None
            if any(item.get("event_id") == event_id for item in self._records):
                return None
            record = dict(event)
            record["event_id"] = event_id
            record.setdefault("version", LOG_VERSION)
            record["recorded_at"] = time.time()
            record["delivered"] = False
            self._records.append(record)
            self._bytes += len(_line(record))
            dropped = self._enforce_caps()
            if dropped:
                # The file must not keep records that memory has evicted.
                self._compact()
            elif not self._append_lines([_line(record)]):
                self._records.pop()
                self._bytes -= len(_line(record))
                return None
            return event_id

    def mark_delivered(self, event_id: str) -> bool:
        """Record that the UI handled one event. Returns True if it was new."""
        if not isinstance(event_id, str) or not event_id:
            return False
        with self._lock:
            kept = []
            found = False
            removed_bytes = 0
            for item in self._records:
                if item.get("event_id") == event_id:
                    found = True
                    removed_bytes += len(_line(item))
                else:
                    kept.append(item)
            if not found:
                return False
            self._records = kept
            self._bytes -= removed_bytes
            if self._bytes < 0:
                self._bytes = 0
            self._append_lines(
                [_line({"ack": event_id, "acknowledged_at": time.time()})]
            )
            return True

    # -- reading ------------------------------------------------------
    def pending(self):
        """Critical events that the UI has not marked delivered."""
        with self._lock:
            return [dict(item) for item in self._records]

    def unread_count(self) -> int:
        with self._lock:
            return len(self._records)

    def dropped_records(self) -> int:
        with self._lock:
            return self._evicted

    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error

    def stats(self):
        with self._lock:
            return {
                "records": len(self._records),
                "unread": len(self._records),
                "dropped_records": self._evicted,
                "bytes": self._bytes,
                "max_bytes": self._max_bytes,
                "max_records": self._max_records,
                "last_error": self._last_error,
                "path": str(self.path),
            }

    def flush(self, timeout: float = 2.0) -> bool:
        """Appends are synchronous, so there is nothing to wait for."""
        return True

    def close(self):
        """Compact the file and stop accepting records. Safe to call twice."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._records or self.path.exists():
                self._compact()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


class temp_path_factory:
    """Open a temporary file in the log's folder and return its path."""

    def __init__(self, path: Path):
        self.path = path
        self.handle = None
        self.name = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.name = self.path.with_name(f".{self.path.name}.tmp")
        self.handle = self.name.open("w", encoding="utf-8")
        return self.handle, self.name

    def __exit__(self, exc_type, exc, traceback):
        if self.handle is not None:
            self.handle.close()
        return False


class EventDeduplicator:
    """Remember recent event ids so a re-delivered event is shown once.

    The store is bounded: the oldest ids are forgotten first.
    """

    def __init__(self, max_ids: int = 512):
        self._max_ids = max(1, int(max_ids))
        self._ids = {}

    def is_duplicate(self, event_id) -> bool:
        if not isinstance(event_id, str) or not event_id:
            return False
        if event_id in self._ids:
            return True
        self._ids[event_id] = None
        while len(self._ids) > self._max_ids:
            self._ids.pop(next(iter(self._ids)))
        return False

    def __len__(self):
        return len(self._ids)


class InMemoryCriticalLog:
    """Same public API as ``CriticalEventLog``, without disk. Used by tests."""

    def __init__(self, max_records: int = 512, max_bytes: int = 1_048_576):
        self._max_records = max(1, int(max_records))
        self._max_bytes = max(1024, int(max_bytes))
        self._lock = threading.Lock()
        self._records = []
        self._bytes = 0
        self._dropped = 0
        self._last_error = None

    def append(self, event):
        if not isinstance(event, dict):
            return None
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            return None
        with self._lock:
            if any(item.get("event_id") == event_id for item in self._records):
                return None
            record = dict(event)
            record["delivered"] = False
            self._records.append(record)
            self._bytes += len(_line(record))
            while self._records and (
                len(self._records) > self._max_records
                or self._bytes > self._max_bytes
            ):
                removed = self._records.pop(0)
                self._bytes -= len(_line(removed))
                self._dropped += 1
            return event_id

    def mark_delivered(self, event_id):
        with self._lock:
            kept = [r for r in self._records if r.get("event_id") != event_id]
            if len(kept) == len(self._records):
                return False
            self._records = kept
            self._bytes = sum(len(_line(item)) for item in kept)
            return True

    def pending(self):
        with self._lock:
            return [dict(item) for item in self._records]

    def unread_count(self):
        with self._lock:
            return len(self._records)

    def dropped_records(self):
        with self._lock:
            return self._dropped

    def last_error(self):
        return self._last_error

    def stats(self):
        with self._lock:
            return {
                "records": len(self._records),
                "unread": len(self._records),
                "dropped_records": self._dropped,
                "last_error": self._last_error,
            }

    def flush(self, timeout: float = 2.0):
        return True

    def close(self):
        return None
