"""
Natural-language workflow commands.

"start a development workflow to ..." plans and runs the stages. The other
commands show the state, approve, reject, cancel or resume a workflow.
"""

import re

from development.errors import ProjectError
from development.workflow_engine import WorkflowEngine

PROJECT_SUFFIX = re.compile(
    r"\s+(?:in|for|inside)\s+(?:the\s+)?(?:project|codebase|repo|repository)"
    r"\s+(?:at|in)\s+(?P<path>.+)$",
    re.IGNORECASE,
)

START = re.compile(
    r"^(?:please\s+)?(?:start|begin|run|launch|create)\s+"
    r"(?:a\s+|an\s+)?(?:new\s+)?(?:development\s+|dev\s+|coding\s+)?"
    r"(?:workflow|task|job)\b\s*(?:to\s+|for\s+|that\s+|:?\s*)"
    r"(?P<goal>.+)$",
    re.IGNORECASE,
)

STATUS = re.compile(
    r"^(?:show\s+(?:me\s+)?)?(?:the\s+)?workflow\s+status"
    r"(?:\s+(?:of|for)\s+(?P<id>[0-9a-f]{6}))?$",
    re.IGNORECASE,
)

APPROVE = re.compile(
    r"^(?:yes[,\s]+|please\s+)?(?P<confirm>confirm\s+)?"
    r"(?:approve|apply|accept)\s+(?:the\s+)?workflow"
    r"(?:\s+(?P<id>[0-9a-f]{6}))?"
    r"(?:\s*,?\s*confirm)?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

REJECT = re.compile(
    r"^(?:no[,\s]+|please\s+)?(?:reject|discard|deny)\s+(?:the\s+)?"
    r"workflow(?:\s+(?P<id>[0-9a-f]{6}))?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

CANCEL = re.compile(
    r"^(?:please\s+)?(?:cancel|stop|abort)\s+(?:the\s+)?"
    r"workflow(?:\s+(?P<id>[0-9a-f]{6}))?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

RESUME = re.compile(
    r"^(?:please\s+)?(?:resume|continue|recover)\s+(?:the\s+)?"
    r"workflow(?:\s+(?P<id>[0-9a-f]{6}))?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

REVISE = re.compile(
    r"^(?:please\s+)?revise\s+(?:the\s+)?workflow\s*[:\-]\s*"
    r"(?P<goal>.+)$",
    re.IGNORECASE,
)

RUN_TESTS = re.compile(
    r"^(?:please\s+)?(?:run|start|approve|execute|do)\s+(?:the\s+)?tests?"
    r"(?:\s+(?P<id>[0-9a-f]{6}))?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

SKIP_TESTS = re.compile(
    r"^(?:please\s+)?(?:skip|do\s+not\s+run|don't\s+run|no\s+tests)"
    r"\s*(?:the\s+)?tests?"
    r"(?:\s+(?P<id>[0-9a-f]{6}))?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)


def _clean(value):
    return str(value or "").strip().strip("\"'").rstrip(" .!?").strip()


def _split_path(text):
    found = PROJECT_SUFFIX.search(text)

    if found is None:
        return text, None

    return text[: found.start()].strip(), _clean(found.group("path"))


def parse_workflow_command(text):
    """A workflow command, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    found = START.match(message)

    if found is not None:
        goal, path = _split_path(_clean(found.group("goal")))

        return {"action": "start", "goal": goal, "path": path}

    found = REVISE.match(message)

    if found is not None:
        goal, path = _split_path(_clean(found.group("goal")))

        return {"action": "revise", "goal": goal, "path": path}

    for pattern, action in (
        (RUN_TESTS, "run_tests"),
        (SKIP_TESTS, "skip_tests"),
        (STATUS, "status"),
        (APPROVE, "approve"),
        (REJECT, "reject"),
        (CANCEL, "cancel"),
        (RESUME, "resume"),
    ):
        found = pattern.match(message)

        if found is not None:
            command = {"action": action}
            groups = found.groupdict()

            if groups.get("id"):
                command["id"] = groups["id"].lower()

            if groups.get("confirm"):
                command["confirm"] = True

            return command

    return None


class WorkflowController:
    """Answers workflow commands with the engine's state."""

    def __init__(self, llm=None, engine=None):
        self.engine = engine if engine is not None else WorkflowEngine(llm=llm)

    def handle(self, text):
        command = parse_workflow_command(text)

        if command is None:
            return None

        try:
            return self._dispatch(command)
        except ProjectError as error:
            return str(error)
        except OSError:
            return "I could not read or write that project: permission denied."

    # ------------------------------------------------------------------

    def _dispatch(self, command):
        action = command["action"]

        if action == "start":
            workflow = self.engine.start(command["goal"], command.get("path"))

            return workflow.to_text()

        if action == "revise":
            self._cancel_if_open(command.get("id"))
            workflow = self.engine.start(command["goal"], command.get("path"))

            return workflow.to_text()

        if action == "status":
            return self.engine.status(command.get("id")).to_text()

        if action == "run_tests":
            workflow = self.engine.approve_tests(command.get("id"))

            return workflow.to_text()

        if action == "skip_tests":
            return self.engine.skip_tests(command.get("id")).to_text()

        if action == "approve":
            workflow = self.engine.approve(
                command.get("id"), confirm=bool(command.get("confirm"))
            )

            return workflow.to_text()

        if action == "reject":
            return self.engine.reject(command.get("id")).to_text()

        if action == "cancel":
            return self.engine.cancel(command.get("id")).to_text()

        if action == "resume":
            workflow = self.engine.resume(command.get("id"))

            return workflow.to_text()

        return None

    def _cancel_if_open(self, workflow_id):
        try:
            workflow = self.engine.status(workflow_id)
        except ProjectError:
            return

        if workflow.needs_approval():
            self.engine.cancel(workflow.id)


__all__ = ["WorkflowController", "parse_workflow_command"]
