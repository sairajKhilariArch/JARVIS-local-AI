"""
Desktop application tests.

No test opens the microphone, plays audio, calls LM Studio or touches the
Windows desktop. A Tk window is created in the smoke tests only, and skipped
when Tk cannot start.
"""

import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.main as main_module
from app.ui.prefs import DEFAULTS, Preferences, VOICE_MODES
from app.ui.services import (
    DesktopService,
    VoiceService,
    WakeWordListener,
    tool_label,
)
from app.ui.store import ConversationStore, title_from_text
from config.settings import Settings as _Settings


class FakeLLM:
    def __init__(self, answer="Answer.", error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def generate(self, messages, temperature=None):
        self.calls.append(messages)

        if self.error is not None:
            raise self.error

        return self.answer


class FakeAudit:
    def __init__(self):
        self.records = []

    def add(self, tool="move_mouse", status="ok", message="Moved."):
        record = type("Record", (), {
            "tool": tool,
            "status": status,
            "code": "",
            "message": message,
            "arguments": {},
            "duration": 0.1,
        })()
        self.records.append(record)


class FakeAssistant:
    def __init__(self, answer="The answer.", audit=None):
        self.answer = answer
        self.conversation = [{"role": "system", "content": "system"}]
        self.language = "en"
        self.tool_system = type("System", (), {"audit": audit})()
        self.reset_calls = 0

    def ask(self, message):
        self.conversation.append({"role": "user", "content": message})
        self.conversation.append({"role": "assistant", "content": self.answer})
        return self.answer

    def reset(self):
        self.reset_calls += 1
        self.conversation = [{"role": "system", "content": "system"}]


class StoreTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "conversations.json"
        self.store = ConversationStore(path=self.path)

    def test_new_and_append(self):
        row = self.store.new()

        self.store.append(row["id"], "user", "List my Downloads files")
        self.store.append(row["id"], "assistant", "You have three files.")

        saved = self.store.get(row["id"])

        self.assertEqual(len(saved["messages"]), 2)
        self.assertEqual(saved["messages"][0]["role"], "user")
        self.assertIn("List my Downloads", saved["title"])

    def test_voice_and_text_share_one_conversation(self):
        row = self.store.new()

        self.store.append(row["id"], "user", "typed", source="text")
        self.store.append(row["id"], "user", "spoken", source="voice")

        roles = [m["source"] for m in self.store.get(row["id"])["messages"]]

        self.assertEqual(roles, ["text", "voice"])

    def test_persistence(self):
        row = self.store.new("Saved chat")
        self.store.append(row["id"], "user", "hello")

        again = ConversationStore(path=self.path)
        saved = again.get(row["id"])

        self.assertIsNotNone(saved)
        self.assertEqual(saved["messages"][0]["text"], "hello")

    def test_search(self):
        first = self.store.new("Projects")
        second = self.store.new("Weather")
        self.store.append(first["id"], "user", "open the programming folder")
        self.store.append(second["id"], "user", "what is the weather")

        titles = [row["title"] for row in self.store.search("programming")]

        self.assertIn("Projects", titles)
        self.assertNotIn("Weather", titles)

    def test_pin_sorts_first_and_persists(self):
        first = self.store.new("First")
        second = self.store.new("Second")
        self.store.append(second["id"], "user", "newer")

        self.assertTrue(self.store.set_pinned(first["id"], True))
        self.assertEqual(self.store.all()[0]["id"], first["id"])

        again = ConversationStore(path=self.path)
        self.assertTrue(again.get(first["id"])["pinned"])

        self.assertTrue(again.set_pinned(first["id"], False))
        self.assertEqual(again.all()[0]["id"], second["id"])

    def test_rename_delete_and_clear(self):
        row = self.store.new()
        self.store.append(row["id"], "user", "hello")

        self.assertTrue(self.store.rename(row["id"], "Renamed"))
        self.assertEqual(self.store.get(row["id"])["title"], "Renamed")

        self.assertTrue(self.store.clear(row["id"]))
        self.assertEqual(self.store.get(row["id"])["messages"], [])

        self.assertTrue(self.store.delete(row["id"]))
        self.assertIsNone(self.store.get(row["id"]))

    def test_tool_messages_are_stored(self):
        row = self.store.new()
        self.store.append_tool(row["id"], "search_web", "ok", "Found 3", 0.2)

        message = self.store.get(row["id"])["messages"][0]

        self.assertEqual(message["role"], "tool")
        self.assertIn("search_web", message["text"])

    def test_title_is_short(self):
        self.assertLessEqual(len(title_from_text("x" * 200)), 46)


class ServiceTests(unittest.TestCase):

    def make_service(self, answer="The answer.", audit=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = ConversationStore(path=Path(folder.name) / "chats.json")
        assistant = FakeAssistant(answer=answer, audit=audit or FakeAudit())
        events = queue.Queue()
        service = DesktopService(
            assistant=assistant, store=store, events=events
        )
        return service, assistant, store, events

    def test_text_message_uses_the_one_assistant(self):
        service, assistant, store, events = self.make_service("Hello.")

        reply = service.send("Hi JARVIS", source="text")

        self.assertEqual(reply, "Hello.")
        self.assertEqual(assistant.conversation[1]["content"], "Hi JARVIS")
        self.assertEqual(assistant.conversation[2]["content"], "Hello.")

        messages = service.messages()
        self.assertEqual([m["role"] for m in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["source"], "text")

        event = events.get_nowait()
        self.assertEqual(event["type"], "reply")
        self.assertEqual(event["text"], "Hello.")

    def test_voice_message_uses_the_same_history(self):
        service, assistant, store, events = self.make_service()

        service.send("typed message", source="text")
        service.send("spoken message", source="voice")

        messages = service.messages()

        self.assertEqual(len(messages), 4)
        self.assertEqual(messages[2]["source"], "voice")
        self.assertEqual(len(assistant.conversation), 5)

    def test_clear_a_conversation_that_is_not_open(self):
        service, assistant, store, events = self.make_service()

        first = service.current_id
        service.send("first chat")

        second = service.new_conversation()
        service.send("second chat")

        self.assertTrue(service.clear(first))
        self.assertEqual(store.get(first)["messages"], [])
        self.assertEqual(len(store.get(second["id"])["messages"]), 2)
        self.assertEqual(service.current_id, second["id"])

    def test_conversation_switch_replays_history(self):
        service, assistant, store, events = self.make_service()

        first = service.current_id
        service.send("first chat")

        second = service.new_conversation()
        service.send("second chat")

        service.switch(first)

        self.assertEqual(service.current_id, first)
        self.assertEqual(assistant.conversation[1]["content"], "first chat")

        restored = service.store.get(second["id"])
        self.assertEqual(restored["messages"][0]["text"], "second chat")

    def test_new_conversation_resets_the_brain(self):
        service, assistant, store, events = self.make_service()

        service.new_conversation()

        self.assertGreaterEqual(assistant.reset_calls, 2)
        self.assertEqual(service.messages(), [])

    def test_tool_records_become_store_messages(self):
        audit = FakeAudit()
        service, assistant, store, events = self.make_service(audit=audit)

        original = assistant.ask

        def ask(message):
            audit.add("move_mouse", "ok", "Moved the mouse to 1919, 1079.")
            return original(message)

        assistant.ask = ask

        service.send("move mouse to the bottom right")

        roles = [m["role"] for m in service.messages()]

        self.assertEqual(roles, ["user", "tool", "assistant"])
        self.assertIn("move_mouse", service.messages()[1]["text"])

    def test_stop_discards_the_answer(self):
        service, assistant, store, events = self.make_service()
        service.cancel  # exists
        assistant.ask = lambda message: self._cancel_late(service, message)

        reply = service.send("long question")

        self.assertIsNone(reply)
        self.assertEqual(service.messages(), [])
        self.assertEqual(len(assistant.conversation), 1)

        event = events.get_nowait()
        self.assertEqual(event["type"], "stopped")

    @staticmethod
    def _cancel_late(service, message):
        service.cancel()
        return "too late"

    def test_second_send_is_refused_while_busy(self):
        service, assistant, store, events = self.make_service()

        with service._lock:
            service._busy = True

        self.assertIsNone(service.send("hello"))

    def test_delete_current_opens_another(self):
        service, assistant, store, events = self.make_service()
        old = service.current_id

        service.delete(old)

        self.assertNotEqual(service.current_id, old)
        self.assertIsNotNone(service.current())

    def test_tool_labels(self):
        self.assertEqual(tool_label("move_mouse"), "Moving mouse")
        self.assertEqual(tool_label("unknown_tool"), "Unknown tool")


class FakeRecorder:
    def __init__(self, block=None):
        self.calls = []
        self.block = block

    def record(self, path=None, stop_event=None, finish_event=None):
        self.calls.append(True)

        if self.block is not None:
            self.block.wait(2)

        cancelled = (
            stop_event is not None
            and stop_event.is_set()
            and not (finish_event is not None and finish_event.is_set())
        )

        return not cancelled


class FakeRecognizer:
    def __init__(self, text="hello jarvis"):
        self.text = text
        self.calls = 0

    def transcribe(self, path):
        self.calls += 1
        return {"text": self.text, "language": "en", "confidence": "high"}


class FakeSpeaker:
    def __init__(self):
        self.spoken = []
        self.stopped = 0

    def speak(self, text, language=None):
        self.spoken.append((text, language))
        time.sleep(0.01)
        return True

    def stop(self):
        self.stopped += 1


def wait_for(events, kind, timeout=2.0):
    end = time.monotonic() + timeout

    while time.monotonic() < end:
        try:
            event = events.get(timeout=0.05)
        except queue.Empty:
            continue

        if event.get("type") == kind:
            return event

    return None


class VoiceServiceTests(unittest.TestCase):

    def test_recording_then_speech(self):
        events = queue.Queue()
        voice = VoiceService(
            events=events,
            recorder=FakeRecorder(),
            recognizer=FakeRecognizer("open notepad"),
            speaker=FakeSpeaker(),
        )

        self.assertTrue(voice.start_recording())
        speech = wait_for(events, "speech")

        self.assertIsNotNone(speech)
        self.assertEqual(speech["text"], "open notepad")
        self.assertFalse(voice.recording)

    def test_duplicate_recording_is_refused(self):
        events = queue.Queue()
        block = threading.Event()
        voice = VoiceService(
            events=events,
            recorder=FakeRecorder(block=block),
            recognizer=FakeRecognizer(),
            speaker=FakeSpeaker(),
        )

        self.assertTrue(voice.start_recording())
        self.assertFalse(voice.start_recording())

        voice.stop_recording()
        block.set()

    def test_send_recording_transcribes_the_speech(self):
        events = queue.Queue()

        class FinishRecorder:
            def record(
                self, path=None, stop_event=None, finish_event=None
            ):
                finish_event.wait(2)
                return True

        voice = VoiceService(
            events=events,
            recorder=FinishRecorder(),
            recognizer=FakeRecognizer("send this now"),
            speaker=FakeSpeaker(),
        )

        self.assertTrue(voice.start_recording())
        self.assertTrue(voice.send_recording())

        speech = wait_for(events, "speech")

        self.assertIsNotNone(speech)
        self.assertEqual(speech["text"], "send this now")
        self.assertFalse(voice.recording)

    def test_cancel_recording(self):
        events = queue.Queue()
        block = threading.Event()
        voice = VoiceService(
            events=events,
            recorder=FakeRecorder(block=block),
            recognizer=FakeRecognizer(),
            speaker=FakeSpeaker(),
        )

        voice.start_recording()
        voice.stop_recording()
        block.set()

        canceled = wait_for(events, "recording_cancelled")

        self.assertIsNotNone(canceled)
        self.assertEqual(voice._recognizer.calls if voice._recognizer else 0, 0)

    def test_microphone_error_is_reported(self):
        events = queue.Queue()

        class BrokenRecorder:
            def record(
                self, path=None, stop_event=None, finish_event=None
            ):
                raise OSError("no microphone")

        voice = VoiceService(
            events=events,
            recorder=BrokenRecorder(),
            recognizer=FakeRecognizer(),
            speaker=FakeSpeaker(),
        )

        voice.start_recording()
        event = wait_for(events, "voice_error")

        self.assertIsNotNone(event)
        self.assertIn("microphone", event["message"].lower())
        self.assertFalse(voice.recording)

    def test_speech_transcription_error(self):
        events = queue.Queue()

        class BrokenRecognizer:
            def transcribe(self, path):
                raise RuntimeError("whisper failed")

        voice = VoiceService(
            events=events,
            recorder=FakeRecorder(),
            recognizer=BrokenRecognizer(),
            speaker=FakeSpeaker(),
        )

        voice.start_recording()
        event = wait_for(events, "voice_error")

        self.assertIn("understand", event["message"].lower())

    def test_speak_and_stop(self):
        events = queue.Queue()
        speaker = FakeSpeaker()
        voice = VoiceService(
            events=events,
            recorder=FakeRecorder(),
            recognizer=FakeRecognizer(),
            speaker=speaker,
        )

        self.assertTrue(voice.speak("Hello there", language="en"))
        wait_for(events, "speaking")

        self.assertTrue(voice.stop_speaking())
        self.assertEqual(speaker.stopped, 1)

    def test_no_microphone_status_is_cheap(self):
        voice = VoiceService(
            events=queue.Queue(),
            recorder=FakeRecorder(),
            recognizer=FakeRecognizer(),
            speaker=FakeSpeaker(),
        )

        status = voice.status()

        self.assertIn("whisper", status)
        self.assertIn("piper", status)
        self.assertFalse(status["recording"])


class WakeTests(unittest.TestCase):

    def test_start_and_stop(self):
        events = queue.Queue()
        listener = WakeWordListener(
            events=events,
            can_listen=lambda: True,
            model_factory=lambda: FakeWakeModel(),
        )

        self.assertTrue(listener.start())
        self.assertFalse(listener.start())

        listener.stop()

        self.assertTrue(listener._stop.is_set())

    def test_wake_does_not_listen_when_busy(self):
        events = queue.Queue()
        listener = WakeWordListener(
            events=events,
            can_listen=lambda: False,
            model_factory=lambda: FakeWakeModel(),
        )

        self.assertFalse(listener.can_listen())


class FakeWakeModel:
    def predict(self, audio):
        return {"hey_jarvis": 0.0}

    def reset(self):
        pass


class PreferenceTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "prefs.json"

    def test_defaults(self):
        prefs = Preferences(path=self.path)

        self.assertEqual(prefs.get("theme"), "studio")
        self.assertEqual(prefs.voice_mode, "text_voice")
        self.assertFalse(prefs.get("wake_word"))
        self.assertTrue(prefs.speaks("text"))
        self.assertTrue(prefs.speaks("voice"))

    def test_saved_preferences(self):
        prefs = Preferences(path=self.path)
        prefs.set("voice_mode", "text")
        prefs.set("wake_word", True)

        again = Preferences(path=self.path)

        self.assertEqual(again.voice_mode, "text")
        self.assertFalse(again.speaks("voice"))
        self.assertTrue(again.get("wake_word"))

    def test_model_settings_persist(self):
        prefs = Preferences(path=self.path)
        prefs.set("model", "saved-model")
        prefs.set("temperature", 0.4)
        prefs.set("max_tokens", 2048)

        again = Preferences(path=self.path)

        self.assertEqual(again.get("model"), "saved-model")
        self.assertEqual(again.get("temperature"), 0.4)
        self.assertEqual(again.get("max_tokens"), 2048)

    def test_voice_notes_live_in_ignored_folder(self):
        # New voice notes must go to voice_notes/, so git never commits them.
        self.assertEqual(_Settings.VOICE_NOTES_DIR.name, "voice_notes")
        self.assertEqual(
            _Settings.RECORDING_PATH.parent, _Settings.VOICE_NOTES_DIR
        )
        self.assertEqual(
            _Settings.TTS_OUTPUT_PATH.parent, _Settings.VOICE_NOTES_DIR
        )
        self.assertEqual(_Settings.RECORDING_PATH.name, "jarvis_command.wav")
        self.assertEqual(
            _Settings.TTS_OUTPUT_PATH.name, "jarvis_response.wav"
        )

    def test_voice_modes(self):
        self.assertEqual(set(VOICE_MODES), {"text", "text_voice", "voice"})

        prefs = Preferences(path=self.path)
        prefs.set("voice_mode", "voice")

        self.assertFalse(prefs.speaks("text"))
        self.assertTrue(prefs.speaks("voice"))


class WindowSmokeTests(unittest.TestCase):

    def test_window_builds_and_closes(self):
        try:
            import tkinter as tk
        except Exception:
            self.skipTest("Tkinter is not available")

        try:
            root = tk.Tk()
        except Exception:
            self.skipTest("No display for Tk")

        root.withdraw()

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = ConversationStore(path=Path(folder.name) / "chats.json")
        row = store.new("Test chat")
        store.append(row["id"], "user", "Hello")
        store.append(row["id"], "assistant", "Hi, I am **JARVIS**.\n\n```py\nprint(1)\n```")

        assistant = FakeAssistant()
        service = DesktopService(
            assistant=assistant, store=store, events=queue.Queue()
        )

        class FakeVoice:
            recording = False
            speaking = False

            def status(self):
                return {"whisper": True, "whisper_name": "whisper-model"}

            def speak(self, text, language=None):
                return True

            def stop_speaking(self):
                return False

            def stop_all(self):
                pass

            def start_recording(self):
                return True

            def stop_recording(self):
                pass

        class FakeWake:
            def start(self):
                return True

            def stop(self):
                return True

        from app.ui.window import JarvisWindow

        window = JarvisWindow(
            root,
            service=service,
            voice=FakeVoice(),
            wake=FakeWake(),
            prefs=Preferences(path=Path(folder.name) / "prefs.json"),
        )

        text = window.chat.get("1.0", "end-1c")
        self.assertIn("JARVIS", text)
        self.assertIn("Hi, I am JARVIS.", text)

        # Code blocks render in their own read-only Text widget, so check
        # every nested text widget, not only the chat widget itself.
        code_texts = []

        def collect(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Text):
                    code_texts.append(child.get("1.0", "end-1c"))
                collect(child)

        collect(window.chat)
        self.assertTrue(any("print(1)" in content for content in code_texts))

        self.assertIn("Test chat", window.title_var.get())

        window.close()
        self.assertTrue(window._closed)

    def test_main_entry_point_exists(self):
        self.assertTrue(callable(main_module.main))

    def test_old_launchers_still_exist(self):
        import app.text_ui as text_ui
        import app.voice_assistant as voice

        self.assertTrue(hasattr(text_ui, "TextUI"))
        self.assertTrue(hasattr(voice, "VoiceAssistant"))

    def test_no_second_llm_client(self):
        source = (
            ROOT / "app" / "ui" / "services.py"
        ).read_text(encoding="utf-8")

        self.assertNotIn("class LLMClient", source)
        self.assertNotIn("chat/completions", source)


if __name__ == "__main__":
    unittest.main()
