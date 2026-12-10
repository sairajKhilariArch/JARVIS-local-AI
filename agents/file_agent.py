"""
A background agent for file work.

One daemon thread pulls jobs from a queue, so the chat stays responsive while
a file is being written. Jobs are new writes, appends, edits and folder
creates inside the allowed folders. Existing files are never overwritten by a
write, and protected system paths stay blocked.

    agent = FileAgent()
    agent.start()
    task = agent.submit("write", "Documents", "notes.txt", "hello")
    result = agent.wait(task, timeout=5)
"""

import queue
import re
import threading
import time
from pathlib import Path
from uuid import uuid4

from .base import Agent
from computer_control.file_commands import FileController
from computer_control.files import FileAccessError, FileManager


OK = "ok"
ERROR = "error"

SED_SCRIPT = re.compile(
    r"^s(?P<delimiter>[^a-zA-Z0-9])(?P<old>.*?)(?P=delimiter)"
    r"(?P<new>.*?)(?P=delimiter)(?P<flags>[A-Za-z]*)$"
)


def _apply_sed(original, expressions):
    """Apply simple s/old/new/ expressions, line by line unless /g."""

    updated = original

    for expression in expressions:
        match = SED_SCRIPT.match(expression)

        if match is None:
            return None

        old = match.group("old")
        new = match.group("new")
        flags = match.group("flags")

        if "g" in flags:
            updated = updated.replace(old, new)
        else:
            lines = updated.splitlines(keepends=True)
            updated = "".join(
                line.replace(old, new, 1) if old in line else line
                for line in lines
            )

    return updated


class FileAgent(Agent):
    """Runs file jobs on a daemon thread and keeps the results."""

    name = "file"
    description = "Creates, writes, appends and edits files in the allowed folders."

    def __init__(self, manager=None, controller=None, on_complete=None):
        if manager is None:
            manager = FileManager()

        self.manager = manager
        self.controller = controller or FileController(manager=manager)
        self._jobs = queue.Queue()
        self._results = {}
        self._lock = threading.Lock()
        self._on_complete = on_complete
        self._thread = None
        self._stop = threading.Event()
        self._running = False

    def make_job(self, text):
        """Turn a chat or shell-style request into a job, or None."""

        return self.controller.make_job(text)


    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        """Start the worker. Safe to call more than once."""

        if self._running:
            return

        self._running = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="jarvis-background-agent",
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        """Ask the worker to finish its current job and exit."""

        self._stop.set()
        self._jobs.put(None)

        if self._thread is not None:
            self._thread.join(timeout=2)

        self._running = False

    @property
    def running(self):
        """True while the worker thread is alive."""

        return self._running

    # ------------------------------------------------------------------
    # jobs
    # ------------------------------------------------------------------

    def submit(
        self,
        action,
        folder=None,
        name=None,
        content=None,
        old_text=None,
        new_text=None,
        replace_all=False,
        metadata=None,
        path=None,
        parents=False,
        sed_expressions=None,
    ):
        """Queue a job and return its task id immediately."""

        job = {
            "id": uuid4().hex,
            "action": action,
            "folder": folder,
            "name": name,
            "content": content,
            "old_text": old_text,
            "new_text": new_text,
            "replace_all": bool(replace_all),
            "submitted": time.time(),
            "metadata": dict(metadata or {}),
            "path": path,
            "parents": bool(parents),
            "sed_expressions": list(sed_expressions or []),
        }
        self._jobs.put(job)
        return job["id"]

    def wait(self, task_id, timeout=None):
        """Block until the job finishes, or return None on timeout."""

        deadline = None if timeout is None else time.time() + timeout

        while True:
            with self._lock:
                result = self._results.get(task_id)

            if result is not None:
                return result

            if deadline is not None and time.time() >= deadline:
                return None

            time.sleep(0.02)

    def result(self, task_id):
        """The stored result for a task, or None if it has not finished."""

        with self._lock:
            return self._results.get(task_id)

    # ------------------------------------------------------------------
    # worker
    # ------------------------------------------------------------------

    def _run(self):
        while not self._stop.is_set():
            try:
                job = self._jobs.get(timeout=0.25)
            except queue.Empty:
                continue

            if job is None:
                break

            result = self._execute(job)

            with self._lock:
                self._results[job["id"]] = result

            if self._on_complete is not None:
                try:
                    self._on_complete(job, result)
                except Exception:
                    # A broken callback must never kill the worker.
                    pass

    def _execute(self, job):
        started = time.time()

        try:
            if job["action"] == "mkdir":
                if job.get("path"):
                    target = Path(job["path"]).expanduser()
                    self.manager.ensure_allowed(target, modify=True)

                    if job.get("parents"):
                        target.mkdir(parents=True, exist_ok=False)
                    else:
                        target.mkdir()

                    message = f"Created the folder '{target.name}'."
                else:
                    target = self.manager.create_folder(job["name"], job["folder"])
                    message = (
                        f"Created the folder '{target.name}' in {target.parent.name}."
                    )
            elif job["action"] == "write":
                target = self.manager.save_text(
                    self._target(job), job["content"] or ""
                )
                message = (
                    f"Saved '{target.name}' in {target.parent.name} "
                    f"({len(str(job['content']).encode('utf-8'))} bytes)."
                )
            elif job["action"] == "append":
                target = self._target(job)

                if not target.exists():
                    raise FileAccessError(
                        f"'{job['name']}' does not exist; "
                        "I will not create it by appending."
                    )

                original = target.read_text(encoding="utf-8", errors="replace")
                target = self._atomic_write(
                    target, original + str(job["content"] or "")
                )
                message = f"Appended to '{target.name}' in {target.parent.name}."
            elif job["action"] == "edit":
                target = self._target(job)

                if not target.exists():
                    raise FileAccessError(
                        f"'{job['name']}' does not exist; "
                        "I will not create it by editing."
                    )

                original = target.read_text(encoding="utf-8", errors="replace")
                old_text = "" if job["old_text"] is None else str(job["old_text"])
                new_text = "" if job["new_text"] is None else str(job["new_text"])

                if old_text == "":
                    updated = original + new_text
                else:
                    count = original.count(old_text)

                    if count == 0:
                        raise FileAccessError(
                            "That text is not in the file, so nothing was changed."
                        )

                    if count > 1 and not job["replace_all"]:
                        raise FileAccessError(
                            f"That text appears {count} times; "
                            "be more specific or say replace all."
                        )

                    updated = original.replace(old_text, new_text)

                if updated == original:
                    raise FileAccessError("Nothing changed.")

                target = self._atomic_write(target, updated)
                message = f"Updated '{target.name}' in {target.parent.name}."
            elif job["action"] == "sed":
                target = self._target(job)

                if not target.exists():
                    raise FileAccessError(
                        f"'{target.name}' does not exist; "
                        "I will not create it by editing."
                    )

                original = target.read_text(encoding="utf-8", errors="replace")
                updated = _apply_sed(original, job.get("sed_expressions") or [])

                if updated is None:
                    raise FileAccessError(
                        "That sed expression is not one I understand."
                    )

                if updated == original:
                    raise FileAccessError("Nothing changed.")

                target = self._atomic_write(target, updated)
                message = f"Updated '{target.name}' in {target.parent.name}."
            else:
                raise FileAccessError(
                    f"Unknown background job: {job['action']}"
                )

            return {
                "id": job["id"],
                "status": OK,
                "message": message,
                "path": str(target),
                "seconds": round(time.time() - started, 3),
            }
        except FileAccessError as error:
            return {
                "id": job["id"],
                "status": ERROR,
                "message": str(error),
                "seconds": round(time.time() - started, 3),
            }
        except OSError:
            return {
                "id": job["id"],
                "status": ERROR,
                "message": (
                    "Windows refused the file action, or the file is in use."
                ),
                "seconds": round(time.time() - started, 3),
            }

    def _target(self, job):
        """Resolve a job to a path, expanding a full path or folder/name."""

        if job.get("path"):
            target = Path(job["path"]).expanduser()

            if not target.is_absolute():
                target = Path(self.manager.default_folder) / target

            self.manager.ensure_allowed(target, modify=True)

            if not target.parent.exists():
                target.parent.mkdir(parents=True, exist_ok=True)

            return target

        return self._path(job)

    def _path(self, job):
        folder = job.get("folder") or self.manager.default_folder
        return self.manager.folder_by_name(folder) / str(job["name"]).strip()

    @staticmethod
    def _atomic_write(target, text):
        """Write through a temp file so a crash cannot leave half a file."""

        temp = target.with_name(target.name + ".jarvis-tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(target)
        return target