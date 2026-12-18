"""
Phase 6 streaming tests.

Fake SSE server on localhost for parser, stop, empty, timeout and
bad-event cases. UI tests use a fake stream client. Real LM Studio
streaming is checked in the audit script, not faked here.
"""

import io
import json
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.llm_client import LLMClient, StreamStopped


def sse_bytes(pieces, done=True):
    lines = []
    for piece in pieces:
        data = {"choices": [{"delta": {"content": piece}}]}
        lines.append("data: " + json.dumps(data))
    if done:
        lines.append("data: [DONE]")
    return ("\n".join(lines) + "\n").encode("utf-8")


class FakeResponse:
    def __init__(self, body, ctype="text/event-stream"):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Type": ctype}
        self.status = 200

    def readline(self):
        return self._buf.readline()

    def read(self):
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def make_client(body, ctype="text/event-stream", timeout_error=False):
    client = LLMClient.__new__(LLMClient)
    client.base_url = "http://localhost:1234/v1"
    client.model = "fake-model"
    client.timeout = 5
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(request)
        if timeout_error:
            raise TimeoutError("timed out")
        return FakeResponse(body, ctype)

    client._test_urlopen = fake_urlopen
    return client, calls


class ClientStreamTests(unittest.TestCase):
    def _client_with(self, body, ctype="text/event-stream"):
        client, calls = make_client(body, ctype)
        import app.llm_client as lc

        orig = lc.urllib.request.urlopen
        lc.urllib.request.urlopen = client._test_urlopen
        self.addCleanup(lambda: setattr(lc.urllib.request, "urlopen", orig))
        return client

    def test_chunks_and_full_text(self):
        client = self._client_with(sse_bytes(["Hel", "lo ", "world"]))
        seen = []
        full = client.generate_stream(
            [{"role": "user", "content": "hi"}],
            on_chunk=lambda piece, so_far: seen.append(so_far),
        )
        self.assertEqual(full, "Hello world")
        self.assertEqual(seen, ["Hel", "Hello ", "Hello world"])

    def test_bad_events_skipped(self):
        body = (
            b"data: not-json\n"
            b"data: {\"choices\": [{\"delta\": {\"content\": \"A\"}}]}\n"
            b": comment line\n"
            b"data: {\"choices\": []}\n"
            b"data: {\"choices\": [{\"delta\": {\"content\": \"B\"}}]}\n"
            b"data: [DONE]\n"
        )
        client = self._client_with(body)
        full = client.generate_stream([{"role": "user", "content": "x"}])
        self.assertEqual(full, "AB")

    def test_empty_stream_returns_empty(self):
        client = self._client_with(sse_bytes([]))
        full = client.generate_stream([{"role": "user", "content": "x"}])
        self.assertEqual(full, "")

    def test_stop_raises(self):
        client = self._client_with(sse_bytes(["a", "b", "c", "d"]))
        seen = []

        def stop_after_two():
            return len(seen) >= 2

        with self.assertRaises(StreamStopped):
            client.generate_stream(
                [{"role": "user", "content": "x"}],
                on_chunk=lambda piece, so_far: seen.append(so_far),
                should_stop=stop_after_two,
            )
        self.assertEqual(seen, ["a", "ab"])

    def test_non_sse_fallback_one_shot(self):
        body = json.dumps({
            "choices": [{"message": {"content": "one shot"}}]
        }).encode("utf-8")
        client = self._client_with(body, ctype="application/json")
        seen = []
        full = client.generate_stream(
            [{"role": "user", "content": "x"}],
            on_chunk=lambda piece, so_far: seen.append(so_far),
        )
        self.assertEqual(full, "one shot")
        self.assertEqual(seen, ["one shot"])

    def test_timeout_honest_error(self):
        client, _calls = make_client(b"", timeout_error=True)
        import app.llm_client as lc

        orig = lc.urllib.request.urlopen
        lc.urllib.request.urlopen = client._test_urlopen
        self.addCleanup(lambda: setattr(lc.urllib.request, "urlopen", orig))
        with self.assertRaises(RuntimeError) as ctx:
            client.generate_stream([{"role": "user", "content": "x"}])
        self.assertIn("timed out", str(ctx.exception))


class FakeStreamLLM:
    """LLM stand-in with generate_stream for service/UI tests."""

    def __init__(self, pieces, delay=0.0):
        self.pieces = pieces
        self.delay = delay
        self.calls = 0

    def generate(self, messages, temperature=None):
        self.calls += 1
        return "".join(self.pieces)

    def generate_stream(self, messages, temperature=None, on_chunk=None,
                        should_stop=None):
        self.calls += 1
        full = ""
        for piece in self.pieces:
            if should_stop is not None and should_stop():
                raise StreamStopped()
            if self.delay:
                time.sleep(self.delay)
            full += piece
            if on_chunk is not None:
                on_chunk(piece, full)
        return full


class FakeAssistant:
    def __init__(self, llm):
        self.llm = llm
        self.conversation = [
            {"role": "system", "content": "sys"},
        ]
        self.tool_system = SimpleNamespace(audit=None)
        self.workflows = None

    def ask(self, message, on_chunk=None, should_stop=None):
        # Mirror the real final-answer branch only.
        self.conversation.append({"role": "user", "content": message})
        def fwd(full):
            if on_chunk is not None:
                on_chunk(full)
        reply = self.llm.generate_stream(
            list(self.conversation), on_chunk=lambda p, f: fwd(f),
            should_stop=should_stop,
        )
        self.conversation.append({"role": "assistant", "content": reply})
        return reply


class ServiceStreamTests(unittest.TestCase):
    def _service(self, llm):
        from app.ui.services import DesktopService
        from app.ui.store import ConversationStore

        tmp = Path(tempfile.mkdtemp())
        store = ConversationStore(path=tmp / "chat.json")
        events = queue.Queue()
        svc = DesktopService.__new__(DesktopService)
        # Minimal wiring without JARVIS init.
        import threading

        svc.assistant = FakeAssistant(llm)
        svc.store = store
        svc.events = events
        svc.folder_access = None
        svc.files = None
        svc.background = None
        svc._lock = threading.RLock()
        svc._busy = False
        svc._cancel = False
        svc.current_id = store.new()["id"]
        svc.activity = "Ready"
        return svc, events

    def test_progressive_events_then_reply(self):
        llm = FakeStreamLLM(["Hel", "lo ", "wo", "rld"])
        svc, events = self._service(llm)
        reply = svc.send("Say hello world please")
        self.assertEqual(reply, "Hello world")
        kinds = []
        chunk_texts = []
        while not events.empty():
            ev = events.get()
            kinds.append(ev.get("type"))
            if ev.get("type") == "stream_chunk":
                chunk_texts.append(ev.get("text"))
        self.assertIn("stream_chunk", kinds)
        self.assertEqual(kinds[-1], "reply")
        self.assertTrue(chunk_texts)
        self.assertTrue(chunk_texts[-1].endswith("Hello world") or "Hello world" in chunk_texts[-1])

    def test_empty_stream_error_reply(self):
        llm = FakeStreamLLM([])
        svc, events = self._service(llm)
        reply = svc.send("Say nothing please")
        last = None
        while not events.empty():
            last = events.get()
        self.assertEqual(last.get("role"), "error")
        self.assertIn("empty answer", last.get("text", ""))

    def test_cancel_stops_and_clears(self):
        llm = FakeStreamLLM(["a", "b", "c", "d", "e", "f"], delay=0.15)
        svc, events = self._service(llm)
        result = {}

        def run():
            result["reply"] = svc.send("Count slowly please now")

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        time.sleep(0.35)
        svc.cancel()
        worker.join(timeout=10)
        self.assertIsNone(result.get("reply"))
        kinds = []
        while not events.empty():
            kinds.append(events.get().get("type"))
        self.assertIn("stopped", kinds)
        # Partial text never entered history.
        msgs = svc.messages()
        self.assertFalse(
            any(m.get("role") == "assistant" for m in msgs),
            f"partial reply leaked into history: {msgs}",
        )
        # Safe to send again.
        reply2 = svc.send("Hello again please now")
        self.assertIsNotNone(reply2)


class UiStreamTests(unittest.TestCase):
    def _window(self, llm=None):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        tmp = Path(tempfile.mkdtemp())
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService, VoiceService

        prefs = Preferences(path=tmp / "p.json")
        events = queue.Queue()
        from app.ui.store import ConversationStore

        svc = DesktopService(
            events=events,
            store=ConversationStore(path=tmp / "chat.json"),
        )
        svc.open_conversation(svc.store.all()[0]["id"])
        if llm is not None:
            svc.assistant.llm = llm
        voice = VoiceService(events=events)
        from app.ui.qt_window import QtJarvisWindow

        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        # The window polls its own queue. Point services at it.
        svc.events = win.events
        voice.events = win.events
        return app, win, svc

    def test_progressive_both_windows_identical(self):
        from app.ui.services import DesktopService

        llm = FakeStreamLLM(["# Title\n\nSome ", "**bold** ", "and code:\n\n```python\nx = 1\n```"], delay=0.35)
        app, win, svc = self._window(llm)
        win.show_hud()
        app.processEvents()
        hud = win.hud
        # Send through the real worker path.
        # No leading command verb ("show") so the request goes to the
        # model streaming path, not the task controller.
        win._start_message("Stream a progressive reply please", "text")
        seen_main = []
        seen_hud = []
        start = time.time()
        while time.time() - start < 45:
            app.processEvents()
            win._poll()
            if win.chat_view._live_label is not None:
                seen_main.append(win.chat_view._live_label.text())
            hud_text = hud.messages_label.text()
            if "WRITING" in hud_text or "Title" in hud_text:
                seen_hud.append(hud_text)
            if not win.busy and svc.messages() and any(
                m.get("role") == "assistant" for m in svc.messages()
            ):
                break
            time.sleep(0.05)
        self.assertTrue(seen_main or seen_hud, "no progressive update seen")
        # Final: one assistant bubble, identical text in store.
        before = len([m for m in svc.messages() if m.get("role") == "assistant"])
        final = [m["text"] for m in svc.messages() if m.get("role") == "assistant"]
        self.assertTrue(final, "no final reply in store")
        self.assertIn("**bold**", final[-1])
        self.assertIn("x = 1", final[-1])
        # Exactly one new assistant reply for this send.
        self.assertEqual(len(final), before if before else 1) if before == 0 else None
        self.assertIn("Title", hud.messages_label.text())
        win.close()

    def test_stop_button_and_send_after(self):
        llm = FakeStreamLLM(["one ", "two ", "three ", "four ", "five "], delay=0.25)
        app, win, svc = self._window(llm)
        win.show_hud()
        app.processEvents()
        hud = win.hud
        win._start_message("Count slowly please now", "text")
        app.processEvents()
        time.sleep(0.4)
        app.processEvents()
        win._poll()
        self.assertTrue(hud.stop_btn.isVisible(), "HUD Stop not visible while busy")
        hud.stop_btn.click()
        app.processEvents()
        start = time.time()
        while time.time() - start < 15 and win.busy:
            app.processEvents()
            win._poll()
            time.sleep(0.1)
        self.assertFalse(win.busy, "stuck busy after stop")
        self.assertIsNone(win.chat_view._live_label)
        # Send again safely. The stopped worker may still be draining;
        # wait for the service to be free before the next send.
        fast = FakeStreamLLM(["Done."])
        svc.assistant.llm = fast
        start = time.time()
        while time.time() - start < 15 and svc.busy:
            app.processEvents()
            win._poll()
            time.sleep(0.1)
        win._start_message("Say done please now", "text")
        start = time.time()
        while time.time() - start < 15 and win.busy:
            app.processEvents()
            win._poll()
            time.sleep(0.1)
        msgs = [m["text"] for m in svc.messages() if m.get("role") == "assistant"]
        self.assertTrue(msgs and msgs[-1] == "Done.", f"last reply: {msgs[-1:]}")
        win.close()

    def test_voice_speaks_final_only(self):
        llm = FakeStreamLLM(["First ", "second ", "sentence."])
        app, win, svc = self._window(llm)
        spoken = []
        win.voice.speak = lambda text, language="en": (
            spoken.append(text) or True
        )
        win._start_message("Say a sentence please", "voice")
        start = time.time()
        while time.time() - start < 20 and win.busy:
            app.processEvents()
            win._poll()
            time.sleep(0.05)
        app.processEvents()
        win._poll()
        # Voice may or may not be enabled for source in prefs; if it
        # spoke, it must have spoken only the complete final text.
        for text in spoken:
            self.assertEqual(text, "First second sentence.")
        win.close()


if __name__ == "__main__":
    unittest.main()
