import io
import json
from pathlib import Path

from brain.jarvis.ipc import Protocol
from brain.main import Brain


class FakeOllama:
    def __init__(self, reply):
        self.reply = reply
        self.messages = []

    def ask(self, messages):
        self.messages.append(messages)
        return self.reply


def make_brain(tmp_path, reply):
    config = {
        "logging": {"directory": str(tmp_path), "brain_file": "brain.jsonl"},
        "aliases": {"barve": "brave"},
        "apps": {"allowed": ["brave", "notepad"]},
        "folders": {"documents": str(tmp_path)},
        "limits": {"max_steps": 8, "task_timeout_s": 10},
        "ipc": {"tool_timeout_s": 2},
        "stt": {"model_size": "base", "device": "cpu", "compute_type": "int8"},
        "ollama": {
            "base_url": "http://localhost:11434",
            "model": "qwen2.5:7b-instruct",
            "timeout_s": 10,
        },
    }
    output = io.StringIO()
    brain = Brain(config, Protocol(output))
    brain.ollama = FakeOllama(reply)
    return brain, output, tmp_path / "brain.jsonl"


def test_unknown_text_never_calls_a_search(tmp_path):
    brain, output, trace = make_brain(
        tmp_path, {"next": "done", "say": "Hello."}
    )

    brain.run_text_task("task-1", "hello there")

    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [item["type"] for item in messages] == ["speak", "turn_done"]
    assert messages[-1]["task_id"] == "task-1"
    assert trace.exists()
    rows = [json.loads(line) for line in trace.read_text().splitlines()]
    assert any(row["event"] == "task_start" for row in rows)
    assert any(row["event"] == "task_done" for row in rows)
    assert all(row["task_id"] == "task-1" for row in rows)


def test_unknown_fast_path_text_goes_to_planner_not_search(tmp_path):
    brain, output, _trace = make_brain(
        tmp_path, {"next": "done", "say": "I did not search."}
    )

    brain.run_text_task("task-2", "find file taxes")

    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert not [item for item in messages if item["type"] == "tool_call"]
    assert messages[-1]["type"] == "turn_done"
