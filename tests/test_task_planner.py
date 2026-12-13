"""Plan-first tasks: one checked plan, run step by step."""

import json
import unittest

from tasks.planner import (
    TaskPlanner,
    looks_like_plan_request,
)
from tools.executor import ToolResult
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter


def _registry(calls=None):
    calls = calls if calls is not None else []

    def open_app(name):
        calls.append(("open_app", name))
        return f"{name} is open."

    def set_volume(percent):
        calls.append(("set_volume", percent))
        return f"Volume is {percent} percent."

    registry = ToolRegistry()
    registry.register(Tool(
        "open_app",
        "Open an installed application.",
        open_app,
        parameters=(Parameter("name", max_length=60),),
    ))
    registry.register(Tool(
        "set_volume",
        "Set the volume to a percentage.",
        set_volume,
        parameters=(
            Parameter("percent", kind="integer", minimum=0, maximum=100),
        ),
    ))
    return registry


class FakeLLM:
    def __init__(self, reply=""):
        self.reply = reply
        self.calls = []

    def generate(self, messages, temperature=None):
        self.calls.append(messages)
        return self.reply


class FakeExecutor:
    """Real ToolResults, scripted in call order."""

    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = []

    def execute(self, name, arguments=None, confirmed=False):
        self.calls.append((name, dict(arguments or {}), confirmed))

        if not self.script:
            return ToolResult(
                tool=name, status="ok", message=f"{name} done."
            )

        item = self.script.pop(0)

        if item == "confirm":
            return ToolResult(
                tool=name,
                status="confirmation_required",
                message="This step changes something. Say confirm.",
            )

        if item == "error":
            return ToolResult(
                tool=name, status="error", message="The step failed."
            )

        return ToolResult(tool=name, status="ok", message=str(item))


def _reply(steps, goal="do two things"):
    return json.dumps({"goal": goal, "steps": steps})


TWO_STEPS = [
    {
        "tool": "open_app",
        "arguments": {"name": "Notepad"},
        "reason": "open the editor",
    },
    {
        "tool": "set_volume",
        "arguments": {"percent": 20},
        "reason": "lower the sound",
    },
]


class PlanGateTests(unittest.TestCase):

    def test_sequence_with_two_actions_is_a_plan_request(self):
        self.assertTrue(looks_like_plan_request(
            "open Notepad then set the volume to 20"
        ))
        self.assertTrue(looks_like_plan_request(
            "1. open Notepad\n2. set the volume to 20"
        ))

    def test_one_action_is_not_a_plan_request(self):
        self.assertFalse(looks_like_plan_request("open Notepad"))
        self.assertFalse(looks_like_plan_request("set the volume to 20"))

    def test_question_is_not_a_plan_request(self):
        self.assertFalse(looks_like_plan_request(
            "can you open Notepad and then set the volume?"
        ))

    def test_explaining_is_not_an_action(self):
        self.assertFalse(looks_like_plan_request(
            "open the file then explain it"
        ))


class PlanRunTests(unittest.TestCase):

    def test_steps_run_in_order(self):
        llm = FakeLLM(_reply(TWO_STEPS))
        executor = FakeExecutor()
        updates = []
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor,
            on_update=updates.append,
        )

        reply = planner.handle("open Notepad then set the volume to 20")

        self.assertIn("2-step plan", reply)
        self.assertIn("All 2 steps finished.", reply)
        self.assertEqual(
            [call[0] for call in executor.calls],
            ["open_app", "set_volume"],
        )
        self.assertEqual(executor.calls[1][1], {"percent": 20})
        self.assertFalse(any(call[2] for call in executor.calls))
        self.assertEqual(updates[-1]["status"], "done")
        self.assertEqual(
            [step["status"] for step in updates[-1]["steps"]],
            ["done", "done"],
        )

    def test_unknown_tool_rejects_the_whole_plan(self):
        llm = FakeLLM(_reply([
            TWO_STEPS[0],
            {"tool": "run_shell", "arguments": {"command": "dir"}},
        ]))
        executor = FakeExecutor()
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor
        )

        self.assertIsNone(planner.handle(
            "open Notepad then run a shell command"
        ))
        self.assertEqual(executor.calls, [])

    def test_bad_arguments_reject_the_whole_plan(self):
        llm = FakeLLM(_reply([
            TWO_STEPS[0],
            {"tool": "set_volume", "arguments": {"percent": "loud"}},
        ]))
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=FakeExecutor()
        )

        self.assertIsNone(planner.handle(
            "open Notepad then set the volume loudly"
        ))

    def test_one_step_is_not_run_as_a_plan(self):
        llm = FakeLLM(_reply([TWO_STEPS[0]]))
        executor = FakeExecutor()
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor
        )

        self.assertIsNone(planner.handle(
            "open Notepad then wait for me"
        ))
        self.assertEqual(executor.calls, [])

    def test_failed_step_stops_the_plan(self):
        steps = TWO_STEPS + [{
            "tool": "open_app",
            "arguments": {"name": "Calculator"},
            "reason": "open the calculator",
        }]
        llm = FakeLLM(_reply(steps))
        executor = FakeExecutor(script=["Notepad is open.", "error"])
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor
        )

        reply = planner.handle(
            "open Notepad then set the volume to 20 then open Calculator"
        )

        self.assertIn("stopped at step 2", reply)
        self.assertIn("✕ 2.", reply)
        self.assertIn("– 3.", reply)
        self.assertEqual(len(executor.calls), 2)

    def test_confirmation_waits_for_a_real_yes(self):
        llm = FakeLLM(_reply(TWO_STEPS))
        executor = FakeExecutor(script=["confirm", "Notepad is open."])
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor
        )

        first = planner.handle("open Notepad then set the volume to 20")

        self.assertIn("needs your confirmation", first)
        self.assertTrue(planner.has_pending())
        self.assertEqual(len(executor.calls), 1)

        second = planner.handle("yes")

        self.assertIn("All 2 steps finished.", second)
        self.assertFalse(planner.has_pending())
        self.assertEqual(executor.calls[1][2], True)
        self.assertEqual(executor.calls[1][0], "open_app")

    def test_no_cancels_the_plan(self):
        llm = FakeLLM(_reply(TWO_STEPS))
        executor = FakeExecutor(script=["confirm"])
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor
        )

        planner.handle("open Notepad then set the volume to 20")
        reply = planner.handle("no")

        self.assertIn("plan stopped", reply.lower())
        self.assertEqual(len(executor.calls), 1)
        self.assertFalse(planner.has_pending())

    def test_unrelated_reply_cancels_and_passes_through(self):
        llm = FakeLLM(_reply(TWO_STEPS))
        executor = FakeExecutor(script=["confirm"])
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor
        )

        planner.handle("open Notepad then set the volume to 20")
        self.assertIsNone(planner.handle("what is the weather?"))
        self.assertFalse(planner.has_pending())
        self.assertEqual(len(executor.calls), 1)

    def test_stop_before_the_next_step(self):
        llm = FakeLLM(_reply(TWO_STEPS))
        executor = FakeExecutor()
        stopped = [False]

        def should_stop():
            return stopped[0]

        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=executor
        )

        # The first check happens before step 1. Let step 1 run, then
        # ask to stop before step 2.
        original = executor.execute

        def execute(name, arguments=None, confirmed=False):
            result = original(name, arguments, confirmed)
            stopped[0] = True
            return result

        executor.execute = execute

        reply = planner.handle(
            "open Notepad then set the volume to 20",
            should_stop=should_stop,
        )

        self.assertIn("plan stopped", reply.lower())
        self.assertEqual(len(executor.calls), 1)

    def test_a_plain_question_never_calls_the_model(self):
        llm = FakeLLM(_reply(TWO_STEPS))
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=FakeExecutor()
        )

        self.assertIsNone(planner.handle("what is the weather today?"))
        self.assertEqual(llm.calls, [])

    def test_assistant_builds_a_planner_from_its_tool_system(self):
        from app.assistant import JARVIS
        from tools.pipeline import ToolPipeline

        pipeline = ToolPipeline(llm=FakeLLM(), registry=_registry())
        jarvis = JARVIS(tools=pipeline)

        self.assertIsNotNone(jarvis.planner)
        self.assertIs(jarvis.planner.registry, pipeline.registry)
        self.assertIs(jarvis.planner.executor, pipeline.executor)

    def test_snapshot_keeps_the_last_plan(self):
        llm = FakeLLM(_reply(TWO_STEPS))
        planner = TaskPlanner(
            llm=llm, registry=_registry(), executor=FakeExecutor()
        )

        planner.handle("open Notepad then set the volume to 20")
        snapshot = planner.snapshot()

        self.assertEqual(snapshot["status"], "done")
        self.assertEqual(len(snapshot["steps"]), 2)


if __name__ == "__main__":
    unittest.main()
