import time

from brain.jarvis.memory import TaskMemory
from brain.jarvis.ollama_client import PlannerUnavailable
from brain.jarvis.planner import Planner


CONFIG = {
    "apps": {"allowed": ["brave", "notepad"]},
    "folders": {"downloads": "/tmp"},
}


class FakeLogger:
    def __init__(self):
        self.rows = []
        self.task_id = ""

    def set_task(self, task_id):
        self.task_id = task_id

    def log(self, event, **fields):
        self.rows.append((event, fields))


class Task:
    task_id = "task-1"
    route = "planner"


def make_planner(responses, outcomes=None):
    replies = list(responses)
    calls = []

    def ask(_messages):
        if not replies:
            raise PlannerUnavailable("empty")
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def call(tool, args):
        calls.append((tool, args))
        if outcomes:
            return outcomes.pop(0)
        return {"ok": True, "output": "done", "error": ""}

    spoken = []
    planner = Planner(
        ask_model=ask,
        call_tool=call,
        config=CONFIG,
        logger=FakeLogger(),
        speak=spoken.append,
        max_steps=4,
        timeout_s=10,
    )
    return planner, calls, spoken


def test_call_then_done_with_evidence():
    planner, calls, spoken = make_planner([
        {
            "next": "call",
            "tool": "youtube_search",
            "args": {"query": "hindi songs"},
            "say": "Searching YouTube.",
        },
        {"next": "done", "say": "I opened the YouTube search results."},
    ])

    result = planner.run(Task(), "play hindi songs on youtube")

    assert result["ok"] is True
    assert calls == [("youtube_search", {"query": "hindi songs"})]
    assert spoken[-1] == "I opened the YouTube search results."


def test_unknown_action_gets_one_retry_then_refuses():
    planner, calls, spoken = make_planner([
        {"next": "call", "tool": "delete", "args": {}},
        {"next": "call", "tool": "delete", "args": {}},
    ])

    result = planner.run(Task(), "delete everything")

    assert result["ok"] is False
    assert calls == []
    assert spoken[-1] == "I didn't understand that. Please rephrase."


def test_step_limit_stops():
    planner, calls, _spoken = make_planner([
        {"next": "call", "tool": "wait", "args": {"seconds": 1}},
        {"next": "call", "tool": "wait", "args": {"seconds": 1}},
        {"next": "call", "tool": "wait", "args": {"seconds": 1}},
        {"next": "call", "tool": "wait", "args": {"seconds": 1}},
    ])

    result = planner.run(Task(), "wait forever")

    assert result["ok"] is False
    assert len(calls) == 4
    assert "4 steps" in result["say"]


def test_same_failing_call_stops():
    planner, calls, _spoken = make_planner(
        [
            {"next": "call", "tool": "open_app", "args": {"name": "brave"}},
            {"next": "call", "tool": "open_app", "args": {"name": "brave"}},
        ],
        outcomes=[
            {"ok": False, "error": "no"},
            {"ok": False, "error": "no"},
        ],
    )

    result = planner.run(Task(), "open brave")

    assert result["ok"] is False
    assert len(calls) == 2
    assert "same call failed twice" in result["say"]


def test_model_url_is_rejected_and_retried_once():
    planner, calls, spoken = make_planner([
        {
            "next": "call",
            "tool": "youtube_search",
            "args": {"url": "https://www.youtube.com/results?search_query=x"},
        },
        {
            "next": "call",
            "tool": "youtube_search",
            "args": {"url": "https://www.youtube.com/results?search_query=x"},
        },
    ])

    result = planner.run(Task(), "search youtube")

    assert result["ok"] is False
    assert calls == []
    assert "didn't understand" in spoken[-1]


def test_ollama_down_keeps_running():
    planner, calls, spoken = make_planner([
        PlannerUnavailable("connection refused")
    ])

    result = planner.run(Task(), "open brave")

    assert result["ok"] is False
    assert calls == []
    assert spoken[-1] == "The planner is unavailable."


def test_no_evidence_for_tool_task_is_refused():
    planner, calls, spoken = make_planner(
        [
            {"next": "call", "tool": "open_app", "args": {"name": "brave"}},
            {"next": "done", "say": "Opened it."},
            {"next": "done", "say": "Opened it."},
        ],
        outcomes=[{"ok": False, "error": "failed"}],
    )

    result = planner.run(Task(), "open brave")

    assert result["ok"] is False
    assert calls
    assert spoken[-1] == "I didn't understand that. Please rephrase."
