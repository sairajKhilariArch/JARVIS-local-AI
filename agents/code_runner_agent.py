"""Run a Python snippet in an isolated subprocess and return its output.

Ported from Hermes Agent's ``execute_code`` tool. The code runs in a
separate process with a timeout, so a crash or infinite loop cannot
take down JARVIS. Only Python is supported today.

    agent = CodeRunnerAgent()
    print(agent.run("print(2 + 2)"))
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from agents.base import Agent
from config.settings import Settings

MAX_OUTPUT_CHARS = 8000
DEFAULT_TIMEOUT = 15


class CodeRunnerAgent(Agent):
    """Run short Python snippets and return their output."""

    name = "code_runner"
    description = (
        "Runs a Python code snippet in a separate process with a timeout "
        "and returns its printed output and errors."
    )

    def __init__(self, manager=None, timeout=None, python=None,
                 on_complete=None):
        self.manager = manager
        self.timeout = int(timeout or DEFAULT_TIMEOUT)
        self.python = python or sys.executable
        self.on_complete = on_complete
        self._running = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        self._running = True

    def stop(self):
        self._running = False

    @property
    def running(self):
        return self._running

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def run(self, code, timeout=None):
        return self.execute(code, timeout=timeout)

    def execute(self, code, timeout=None):
        code = self._extract_code(str(code or ""))
        if not code.strip():
            return "No code to run."
        timeout = int(timeout or self.timeout)
        # Write to a temp file so tracebacks show a real filename.
        try:
            fd, path = tempfile.mkstemp(suffix=".py", prefix="jarvis_run_")
            os.write(fd, code.encode("utf-8"))
            os.close(fd)
            result = subprocess.run(
                [self.python, path],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=self._minimal_env(),
            )
        except subprocess.TimeoutExpired:
            return f"The code timed out after {timeout} seconds."
        except FileNotFoundError:
            return "Python is not available to run the code."
        except Exception as error:
            return f"Could not run the code: {error}"
        finally:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:
                pass

        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()
        if len(stdout) > MAX_OUTPUT_CHARS:
            stdout = stdout[:MAX_OUTPUT_CHARS] + "\n... (output truncated)"
        if len(stderr) > MAX_OUTPUT_CHARS:
            stderr = stderr[:MAX_OUTPUT_CHARS] + "\n... (output truncated)"

        parts = []
        if stdout:
            parts.append("Output:\n" + stdout)
        if stderr:
            parts.append("Errors:\n" + stderr)
        if not parts:
            parts.append(f"Finished with exit code {result.returncode}, no output.")
        elif result.returncode != 0:
            parts.append(f"Exit code: {result.returncode}")
        return "\n\n".join(parts)

    def handle(self, text):
        """Reply to a code-run request, or None for other sentences."""
        message = str(text or "").strip()
        if not message:
            return None
        lowered = message.lower()
        triggers = (
            "run code", "run python", "execute code", "execute python",
            "run this code", "run the code", "python run",
        )
        if not any(t in lowered for t in triggers):
            # Also accept a fenced python block with a run verb.
            if "```" not in message or not any(
                w in lowered for w in ("run", "execute", "eval")
            ):
                return None
        code = self._extract_code(message)
        if not code.strip():
            return None
        return self.execute(code)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _extract_code(self, text):
        # Prefer fenced code blocks.
        fence = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
        if fence:
            return fence.group(1)
        # Otherwise, text after a colon.
        if ":" in text:
            candidate = text.split(":", 1)[1].strip()
            if candidate and "\n" in candidate or "=" in candidate or "print" in candidate:
                return candidate
        return text

    def _minimal_env(self):
        env = {}
        for name in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
                     "HOME", "PYTHONPATH"):
            value = os.environ.get(name)
            if value is not None:
                env[name] = value
        # Avoid user site-packages surprises.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env


# Backwards/alternate names.
ExecuteCodeAgent = CodeRunnerAgent
PythonRunnerAgent = CodeRunnerAgent
CodeExecutionAgent = CodeRunnerAgent