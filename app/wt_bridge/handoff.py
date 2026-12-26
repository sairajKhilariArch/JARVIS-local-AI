"""Thread-safe handoff preparation between the local bridge and JARVIS UI.

The bridge server runs on its own thread. ``SaarthiPage`` sends a safe snapshot
of its enabled/connection/project state to this coordinator on the Qt main
thread. A WTJSE handoff request uses that snapshot to prepare a draft with the
existing pure ``prepare_external_handoff`` rules. It never submits a task and
never activates a workspace.
"""

import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

from app.saarthi.ui_model import (
    SaarthiUiModel,
    connection_view,
    prepare_external_handoff,
)


def _utc_now(now=None) -> str:
    value = now() if callable(now) else (now or datetime.now(timezone.utc))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _project_brief(item):
    if not isinstance(item, dict):
        return None
    project_id = str(item.get("id") or "").strip()
    if not project_id or len(project_id) > 128:
        return None
    return {
        "id": project_id,
        "name": str(item.get("name") or "").strip()[:64],
        "folder": str(item.get("folder") or "").strip()[:4000],
        "folder_path": str(item.get("folder_path") or "").strip()[:4000],
    }


class BridgeHandoffCoordinator:
    """Prepare and hold JARVIS Saarthi drafts requested by WTJSE."""

    def __init__(
        self,
        on_prepared=None,
        *,
        on_projects_needed=None,
        max_pending=20,
        now=None,
        load_timeout=2.0,
        poll_interval=0.05,
    ):
        self._on_prepared = on_prepared if callable(on_prepared) else None
        self._on_projects_needed = (
            on_projects_needed if callable(on_projects_needed) else None
        )
        self._max_pending = max(1, int(max_pending))
        self._now = now
        self._load_timeout = max(0.0, float(load_timeout))
        self._poll_interval = max(0.01, float(poll_interval))
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._state = {
            "enabled": False,
            "worker_available": False,
            "connected": False,
            "projects": [],
            "active_project_id": "",
            "selected_project_id": "",
        }
        self._pending = OrderedDict()

    def update_state(self, snapshot):
        """Copy safe UI state on the caller thread."""

        if not isinstance(snapshot, dict):
            return
        projects = []
        raw_projects = snapshot.get("projects")
        if isinstance(raw_projects, list):
            for item in raw_projects:
                brief = _project_brief(item)
                if brief is not None:
                    projects.append(brief)
        state = {
            "enabled": bool(snapshot.get("enabled")),
            "worker_available": bool(snapshot.get("worker_available")),
            "connected": bool(snapshot.get("connected")),
            "projects": projects[:200],
            "active_project_id": str(snapshot.get("active_project_id") or "").strip()[:128],
            "selected_project_id": str(snapshot.get("selected_project_id") or "").strip()[:128],
        }
        with self._condition:
            self._state = state
            self._condition.notify_all()

    def _snapshot_state(self):
        with self._lock:
            return {
                "enabled": self._state["enabled"],
                "worker_available": self._state["worker_available"],
                "connected": self._state["connected"],
                "projects": [dict(item) for item in self._state["projects"]],
                "active_project_id": self._state["active_project_id"],
                "selected_project_id": self._state["selected_project_id"],
            }

    @staticmethod
    def _needs_projects(state):
        return bool(
            state["enabled"]
            and state["worker_available"]
            and not state["projects"]
        )

    def _load_projects_if_needed(self, state):
        """Ask JARVIS to load Saarthi projects and wait briefly for the result.

        The callback only schedules work on the JARVIS UI thread. The UI sends
        the new safe snapshot back through ``update_state``; this method never
        reads a widget or calls Saarthi directly.
        """

        callback = self._on_projects_needed
        if callback is None or not self._needs_projects(state):
            return state
        try:
            callback()
        except Exception:
            return state
        deadline = time.monotonic() + self._load_timeout
        with self._condition:
            while self._needs_projects(self._state):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(min(remaining, self._poll_interval))
        return self._snapshot_state()

    def state(self):
        with self._lock:
            return {
                "enabled": self._state["enabled"],
                "worker_available": self._state["worker_available"],
                "connected": self._state["connected"],
                "projects": [dict(item) for item in self._state["projects"]],
                "active_project_id": self._state["active_project_id"],
                "selected_project_id": self._state["selected_project_id"],
            }

    def pending_handoffs(self):
        with self._lock:
            return [dict(item) for item in self._pending.values()]

    def _snapshot_model(self, state):
        model = SaarthiUiModel(
            enabled=state["enabled"],
            host_url="",
            tls_status="TLS verification on",
        )
        model.projects = [dict(item) for item in state["projects"]]
        model.active_project_id = state["active_project_id"]
        model.selected_project_id = state["selected_project_id"]
        if state["enabled"] and state["connected"]:
            model.connection = {"key": "connected", "label": "Connected", "kind": "ok"}
        else:
            model.connection = connection_view(state["enabled"], None)
        return model

    def prepare(self, handoff_id, task):
        """Prepare one draft in JARVIS. No Saarthi task is submitted."""

        with self._lock:
            existing = self._pending.get(handoff_id)
            if existing is not None:
                return {
                    "accepted": True,
                    "reply": existing["reply"],
                    "project": dict(existing["project"]) if existing.get("project") else None,
                    "task": existing["task"],
                    "duplicate": True,
                }
            state = self._snapshot_state()

        state = self._load_projects_if_needed(state)
        model = self._snapshot_model(state)
        prepared = prepare_external_handoff(
            task,
            model,
            worker_available=state["worker_available"],
        )
        accepted = bool(prepared.get("accepted"))
        reply = str(prepared.get("reply") or "")
        project = prepared.get("project")
        record = {
            "handoff_id": handoff_id,
            "task": prepared.get("task") or str(task or "").strip(),
            "project": dict(project) if isinstance(project, dict) else None,
            "needs_activation": bool(prepared.get("needs_activation")),
            "permissions": dict(prepared.get("permissions") or {}),
            "accepted": accepted,
            "reply": reply,
            "created_at": _utc_now(self._now),
        }
        if accepted:
            with self._lock:
                self._pending[handoff_id] = record
                while len(self._pending) > self._max_pending:
                    self._pending.popitem(last=False)
                if isinstance(project, dict) and project.get("id"):
                    self._state["selected_project_id"] = str(project["id"])
            if self._on_prepared is not None:
                try:
                    self._on_prepared(dict(record))
                except Exception:
                    pass
            return {
                "accepted": True,
                "reply": reply,
                "project": dict(project) if isinstance(project, dict) else None,
                "task": record["task"],
            }
        return {
            "accepted": False,
            "reply": reply,
            "project": None,
            "task": record["task"],
        }
