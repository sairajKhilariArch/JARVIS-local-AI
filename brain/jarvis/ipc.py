"""NDJSON protocol helpers for the brain."""

import json
import threading
import uuid


class Protocol:
    """Writes one JSON object per line and correlates tool results."""

    def __init__(self, output, input_ids=None):
        self.output = output
        self._lock = threading.Lock()
        self._counter = 0
        self._pending = {}
        self._pending_lock = threading.Lock()
        self._closed = False

    def new_id(self):
        with self._lock:
            self._counter += 1
            return f"b-{self._counter}-{uuid.uuid4().hex[:8]}"

    def send(self, kind, message_id=None, **fields):
        message = {
            "id": message_id or self.new_id(),
            "type": str(kind),
        }
        message.update(fields)

        try:
            line = json.dumps(message, ensure_ascii=False)
            with self._lock:
                self.output.write(line + "\n")
                self.output.flush()
        except Exception:
            self._closed = True

        return message["id"]

    def send_error(self, text, message_id=None):
        return self.send("status", message_id=message_id, text=str(text))

    # ------------------------------------------------------------------

    def begin_tool(self, call_id):
        event = threading.Event()
        slot = {"event": event, "result": None}

        with self._pending_lock:
            self._pending[call_id] = slot

        return slot

    def finish_tool(self, call_id, ok, output="", error=""):
        with self._pending_lock:
            slot = self._pending.pop(call_id, None)

        if slot is None:
            return False

        slot["result"] = {
            "call_id": call_id,
            "ok": bool(ok),
            "output": str(output or ""),
            "error": str(error or ""),
        }
        slot["event"].set()
        return True

    def wait_tool(self, slot, timeout):
        if not slot["event"].wait(timeout):
            return {
                "call_id": "",
                "ok": False,
                "output": "",
                "error": "timeout",
            }
        return slot["result"]

    def cancel_tools(self):
        with self._pending_lock:
            slots = list(self._pending.values())
            self._pending.clear()

        for slot in slots:
            slot["result"] = {
                "call_id": "",
                "ok": False,
                "output": "",
                "error": "shutdown",
            }
            slot["event"].set()


class InMemoryLink:
    """A small test link with two queues and no process."""

    def __init__(self):
        self.sent = []
        self.lock = threading.Lock()

    def send(self, kind, message_id=None, **fields):
        message = {
            "id": message_id or f"t-{len(self.sent) + 1}",
            "type": kind,
        }
        message.update(fields)
        with self.lock:
            self.sent.append(message)
        return message["id"]

    def of_type(self, kind):
        with self.lock:
            return [item for item in self.sent if item["type"] == kind]
