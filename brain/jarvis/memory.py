"""Per-task memory. It is thrown away when the task ends."""

from dataclasses import dataclass, field


@dataclass
class TaskMemory:
    task_id: str
    results: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    validation_errors: int = 0

    def add_call(self, tool, args):
        self.calls.append((tool, args))

    def add_result(self, tool, args, outcome):
        self.results.append({
            "tool": tool,
            "args": args,
            "ok": bool(outcome.get("ok")),
            "output": str(outcome.get("output") or ""),
            "error": str(outcome.get("error") or ""),
        })

    @property
    def has_evidence(self):
        return any(result["ok"] for result in self.results)

    def clear(self):
        self.results.clear()
        self.calls.clear()
        self.validation_errors = 0
