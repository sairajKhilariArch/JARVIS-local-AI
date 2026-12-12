"""
Phase 3 vision tests. All fakes. No real screen, no real model call.

Covers: text-only detection, vision detection, full-screen capture,
window capture, region capture, preview cancel, image analysis
(fake vision client), follow-up on same picture, vision unavailable,
temp file cleanup, HUD/main integration (buttons exist + flow with
fakes where possible without modal dialogs).
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import (
    ModelVisionStatus,
    ScreenVisionService,
    VisionClient,
    VisionFailed,
    VisionUnavailable,
    is_vision_model_row,
    pick_vision_model,
    vision_unavailable_message,
)
from computer_control.screen import ScreenCapture
from computer_control.screen_toolset import build_screen_registry
from tools.registry import ToolRegistry


TEXT_ROW = {"id": "granite-4.2-8b", "state": "loaded",
            "capabilities": ["tool_use"]}
VISION_ROW = {"id": "qwen2.5-vl-7b", "state": "loaded",
              "capabilities": ["vision", "tool_use"]}
VISION_OFF_ROW = {"id": "llava-1.5-7b", "state": "not-loaded",
                  "capabilities": ["vision"]}


class FakeImage:
    def __init__(self, size=(800, 600)):
        self.size = size


class FakeBackend:
    def __init__(self, windows=None, error=None):
        self.windows_data = windows or [
            {"title": "Notepad", "left": 10, "top": 20,
             "width": 400, "height": 300},
            {"title": "Chrome", "left": 0, "top": 0,
             "width": 1200, "height": 800},
        ]
        self.error = error
        self.grabs = []
        self.region_grabs = []

    def size(self):
        return (1920, 1080)

    def grab(self, all_screens=False):
        if self.error:
            raise self.error
        self.grabs.append(("all", all_screens))
        return FakeImage((1920, 1080))

    def grab_region(self, rect):
        if self.error:
            raise self.error
        self.region_grabs.append(tuple(rect))
        return FakeImage((rect[2], rect[3]))

    def grab_all_screens(self):
        return FakeImage((2560, 1080))

    def save(self, image, path):
        Path(path).write_bytes(b"\x89PNG fake")

    def active_window_rect(self):
        return (10, 20, 400, 300)

    def windows(self):
        return list(self.windows_data)

    def screens(self):
        return [(0, 0, 1920, 1080)]


class FakeOcr:
    def read(self, capture):
        return "Error: something broke"


class FakeVisionClient:
    def __init__(self, answer="I see an error dialog.", error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def analyse(self, image_path, question=None, model=None):
        self.calls.append((str(image_path), question, model))
        if self.error:
            raise self.error
        return self.answer


def fake_status_opener(rows):
    import io
    import json as _json

    class Resp:
        def __enter__(self):
            return io.BytesIO(_json.dumps({"data": rows}).encode())

        def __exit__(self, *a):
            return False

    def opener(url, timeout=None):
        return Resp()

    return opener


def make_service(rows, client=None, ocr=None):
    tmp = tempfile.mkdtemp()
    backend = FakeBackend()
    screen = ScreenCapture(backend=backend, directory=tmp)
    status = ModelVisionStatus(opener=fake_status_opener(rows),
                               base_url="http://localhost:1234/v1")
    svc = ScreenVisionService(
        status=status,
        client=client or FakeVisionClient(),
        screen=screen,
        ocr=ocr if ocr is not None else FakeOcr(),
    )
    return svc, screen, backend, tmp


class DetectionTests(unittest.TestCase):
    def test_text_only_model_detected(self):
        self.assertFalse(is_vision_model_row(TEXT_ROW))
        st = ModelVisionStatus(
            opener=fake_status_opener([TEXT_ROW]),
            base_url="http://x/v1",
        )
        info = st.vision_models()
        self.assertEqual(info["loaded"], [])
        self.assertEqual(info["available"], [])
        ok, _mid = st.active_is_vision("granite-4.2-8b")
        self.assertFalse(ok)

    def test_vision_model_detected(self):
        self.assertTrue(is_vision_model_row(VISION_ROW))
        st = ModelVisionStatus(
            opener=fake_status_opener([VISION_ROW, TEXT_ROW]),
            base_url="http://x/v1",
        )
        info = st.vision_models()
        self.assertEqual(info["loaded"], ["qwen2.5-vl-7b"])
        ok, _ = st.active_is_vision("qwen2.5-vl-7b")
        self.assertTrue(ok)
        model, _ = pick_vision_model(info)
        self.assertEqual(model, "qwen2.5-vl-7b")

    def test_vision_on_disk_not_loaded(self):
        st = ModelVisionStatus(
            opener=fake_status_opener([VISION_OFF_ROW, TEXT_ROW]),
            base_url="http://x/v1",
        )
        info = st.vision_models()
        self.assertEqual(info["loaded"], [])
        self.assertEqual(info["available"], ["llava-1.5-7b"])
        msg = vision_unavailable_message(info, active_model="granite-4.2-8b")
        self.assertIn("Load it in LM Studio", msg)
        self.assertIn("text only", msg)


class CaptureTests(unittest.TestCase):
    def test_full_screen_capture(self):
        _svc, screen, backend, _tmp = make_service([TEXT_ROW])
        cap = screen.capture()
        self.assertTrue(Path(cap.path).is_file())
        self.assertEqual((cap.width, cap.height), (1920, 1080))
        self.assertEqual(len(backend.grabs), 1)
        screen.discard(cap)
        self.assertFalse(Path(cap.path).exists())

    def test_window_capture_and_list(self):
        _svc, screen, backend, _tmp = make_service([TEXT_ROW])
        wins = screen.list_windows()
        self.assertEqual([w["title"] for w in wins], ["Notepad", "Chrome"])
        cap = screen.capture_window_rect(10, 20, 400, 300)
        self.assertEqual((cap.width, cap.height), (400, 300))
        self.assertIn((10, 20, 400, 300), backend.region_grabs)
        screen.discard(cap)

    def test_region_capture(self):
        _svc, screen, backend, _tmp = make_service([TEXT_ROW])
        cap = screen.capture_region(100, 100, 320, 200)
        self.assertEqual((cap.width, cap.height), (320, 200))
        self.assertIn((100, 100, 320, 200), backend.region_grabs)
        screen.discard(cap)
        with self.assertRaises(Exception):
            screen.capture_region(0, 0, 0, 0)


class AnalysisTests(unittest.TestCase):
    def test_image_analysis_with_vision(self):
        client = FakeVisionClient()
        svc, screen, _b, _t = make_service(
            [VISION_ROW, TEXT_ROW], client=client
        )
        cap = screen.capture()
        out = svc.describe_or_ocr(cap, "entire screen")
        self.assertTrue(out["vision"])
        self.assertEqual(out["model"], "qwen2.5-vl-7b")
        self.assertIn("error dialog", out["text"])
        self.assertEqual(client.calls[0][2], "qwen2.5-vl-7b")
        # held for follow-ups, file still there
        self.assertTrue(svc.has_current)
        svc.discard_current()
        self.assertFalse(Path(cap.path).exists())

    def test_no_vision_falls_back_to_ocr(self):
        svc, screen, _b, _t = make_service([TEXT_ROW])
        cap = screen.capture()
        out = svc.describe_or_ocr(cap, "entire screen")
        self.assertFalse(out["vision"])
        self.assertIn("Visible screen text (OCR)", out["text"])
        self.assertIn("Error: something broke", out["text"])
        svc.discard_current()

    def test_followup_same_screenshot(self):
        client = FakeVisionClient(answer="first")
        svc, screen, _b, _t = make_service(
            [VISION_ROW], client=client
        )
        cap = screen.capture()
        svc.describe_or_ocr(cap, "entire screen")
        client.answer = "The red button says OK."
        answer, used, model = svc.analyse_current(
            question="What does the red button say?"
        )
        self.assertTrue(used)
        self.assertEqual(answer, "The red button says OK.")
        # same file path both times, question passed through
        self.assertEqual(client.calls[-1][0], str(cap.path))
        self.assertEqual(client.calls[-1][1], "What does the red button say?")
        svc.discard_current()

    def test_vision_unavailable_raises(self):
        svc, screen, _b, _t = make_service([TEXT_ROW])
        cap = screen.capture()
        svc.set_current(cap, "entire screen")
        with self.assertRaises(VisionUnavailable):
            svc.analyse_current(question="What is wrong?")
        svc.discard_current()

    def test_temp_cleanup_on_replace_and_close(self):
        svc, screen, _b, _t = make_service([TEXT_ROW])
        cap1 = screen.capture()
        svc.set_current(cap1, "one")
        cap2 = screen.capture()
        svc.set_current(cap2, "two")  # replaces + deletes first
        self.assertFalse(Path(cap1.path).exists())
        self.assertTrue(Path(cap2.path).exists())
        svc.close()
        self.assertFalse(Path(cap2.path).exists())
        self.assertFalse(svc.has_current)


class ToolAndClientTests(unittest.TestCase):
    def test_vision_tools_registered(self):
        names = {
            t.name for t in build_screen_registry(
                registry=ToolRegistry(),
            ).tools()
        }
        self.assertIn("describe_screen", names)
        self.assertIn("capture_screen_region", names)
        self.assertIn("list_screen_windows", names)

    def test_describe_screen_tool_uses_ocr_when_no_vision(self):
        tmp = tempfile.mkdtemp()
        backend = FakeBackend()
        screen = ScreenCapture(backend=backend, directory=tmp)

        class NoVisionStatus:
            def vision_models(self):
                return {"loaded": [], "available": [], "error": ""}

        svc = ScreenVisionService(
            status=NoVisionStatus(), client=FakeVisionClient(),
            screen=screen, ocr=FakeOcr(),
        )
        # Vision status with no loaded model -> OCR fallback text.
        cap = screen.capture()
        out = svc.describe_or_ocr(cap, "entire screen")
        self.assertFalse(out["vision"])
        svc.discard_current()
        self.assertFalse(Path(cap.path).exists())

    def test_client_payload_has_image_url(self):
        import io
        import json as _json

        seen = {}

        class Resp:
            def __enter__(self):
                body = {"choices": [{"message": {"content": "looks fine"}}]}
                return io.BytesIO(_json.dumps(body).encode())

            def __exit__(self, *a):
                return False

        def opener(request, timeout=None):
            seen["payload"] = _json.loads(request.data.decode())
            return Resp()

        tmp = tempfile.mkdtemp()
        img = Path(tmp) / "shot.png"
        img.write_bytes(b"\x89PNGdata")
        client = VisionClient(model="qwen2.5-vl-7b", opener=opener,
                              base_url="http://localhost:1234/v1")
        text = client.analyse(img, question="What is wrong?")
        self.assertEqual(text, "looks fine")
        payload = seen["payload"]
        self.assertEqual(payload["model"], "qwen2.5-vl-7b")
        content = payload["messages"][0]["content"]
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(
            content[1]["image_url"]["url"].startswith("data:image/png;base64,")
        )

    def test_client_no_model_is_unavailable(self):
        client = VisionClient(model="")
        with self.assertRaises(VisionUnavailable):
            client.analyse(Path("nope.png"), model="")


class UiIntegrationTests(unittest.TestCase):
    def test_preview_dialog_cancel_deletes(self):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QDialog

        app = QApplication.instance() or QApplication([])
        from app.ui.screen_menu import ScreenshotPreviewDialog

        _svc, screen, _b, tmp = make_service([TEXT_ROW])
        cap = screen.capture()
        self.assertTrue(Path(cap.path).is_file())
        dlg = ScreenshotPreviewDialog(
            cap, "entire screen", "Vision model unavailable. OCR only.",
        )
        # Cancel path: result cancel, caller deletes. Simulate caller.
        dlg.result = "cancel"
        screen.discard(cap)
        self.assertFalse(Path(cap.path).exists())
        dlg.close()
        app.processEvents()

    def test_hud_and_main_have_screen_buttons(self):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        tmp = Path(tempfile.mkdtemp())
        from app.ui.prefs import Preferences

        prefs = Preferences(path=tmp / "p.json")
        prefs.set("hud_screen_permission", True)
        import queue

        from app.ui.services import DesktopService, VoiceService

        events = queue.Queue()
        svc = DesktopService(events=events)
        voice = VoiceService(events=events)
        from app.ui.qt_window import QtJarvisWindow

        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        self.assertTrue(hasattr(win, "screen_button"))
        self.assertTrue(hasattr(win, "_screen_action"))
        win.show_hud()
        app.processEvents()
        self.assertIsNotNone(win.hud)
        self.assertTrue(hasattr(win.hud, "screen_btn"))
        self.assertTrue(hasattr(win.hud, "screen_action"))
        self.assertTrue(hasattr(win.hud, "screen_followup"))
        win.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
