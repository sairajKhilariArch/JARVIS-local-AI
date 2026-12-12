"""
Text-mode tests.

The model is faked, so no LM Studio request is made. The window is not
opened: the conversation logic lives in app.text_chat, which has no screen
code.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.voice_assistant as voice_assistant
from app.assistant import JARVIS
from app.text_chat import (
    ASSISTANT,
    ERROR,
    USER,
    TextChat,
    friendly_error,
)
from config.settings import Settings


class FakeLLM:
    """Returns a fixed answer, or raises a fixed error."""

    def __init__(self, answer="The answer.", error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        if self.error is not None:
            raise self.error

        return self.answer


def make_assistant(llm=None):
    """JARVIS with no Windows stages, so a test never touches the desktop."""

    jarvis = JARVIS(
        files=None,
        clipboard=None,
        windows=None,
        system=None,
        web=None,
        weather=None,
        news=None,
        monitoring=None,
        tasks=None,
        launch=None,
        projects=None,
        code=None,
        modifications=None,
        workflows=None,
        history=None,
        control=None,
    )
    jarvis.llm = llm if llm is not None else FakeLLM()

    return jarvis


def make_chat(llm=None):
    assistant = make_assistant(llm)
    return TextChat(assistant=assistant), assistant


class SendTests(unittest.TestCase):

    def test_one_message(self):
        chat, assistant = make_chat(FakeLLM("Hello. How can I help?"))

        reply = chat.send("Hello JARVIS")

        self.assertEqual(reply, "Hello. How can I help?")
        self.assertEqual(len(chat.messages), 2)
        self.assertEqual(chat.messages[0].role, USER)
        self.assertEqual(chat.messages[0].text, "Hello JARVIS")
        self.assertEqual(chat.messages[1].role, ASSISTANT)
        self.assertEqual(chat.messages[1].text, "Hello. How can I help?")

    def test_message_reaches_the_model(self):
        chat, assistant = make_chat(FakeLLM("Sure."))

        chat.send("Name three colours")

        self.assertEqual(len(assistant.llm.calls), 1)
        self.assertEqual(
            assistant.llm.calls[0][-1]["content"], "Name three colours"
        )

    def test_extra_spaces_are_cleaned(self):
        chat, assistant = make_chat()

        chat.send("   hello    there  ")

        self.assertEqual(chat.messages[0].text, "hello there")

    def test_empty_message_is_ignored(self):
        chat, assistant = make_chat()

        for value in ("", "   ", None):
            self.assertIsNone(chat.send(value))

        self.assertEqual(chat.messages, [])
        self.assertEqual(assistant.llm.calls, [])

    def test_send_uses_the_jarvis_class(self):
        chat, assistant = make_chat()

        self.assertIsInstance(assistant, JARVIS)
        self.assertIs(type(chat.assistant), JARVIS)

    def test_send_uses_the_existing_llm_client(self):
        chat, assistant = make_chat()

        self.assertEqual(type(assistant.llm).__name__, "FakeLLM")
        self.assertEqual(type(JARVIS().llm).__name__, "LLMClient")


class ConversationTests(unittest.TestCase):

    def test_many_messages_in_one_conversation(self):
        chat, assistant = make_chat(FakeLLM("Answer."))

        chat.send("first")
        chat.send("second")
        chat.send("third")

        roles = [message.role for message in chat.messages]
        self.assertEqual(roles, [USER, ASSISTANT] * 3)

        # The system message stays, and every turn is kept for context.
        self.assertEqual(len(assistant.conversation), 7)
        self.assertEqual(assistant.conversation[1]["content"], "first")
        self.assertEqual(assistant.conversation[3]["content"], "second")
        self.assertEqual(assistant.conversation[5]["content"], "third")

    def test_last_reply(self):
        chat, assistant = make_chat(FakeLLM("one"))

        self.assertIsNone(chat.last_reply())
        chat.send("hello")
        self.assertEqual(chat.last_reply(), "one")

    def test_reset_clears_messages_and_context(self):
        chat, assistant = make_chat(FakeLLM("Hello."))

        chat.send("hello")
        chat.reset()

        self.assertEqual(chat.messages, [])
        self.assertEqual(len(assistant.conversation), 1)
        self.assertEqual(assistant.language, "en")

    def test_reset_keeps_the_same_assistant(self):
        chat, assistant = make_chat()

        chat.reset()

        self.assertIs(chat.assistant, assistant)

    def test_talk_after_reset(self):
        chat, assistant = make_chat(FakeLLM("A new answer."))

        chat.send("before")
        chat.reset()
        reply = chat.send("after")

        self.assertEqual(reply, "A new answer.")
        self.assertEqual(len(chat.messages), 2)
        self.assertEqual(assistant.conversation[1]["content"], "after")


class ErrorTests(unittest.TestCase):

    def test_lm_studio_unavailable(self):
        error = RuntimeError(
            "Cannot connect to LM Studio: [WinError 10061] connection refused"
        )
        chat, assistant = make_chat(FakeLLM(error=error))

        reply = chat.send("hello")

        self.assertIn("cannot reach LM Studio", reply)
        self.assertIn(Settings.LM_STUDIO_BASE_URL, reply)
        self.assertEqual(chat.messages[-1].role, ERROR)
        self.assertIn("cannot reach LM Studio", chat.messages[-1].text)

    def test_failed_message_does_not_stay_in_context(self):
        chat, assistant = make_chat(FakeLLM(error=RuntimeError("Timeout")))

        chat.send("hello")

        self.assertEqual(len(assistant.conversation), 1)
        self.assertEqual(len(chat.messages), 2)
        self.assertEqual(chat.messages[-1].role, ERROR)

    def test_other_error_shows_details(self):
        chat, assistant = make_chat(
            FakeLLM(error=RuntimeError("Invalid response received"))
        )

        reply = chat.send("hello")

        self.assertIn("I could not answer that.", reply)
        self.assertIn("Invalid response received", reply)

    def test_long_error_is_cut(self):
        chat, assistant = make_chat(FakeLLM(error=RuntimeError("x" * 900)))

        reply = chat.send("hello")

        self.assertLess(len(reply), 400)
        self.assertTrue(reply.endswith("..."))

    def test_error_without_text(self):
        self.assertIn("try again", friendly_error(RuntimeError("")))

    def test_missing_model_has_a_clear_message(self):
        reply = friendly_error(
            RuntimeError("LM Studio HTTP Error 404: model not found")
        )

        self.assertIn("not loaded", reply)
        self.assertIn("Settings > AI", reply)

    def test_connection_words(self):
        for text in (
            "Cannot connect to LM Studio: refused",
            "timed out",
            "urlopen error",
            "connection refused",
        ):
            self.assertIn("cannot reach LM Studio", friendly_error(RuntimeError(text)))


class MultilingualTests(unittest.TestCase):

    def test_hindi(self):
        chat, assistant = make_chat(FakeLLM("नमस्ते"))

        reply = chat.send("नमस्ते, आप कैसे हैं?")

        self.assertEqual(reply, "नमस्ते")
        self.assertEqual(chat.language, "hi")

    def test_marathi(self):
        chat, assistant = make_chat(FakeLLM("नमस्कार"))

        chat.send("नमस्कार, तुम्ही कसे आहात?")

        self.assertEqual(chat.language, "mr")

    def test_language_switch_keeps_the_conversation(self):
        chat, assistant = make_chat(FakeLLM("reply"))

        chat.send("Hello, how are you?")
        chat.send("नमस्ते, आप कैसे हैं?")
        chat.send("नमस्कार, तुम्ही कसे आहात?")

        self.assertEqual(len(assistant.conversation), 7)
        self.assertEqual(chat.language, "mr")


class SharedBrainTests(unittest.TestCase):

    def test_voice_pipeline_still_imports(self):
        self.assertTrue(hasattr(voice_assistant, "VoiceAssistant"))

    def test_voice_uses_the_same_assistant_class(self):
        self.assertIs(voice_assistant.JARVIS, JARVIS)

    def test_voice_pipeline_still_calls_ask(self):
        source = Path(voice_assistant.__file__).read_text(encoding="utf-8")

        self.assertIn("self.brain = JARVIS(", source)
        self.assertIn("FolderAccessStore", source)
        self.assertIn("self.brain.ask(user_text)", source)
        self.assertIn("VoiceRecorder", source)
        self.assertIn("SpeechRecognizer", source)
        self.assertIn("openwakeword", source.replace("from openwakeword", "openwakeword"))

    def test_text_mode_does_not_define_another_model_client(self):
        source = (ROOT / "app" / "text_chat.py").read_text(encoding="utf-8")
        source += (ROOT / "app" / "text_ui.py").read_text(encoding="utf-8")

        self.assertNotIn("class LLMClient", source)
        self.assertNotIn("urllib.request", source)
        self.assertNotIn("chat/completions", source)

    def test_text_ui_module_has_a_window_class(self):
        import app.text_ui as text_ui

        self.assertTrue(hasattr(text_ui, "TextUI"))
        self.assertTrue(callable(text_ui.main))


if __name__ == "__main__":
    unittest.main()
