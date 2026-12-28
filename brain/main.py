"""JARVIS Python brain.

stdin/stdout are the NDJSON protocol. All debug output goes to stderr or the
brain log. The planner runs in a worker thread, so pings and tool results keep
flowing while a task is waiting.
"""

import json
import re
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brain.jarvis.aliases import apply_aliases
from brain.jarvis.config import load as load_config
from brain.jarvis.ipc import Protocol
from brain.jarvis.logger import TraceLogger
from brain.jarvis.normalize import normalize
from brain.jarvis.ollama_client import OllamaClient
from brain.jarvis.planner import DID_NOT_UNDERSTAND, Planner
from brain.jarvis.stt import SpeechToText, SttError
from brain.jarvis.validator import validate_call, ValidationError


class Brain:
    def __init__(self, config, protocol):
        self.config = config
        self.protocol = protocol
        log_config = config.get("logging", {})
        self.logger = TraceLogger(
            ROOT / log_config.get("directory", "logs"),
            log_config.get("brain_file", "brain.jsonl"),
        )
        self.aliases = config.get("aliases", {})
        self.apps = config.get("apps", {}).get("allowed", [])
        self.folders = config.get("folders", {})
        self.limits = config.get("limits", {})
        ipc = config.get("ipc", {})
        self.tool_timeout = float(ipc.get("tool_timeout_s", 60))
        stt_config = config.get("stt", {})
        self.stt = SpeechToText(
            model_size=stt_config.get("model_size", "base"),
            device=stt_config.get("device", "cpu"),
            compute_type=stt_config.get("compute_type", "int8"),
        )
        ollama = config.get("ollama", {})
        self.ollama = OllamaClient(
            base_url=ollama.get("base_url", "http://localhost:11434"),
            model=ollama.get("model", "qwen2.5:7b-instruct"),
            timeout_s=ollama.get("timeout_s", 120),
        )
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.stop = threading.Event()
        self._counter = 0
        self._task_lock = threading.Lock()

    # ------------------------------------------------------------------

    def _task_id(self):
        with self._task_lock:
            self._counter += 1
            return f"t-{self._counter}-{int(time.time() * 1000)}"

    def speak(self, text, task_id=""):
        message = str(text or "").strip()
        if message:
            self.protocol.send("speak", text=message, task_id=task_id)
            self.logger.log(
                "speak", task_id=task_id, result=message
            )

    def status(self, text, task_id=""):
        self.protocol.send(
            "status", text=str(text or ""), task_id=task_id
        )
        self.logger.log("status", task_id=task_id, result=str(text or ""))

    def call_tool(self, task_id, tool, args):
        call_id = self.protocol.new_id()
        slot = self.protocol.begin_tool(call_id)
        self.protocol.send(
            "tool_call",
            message_id=call_id,
            call_id=call_id,
            task_id=task_id,
            tool=tool,
            args=args,
        )
        outcome = self.protocol.wait_tool(slot, self.tool_timeout)
        if outcome.get("error") == "timeout":
            return {
                "call_id": call_id,
                "ok": False,
                "output": "",
                "error": "timeout",
            }
        outcome["call_id"] = call_id
        return outcome

    # ------------------------------------------------------------------

    def _fast_path(self, text, task_id):
        match = re.fullmatch(r"open\s+([a-z ]+)", text)
        if not match:
            return None

        name = match.group(1).strip()
        if name not in self.apps:
            return None

        self.logger.log(
            "fast_path",
            task_id=task_id,
            route="fast_path",
            normalized=text,
            tool="open_app",
            args={"name": name},
        )
        outcome = self.call_tool(task_id, "open_app", {"name": name})

        if outcome.get("ok"):
            self.speak(outcome.get("output") or f"Opened {name}.", task_id)
        else:
            self.speak(
                outcome.get("error") or f"I could not open {name}.",
                task_id,
            )

        return outcome

    def run_text_task(self, task_id, raw_text):
        started = time.monotonic()
        normalized = normalize(raw_text)
        corrected, applied = apply_aliases(normalized, self.aliases)

        self.logger.log(
            "task_start",
            task_id=task_id,
            raw=raw_text,
            normalized=corrected,
            aliases=applied,
            route="text",
        )

        try:
            if not corrected:
                self.speak(DID_NOT_UNDERSTAND, task_id)
                return

            fast = self._fast_path(corrected, task_id)

            if fast is not None:
                return

            task = type("Task", (), {})()
            task.task_id = task_id
            task.route = "planner"
            planner = Planner(
                ask_model=self._ask_model,
                call_tool=lambda tool, args: self.call_tool(
                    task_id, tool, args
                ),
                config=self.config,
                logger=self.logger,
                speak=lambda text: self.speak(text, task_id),
                status=lambda text: self.status(text, task_id),
                max_steps=self.limits.get("max_steps", 8),
                timeout_s=self.limits.get("task_timeout_s", 120),
            )
            self.logger.set_task(task_id)
            planner.run(task, corrected)
        except Exception:
            self.logger.log(
                "error",
                task_id=task_id,
                result=traceback.format_exc(limit=6),
            )
            self.speak(DID_NOT_UNDERSTAND, task_id)
        finally:
            duration = int((time.monotonic() - started) * 1000)
            self.logger.log(
                "task_done",
                task_id=task_id,
                duration_ms=duration,
                normalized=corrected,
                aliases=applied,
            )
            self.protocol.send("turn_done", task_id=task_id)

    def _ask_model(self, messages):
        return self.ollama.ask(messages)

    def run_audio_task(self, task_id, pcm_b64, sample_rate):
        started = time.monotonic()
        self.status("transcribing", task_id)

        try:
            text = self.stt.transcribe_pcm(
                pcm_b64, sample_rate or 16000
            )
        except SttError as error:
            self.logger.log(
                "stt_error", task_id=task_id, result=str(error)
            )
            self.speak("I could not transcribe that.", task_id)
            self.protocol.send("turn_done", task_id=task_id)
            return
        except Exception as error:
            self.logger.log(
                "stt_error", task_id=task_id, result=str(error)
            )
            self.speak("I could not transcribe that.", task_id)
            self.protocol.send("turn_done", task_id=task_id)
            return

        if not text.strip():
            self.speak("I did not hear any speech.", task_id)
            self.protocol.send("turn_done", task_id=task_id)
            return

        self.logger.log(
            "transcript",
            task_id=task_id,
            raw=text,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        self.run_text_task(task_id, text)

    # ------------------------------------------------------------------

    def start_text(self, text, task_id=None):
        chip = str(task_id or "")
        task_id = chip or self._task_id()
        self.worker.submit(self.run_text_task, task_id, str(text or ""))
        return task_id

    def start_audio(self, pcm_b64, sample_rate, task_id=None):
        chip = str(task_id or "")
        task_id = chip or self._task_id()
        self.worker.submit(
            self.run_audio_task,
            task_id,
            str(pcm_b64 or ""),
            int(sample_rate or 16000),
        )
        return task_id


def _stderr(message):
    try:
        sys.stderr.write(str(message) + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def main():
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    config_path = sys.argv[1] if len(sys.argv) > 1 else None
    try:
        config = load_config(config_path)
    except Exception as error:
        _stderr(f"brain config error: {error}")
        return 2

    protocol = Protocol(sys.stdout)
    brain = Brain(config, protocol)
    protocol.send("ready")

    for line in sys.stdin:
        if brain.stop.is_set():
            break

        try:
            message = json.loads(line)
        except Exception:
            _stderr("brain: bad JSON line ignored")
            continue

        kind = str(message.get("type", ""))
        message_id = message.get("id")

        try:
            if kind == "ping":
                protocol.send("pong", message_id=message_id)
            elif kind == "shutdown":
                brain.stop.set()
                break
            elif kind == "user_text":
                brain.start_text(
                    message.get("text", ""),
                    message.get("task_id"),
                )
            elif kind == "user_audio":
                brain.start_audio(
                    message.get("pcm_b64", ""),
                    message.get("sample_rate", 16000),
                    message.get("task_id"),
                )
            elif kind == "tool_result":
                delivered = protocol.finish_tool(
                    message.get("call_id", ""),
                    message.get("ok", False),
                    message.get("output", ""),
                    message.get("error", ""),
                )
                if not delivered:
                    _stderr("brain: tool_result for unknown call")
            else:
                _stderr(f"brain: unknown type ignored: {kind}")
        except Exception as error:
            _stderr(f"brain: message handling error: {error}")

    brain.stop.set()
    protocol.cancel_tools()
    brain.worker.shutdown(wait=False, cancel_futures=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
