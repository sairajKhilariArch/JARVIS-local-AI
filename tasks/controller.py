"""
Natural-language task entry point for JARVIS.

The controller only starts when the sentence looks like a command, so normal
questions still go to the assistant.  Intent detection is in
tasks.understand, execution is in tasks.executor, and this file connects them
and keeps a confirmation that belongs to an existing controller.
"""

from tasks.executor import TaskExecutor
from tasks.schema import NeedsClarification, TaskError, action_spec
from tasks.understand import TaskUnderstander


COMMAND_VERBS = frozenset((
    "open", "launch", "start", "run", "close", "quit", "list", "show",
    "display", "switch", "focus", "activate", "minimize", "minimise",
    "minimize", "maximize", "maximise", "restore", "copy", "put", "read",
    "save", "create", "make", "new", "find", "search", "locate", "move",
    "rename", "set", "change", "turn", "increase", "raise", "decrease",
    "lower", "mute", "unmute", "check", "give", "tell", "visit", "go",
    "delete", "remove", "erase", "wipe", "kill", "shutdown", "restart",
    "install", "download", "send", "upload", "screenshot",
))

REQUEST_STARTS = (
    "please", "can you", "could you", "would you", "will you",
    "i want you to", "i need you to", "i would like you to",
)

UNSUPPORTED = (
    "I could not understand that as an action I can run. Please say the "
    "action and the target, for example: open Downloads, or move the mouse "
    "to 500, 300."
)


def looks_like_command(text):
    """True when the sentence starts like an instruction."""

    words = str(text or "").strip().lower().split()

    if not words:
        return False

    cleaned = [word.strip(",.!?\"'") for word in words]

    if cleaned[0] in COMMAND_VERBS:
        return True

    joined = " ".join(cleaned)

    for start in REQUEST_STARTS:
        if joined.startswith(start):
            rest = cleaned[len(start.split()):]

            return any(word in COMMAND_VERBS for word in rest[:4])

    return False


UNSUPPORTED_VERBS = frozenset((
    "delete", "remove", "erase", "wipe", "kill", "shutdown", "restart",
    "install", "download", "send", "upload",
))


def _looks_like_unsupported_action(text):
    """True for an action request that no existing task can do."""

    words = [
        word.strip(",.!?\"'")
        for word in str(text or "").lower().split()
    ]

    return any(word in UNSUPPORTED_VERBS for word in words[:4])


class TaskController:
    """Understands and runs one natural-language task at a time."""

    def __init__(
        self,
        llm,
        files=None,
        clipboard=None,
        windows=None,
        system=None,
        monitoring=None,
        executor=None,
        understander=None,
    ):
        self.executor = (
            executor
            if executor is not None
            else TaskExecutor(
                files=files,
                clipboard=clipboard,
                windows=windows,
                system=system,
                monitoring=monitoring,
            )
        )
        self.understander = (
            understander
            if understander is not None
            else TaskUnderstander(llm)
        )

        # A controller that is waiting for "yes" to a question it asked.
        self.pending = None

    # ------------------------------------------------------------------

    def handle(self, text):
        """A reply to a task request, or None for a normal sentence."""

        message = str(text or "").strip()

        if not message:
            return None

        if self.pending is not None:
            return self._continue_pending(message)

        # "make a game and put it in Documents" is a file-writing request.
        # The file tools and the model own that; the fixed task list should
        # not try to run it (and must not call the model here).
        from computer_control.control_commands import _looks_like_file_write

        if _looks_like_file_write(message):
            return None

        if not looks_like_command(message):
            return None

        try:
            command = self.understander.understand(message)
        except NeedsClarification as question:
            return str(question)
        except TaskError as error:
            return str(error)

        if command is None:
            # A normal question must fall through to the language model.
            # Only an action that this assistant cannot do is refused here.
            if _looks_like_unsupported_action(message):
                return UNSUPPORTED

            return None

        action = command["action"]
        parameters = command["parameters"]

        try:
            reply = self.executor.execute(action, parameters)
        except NeedsClarification as question:
            return str(question)
        except TaskError as error:
            return str(error)

        spec = action_spec(action)

        if spec.confirm:
            self.pending = self.executor.controller_for(action)

        return reply

    # ------------------------------------------------------------------

    def _continue_pending(self, message):

        controller = self.pending
        reply = controller.handle(message)

        if reply is None:
            # Not a yes or no; let the rest of JARVIS see the sentence.
            return None

        self.pending = None

        return reply
