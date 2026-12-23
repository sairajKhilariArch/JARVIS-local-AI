"""
Text conversation for JARVIS.

This module holds the conversation itself: the messages shown on screen and
the calls to the one assistant brain. It uses the same `JARVIS` class as the
voice assistant, so tools, permissions, language handling and memory are
shared. It has no window code, so the tests can use it without a screen.
"""

from dataclasses import dataclass

from app.assistant import JARVIS
from computer_control.folder_access import FolderAccessStore
from config.settings import Settings


USER = "user"
ASSISTANT = "assistant"
ERROR = "error"

MAX_ERROR_DETAILS = 300


@dataclass(frozen=True)
class Message:
    """One message shown in the text conversation."""

    role: str
    text: str


def connection_error(error):
    """True when the error means LM Studio did not answer."""

    details = str(error or "").lower()

    return (
        "cannot connect to lm studio" in details
        or "cannot connect to freellmapi" in details
        or "connection refused" in details
        or "timed out" in details
        or "timeout" in details
        or "urlopen error" in details
    )


def missing_model_error(error):
    """True when LM Studio says the selected model is not loaded."""

    details = str(error or "").lower()

    return "model" in details and any(
        phrase in details
        for phrase in (
            "not found",
            "not loaded",
            "does not exist",
            "unknown model",
            "model_not_found",
        )
    )


def friendly_error(error):
    """A short, useful message for a failed answer."""

    from app.llm_providers import active_connection, normalize_provider

    details = " ".join(str(error or "").split())
    provider = normalize_provider(getattr(Settings, "LLM_PROVIDER", "lmstudio"))

    if provider == "freellmapi":
        connection = active_connection()
        lowered = details.lower()
        if "authentication failed" in lowered or "http error 401" in lowered or "http error 403" in lowered:
            return (
                "FreeLLMAPI rejected the API key. Add or replace the "
                "unified API key in Settings > AI."
            )
        if missing_model_error(error):
            return (
                f"The selected model '{connection.model}' is not available from "
                "FreeLLMAPI. Refresh models and choose a listed model or "
                "'auto' in Settings > AI."
            )
        if connection_error(error):
            return (
                f"I cannot reach FreeLLMAPI at {connection.base_url}. "
                "Start the FreeLLMAPI desktop app or check the base URL in "
                "Settings > AI, then send the message again."
            )
        if len(details) > MAX_ERROR_DETAILS:
            details = details[:MAX_ERROR_DETAILS].rstrip() + "..."
        if details:
            return f"I could not answer that. {details}"
        return "I could not answer that. Please try again."

    if missing_model_error(error):
        return (
            f"The selected model '{Settings.LLM_MODEL}' is not loaded in "
            "LM Studio. Load it, or choose a loaded model in Settings > AI."
        )

    if connection_error(error):
        return (
            f"I cannot reach LM Studio at {Settings.LM_STUDIO_BASE_URL}. "
            "Start the local model server and the loaded model, then send "
            "the message again."
        )

    if len(details) > MAX_ERROR_DETAILS:
        details = details[:MAX_ERROR_DETAILS].rstrip() + "..."

    if details:
        return f"I could not answer that. {details}"

    return "I could not answer that. Please try again."


class TextChat:
    """A text conversation on top of the existing JARVIS assistant."""

    def __init__(self, assistant=None):

        self.assistant = (
            assistant
            if assistant is not None
            else JARVIS(folder_access=FolderAccessStore())
        )
        self.messages = []

    # ------------------------------------------------------------------

    def send(self, text):
        """Send one message. Returns the reply, or None for empty text."""

        message = " ".join(str(text if text is not None else "").split())

        if not message:
            return None

        self.messages.append(Message(USER, message))

        try:
            reply = self.assistant.ask(message)
        except Exception as error:
            reply = friendly_error(error)
            self.messages.append(Message(ERROR, reply))

            return reply

        reply = str(reply if reply is not None else "").strip()

        self.messages.append(Message(ASSISTANT, reply))

        return reply

    def reset(self):
        """Start a new conversation. Tools and settings stay the same."""

        self.assistant.reset()
        self.messages.clear()

    @property
    def language(self):
        return getattr(self.assistant, "language", "en")

    def last_reply(self):
        for message in reversed(self.messages):
            if message.role == ASSISTANT:
                return message.text

        return None
