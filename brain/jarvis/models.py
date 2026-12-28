"""Small data objects shared by the brain."""

from dataclasses import dataclass, field


@dataclass
class ToolCall:
    tool: str
    args: dict
    call_id: str = ""


@dataclass
class ToolOutcome:
    call_id: str
    ok: bool
    output: str = ""
    error: str = ""


@dataclass
class Task:
    task_id: str
    raw_text: str = ""
    normalized: str = ""
    aliases: list = field(default_factory=list)
    route: str = ""
    results: list = field(default_factory=list)
    tried: list = field(default_factory=list)
    started_at: float = 0.0
