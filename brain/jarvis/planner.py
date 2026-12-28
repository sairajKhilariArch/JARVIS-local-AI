"""Bounded planner loop for one task."""

import json
import time

from brain.jarvis.memory import TaskMemory
from brain.jarvis.validator import ValidationError, tool_prompt, validate_call
from brain.jarvis.ollama_client import PlannerUnavailable


SYSTEM = """You are JARVIS, the brain of a desktop assistant.
You plan one task with the tools below. The Rust body is the only part that
touches the computer. Never claim that something happened without a tool
result. Never build a YouTube or Google URL; use the search tools with query
words only. Never use shell commands, file deletion, installs or arbitrary
paths.

Tools:
{tools}

Answer with JSON only:
{{"next":"call","tool":"tool_name","args":{{...}},"say":"short sentence"}}
or
{{"next":"done","say":"short answer that cites the tool result"}}

Before "done" for a tool task, at least one tool result must be successful.
"""

DID_NOT_UNDERSTAND = "I didn't understand that. Please rephrase."
PLANNER_DOWN = "The planner is unavailable."
EVIDENCE_ERROR = "No successful tool result supports that answer. Use a tool."


class Planner:
    def __init__(
        self,
        ask_model,
        call_tool,
        config,
        logger,
        speak=None,
        status=None,
        max_steps=8,
        timeout_s=120,
        clock=time.monotonic,
    ):
        self.ask_model = ask_model
        self.call_tool = call_tool
        self.config = config
        self.logger = logger
        self.speak = speak or (lambda text: None)
        self.status = status or (lambda text: None)
        self.max_steps = int(max_steps)
        self.timeout_s = float(timeout_s)
        self.clock = clock

    # ------------------------------------------------------------------

    def _messages(self, text):
        return [
            {
                "role": "system",
                "content": SYSTEM.format(tools=tool_prompt()),
            },
            {"role": "user", "content": text},
        ]

    def _fail(self, message):
        self.speak(message)
        return {"ok": False, "say": message}

    def run(self, task, text):
        started = self.clock()
        memory = TaskMemory(task.task_id)
        messages = self._messages(text)
        validation_retry = False

        for step in range(1, self.max_steps + 1):
            if self.clock() - started > self.timeout_s:
                return self._fail(
                    "I stopped because the task took too long. "
                    + self._tried(memory)
                )

            try:
                decision = self.ask_model(messages)
            except PlannerUnavailable:
                return self._fail(PLANNER_DOWN)
            except Exception:
                return self._fail(PLANNER_DOWN)

            if not isinstance(decision, dict):
                decision = {}

            next_step = str(decision.get("next", "")).lower()
            say = str(decision.get("say", "") or "").strip()

            if next_step == "done":
                if memory.calls and not memory.has_evidence:
                    if not validation_retry:
                        validation_retry = True
                        messages.append({
                            "role": "assistant",
                            "content": json.dumps(decision, ensure_ascii=False),
                        })
                        messages.append({
                            "role": "user",
                            "content": EVIDENCE_ERROR,
                        })
                        continue
                    return self._fail(DID_NOT_UNDERSTAND)

                if not say:
                    say = "Done."

                self.speak(say)
                self.logger.log(
                    "done",
                    plan_step=step,
                    result=say,
                    route=task.route,
                )
                return {"ok": True, "say": say}

            if next_step != "call":
                if not validation_retry:
                    validation_retry = True
                    messages.append({
                        "role": "assistant",
                        "content": json.dumps(decision, ensure_ascii=False),
                    })
                    messages.append({
                        "role": "user",
                        "content": (
                            "Bad answer. Use next=call or next=done, "
                            "and JSON only."
                        ),
                    })
                    continue
                return self._fail(DID_NOT_UNDERSTAND)

            tool = str(decision.get("tool", "") or "").strip()
            args = decision.get("args")

            try:
                checked = validate_call(tool, args, self.config)
            except ValidationError as error:
                if not validation_retry:
                    validation_retry = True
                    messages.append({
                        "role": "assistant",
                        "content": json.dumps(decision, ensure_ascii=False),
                    })
                    messages.append({
                        "role": "user",
                        "content": (
                            f"Tool call rejected: {error}. Retry once with "
                            "a valid call."
                        ),
                    })
                    continue
                return self._fail(DID_NOT_UNDERSTAND)

            if say:
                self.speak(say)

            self.status("working")
            memory.add_call(tool, checked)
            self.logger.log(
                "tool_call",
                plan_step=step,
                tool=tool,
                args=checked,
                route=task.route,
            )

            started_call = self.clock()
            outcome = self.call_tool(tool, checked)
            duration = int((self.clock() - started_call) * 1000)

            if not isinstance(outcome, dict):
                outcome = {
                    "ok": False,
                    "error": "The body returned a bad tool result.",
                }

            memory.add_result(tool, checked, outcome)
            self.logger.log(
                "tool_result",
                plan_step=step,
                tool=tool,
                args=checked,
                result=outcome.get("output") or outcome.get("error") or "",
                duration_ms=duration,
                route=task.route,
            )

            if not outcome.get("ok"):
                same = [
                    item for item in memory.results
                    if not item["ok"]
                    and item["tool"] == tool
                    and item["args"] == checked
                ]
                if len(same) >= 2:
                    return self._fail(
                        "I stopped after the same call failed twice. "
                        + self._tried(memory)
                    )

            messages.append({
                "role": "assistant",
                "content": json.dumps(decision, ensure_ascii=False),
            })
            messages.append({
                "role": "user",
                "content": (
                    "Tool result for {tool}:\n"
                    "ok={ok}\noutput={output}\nerror={error}"
                ).format(
                    tool=tool,
                    ok=bool(outcome.get("ok")),
                    output=str(outcome.get("output") or "")[:6000],
                    error=str(outcome.get("error") or "")[:2000],
                ),
            })

        return self._fail(
            f"I stopped after {self.max_steps} steps. " + self._tried(memory)
        )

    @staticmethod
    def _tried(memory):
        if not memory.results:
            return "I did not run a tool."
        parts = [
            f"{item['tool']} ({'ok' if item['ok'] else 'failed'})"
            for item in memory.results
        ]
        return "I tried: " + ", ".join(parts) + "."
