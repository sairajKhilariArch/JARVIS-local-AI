"""Schedule reminders and recurring tasks.

Ported from Hermes Agent's cron scheduler. Jobs are stored on disk and a
background thread runs them when they are due. Delivery is a simple
callback (print by default); the desktop UI can replace it.

    agent = SchedulerAgent()
    agent.schedule("drink water", in_minutes=30)
    print(agent.list_jobs())
"""

import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from agents.base import Agent
from config.settings import Settings

DEFAULT_PATH = Path(getattr(Settings, "PROJECT_ROOT", Path("."))) / "memory" / "scheduled_jobs.json"


def _now():
    return time.time()


class SchedulerAgent(Agent):
    """Schedule one-time and recurring jobs."""

    name = "scheduler"
    description = (
        "Schedules reminders and recurring tasks, stores them on disk, and "
        "runs them in the background when they are due."
    )

    def __init__(self, manager=None, path=None, on_due=None,
                 tick_seconds=10, on_complete=None):
        self.manager = manager
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.on_due = on_due or self._default_due
        self.tick_seconds = max(1, int(tick_seconds or 10))
        self.on_complete = on_complete
        self.jobs = []
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._running = False
        self._load()

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        self._running = True
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, daemon=True, name="scheduler"
            )
            self._thread.start()

    def stop(self):
        self._running = False
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None

    @property
    def running(self):
        return self._running

    # ------------------------------------------------------------------
    # persistence
    # ------------------------------------------------------------------

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        rows = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            rows = []
        with self._lock:
            self.jobs = [r for r in rows if isinstance(r, dict) and r.get("id")]

    def _save(self):
        with self._lock:
            payload = {"version": 1, "jobs": self.jobs}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                               encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def schedule(self, text, in_minutes=None, in_hours=None, in_seconds=None,
                every_minutes=None, every_hours=None, every_seconds=None,
                at_time=None, repeat=None):
        text = " ".join(str(text or "").split())
        if not text:
            return "What should I schedule?"
        delay = 0
        if in_seconds is not None:
            delay += int(in_seconds)
        if in_minutes is not None:
            delay += int(in_minutes) * 60
        if in_hours is not None:
            delay += int(in_hours) * 3600
        if delay <= 0 and at_time is None and not any(
            v is not None for v in (every_seconds, every_minutes, every_hours, repeat)
        ):
            delay = 60
        interval = None
        if every_seconds is not None:
            interval = int(every_seconds)
        if every_minutes is not None:
            interval = int(every_minutes) * 60
        if every_hours is not None:
            interval = int(every_hours) * 3600
        if repeat is not None and interval is None:
            interval = int(repeat)

        if at_time is not None:
            # daily at HH:MM
            now = datetime.now()
            try:
                hour, minute = str(at_time).split(":")
                hour, minute = int(hour), int(minute)
            except (ValueError, AttributeError):
                return "Time must be HH:MM."
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target <= now:
                target = target + timedelta(days=1)
            due = target.timestamp()
            interval = interval or 86400
        else:
            due = _now() + delay

        job = {
            "id": uuid.uuid4().hex[:8],
            "text": text,
            "due": due,
            "interval": interval,
            "enabled": True,
            "created": _now(),
            "last_run": None,
            "run_count": 0,
        }
        with self._lock:
            self.jobs.append(job)
        self._save()
        when = datetime.fromtimestamp(due).strftime("%Y-%m-%d %H:%M")
        if interval:
            return f"Scheduled (id {job['id']}): '{text}' every {interval}s, first at {when}."
        return f"Scheduled (id {job['id']}): '{text}' at {when}."

    def list_jobs(self, include_disabled=False):
        with self._lock:
            rows = [j for j in self.jobs if include_disabled or j.get("enabled", True)]
        if not rows:
            return "No scheduled jobs."
        lines = ["Scheduled jobs:"]
        for job in rows:
            when = datetime.fromtimestamp(job["due"]).strftime("%Y-%m-%d %H:%M")
            state = "on" if job.get("enabled", True) else "off"
            repeat = f", every {job['interval']}s" if job.get("interval") else ""
            lines.append(f"- [{job['id']}] {state} '{job['text']}' at {when}{repeat}")
        return "\n".join(lines)

    def cancel(self, job_id):
        with self._lock:
            before = len(self.jobs)
            self.jobs = [j for j in self.jobs if j.get("id") != job_id]
            removed = len(self.jobs) != before
        if removed:
            self._save()
            return f"Cancelled job {job_id}."
        return f"No job with id {job_id}."

    def pause(self, job_id):
        return self._set_enabled(job_id, False)

    def resume(self, job_id):
        return self._set_enabled(job_id, True)

    def _set_enabled(self, job_id, value):
        with self._lock:
            for job in self.jobs:
                if job.get("id") == job_id:
                    job["enabled"] = bool(value)
                    self._save()
                    return f"Job {job_id} {'enabled' if value else 'disabled'}."
        return f"No job with id {job_id}."

    def run_now(self, job_id):
        with self._lock:
            target = None
            for job in self.jobs:
                if job.get("id") == job_id:
                    target = job
                    break
        if target is None:
            return f"No job with id {job_id}."
        self._execute(target)
        return f"Ran job {job_id}."

    def handle(self, text):
        """Reply to a scheduling request, or None for other sentences."""
        message = str(text or "").strip()
        if not message:
            return None
        lowered = message.lower()
        if any(w in lowered for w in ("list jobs", "list scheduled", "show jobs",
                                      "show scheduled", "scheduled jobs")):
            return self.list_jobs()
        if "cancel" in lowered or "delete job" in lowered or "remove job" in lowered:
            m = re.search(r"\b([a-f0-9]{6,8})\b", message)
            if m:
                return self.cancel(m.group(1))
        # schedule
        triggers = ("schedule", "remind me", "reminder", "every ", "in ",
                    "at ", "run every")
        if not any(t in lowered for t in triggers):
            return None
        # Parse simple forms.
        job_text = self._extract_text(message)
        # every X
        m = re.search(r"every\s+(\d+)\s*(second|seconds|minute|minutes|hour|hours|min|mins|hr|hrs|sec|secs)",
                      lowered)
        if m:
            n = int(m.group(1))
            unit = m.group(2)
            seconds = self._to_seconds(n, unit)
            return self.schedule(job_text, every_seconds=seconds)
        # in X
        m = re.search(r"in\s+(\d+)\s*(second|seconds|minute|minutes|hour|hours|min|mins|hr|hrs|sec|secs)",
                      lowered)
        if m:
            n = int(m.group(1))
            unit = m.group(2)
            seconds = self._to_seconds(n, unit)
            return self.schedule(job_text, in_seconds=seconds)
        # at HH:MM
        m = re.search(r"at\s+(\d{1,2}):(\d{2})", lowered)
        if m:
            return self.schedule(job_text, at_time=f"{m.group(1)}:{m.group(2)}")
        return None

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _extract_text(self, message):
        # Remove scheduling keywords and time phrases.
        text = message
        for word in ("schedule", "remind me to", "remind me", "reminder to",
                     "reminder", "every", "in", "at", "run"):
            text = re.sub(r"\b" + re.escape(word) + r"\b", " ", text, flags=re.I)
        # Remove time phrases.
        text = re.sub(r"\d+\s*(second|seconds|minute|minutes|hour|hours|min|mins|hr|hrs|sec|secs)",
                      " ", text, flags=re.I)
        text = re.sub(r"\d{1,2}:\d{2}", " ", text)
        text = " ".join(text.split()).strip(" .!?")
        return text if text else message

    def _to_seconds(self, n, unit):
        u = unit.lower()
        if u.startswith("hour") or u in ("hr", "hrs"):
            return n * 3600
        if u.startswith("minute") or u in ("min", "mins"):
            return n * 60
        return n

    def _default_due(self, job):
        print(f"\n[Scheduled] {job['text']}")

    def _execute(self, job):
        try:
            self.on_due(job)
        except Exception as error:
            print(f"\n[Scheduled job {job['id']} failed: {error}]")
        with self._lock:
            job["last_run"] = _now()
            job["run_count"] = job.get("run_count", 0) + 1
            if job.get("interval"):
                job["due"] = _now() + int(job["interval"])
            else:
                job["enabled"] = False
        self._save()

    def _loop(self):
        while not self._stop.is_set():
            now = _now()
            due_jobs = []
            with self._lock:
                for job in self.jobs:
                    if job.get("enabled", True) and job.get("due", 0) <= now:
                        due_jobs.append(job)
            for job in due_jobs:
                self._execute(job)
            self._stop.wait(self.tick_seconds)


# Backwards/alternate names.
CronAgent = SchedulerAgent
CronJobAgent = SchedulerAgent
ReminderAgent = SchedulerAgent
TaskSchedulerAgent = SchedulerAgent