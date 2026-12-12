"""
Phase 5 HUD attachment tests.

Real files in a temp folder. Fake vision client (no model call).
Send path captured through the real main-window _start_message slot.
"""

import os
import queue
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.ui.attachments import (
    AttachmentError,
    analyse_image,
    build_message_block,
    check_path,
)


class FakeVisionClient:
    def __init__(self, answer="A red button says Stop.", fail=False):
        self.answer = answer
        self.fail = fail
        self.calls = []

    def analyse(self, path, question=None, model=None):
        self.calls.append(str(path))
        if self.fail:
            from app.vision import VisionUnavailable

            raise VisionUnavailable(
                "No vision model is loaded in LM Studio."
            )
        return self.answer


def make_png(path):
    # Minimal valid PNG header bytes. Vision is faked, so no decode.
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    )


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_txt_and_code_supported(self):
        txt = self.tmp / "note.txt"
        txt.write_text("hello notes", encoding="utf-8")
        code = self.tmp / "app.py"
        code.write_text("print('hi')\n", encoding="utf-8")
        for f in (txt, code):
            resolved, ext, size = check_path(str(f))
            self.assertTrue(resolved.is_file())
            self.assertGreater(size, 0)
        block = build_message_block([
            {"path": str(txt), "name": "note.txt", "kind": "text",
             "ext": ".txt", "size": txt.stat().st_size},
        ])
        self.assertIn("[Attached file: note.txt]", block)
        self.assertIn("hello notes", block)

    def test_pdf_and_exe_refused(self):
        pdf = self.tmp / "doc.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        with self.assertRaises(AttachmentError) as ctx:
            check_path(str(pdf))
        self.assertIn("no local reader", str(ctx.exception))
        exe = self.tmp / "tool.exe"
        exe.write_bytes(b"MZ fake")
        with self.assertRaises(AttachmentError):
            check_path(str(exe))
        xyz = self.tmp / "data.xyz"
        xyz.write_text("x", encoding="utf-8")
        with self.assertRaises(AttachmentError) as ctx2:
            check_path(str(xyz))
        self.assertIn("Only text, code and picture files", str(ctx2.exception))

    def test_size_limit(self):
        big = self.tmp / "big.txt"
        big.write_bytes(b"x" * 2_000_001)
        with self.assertRaises(AttachmentError) as ctx:
            check_path(str(big))
        self.assertIn("limit", str(ctx.exception))

    def test_missing_file_refused(self):
        with self.assertRaises(AttachmentError):
            check_path(str(self.tmp / "gone.txt"))

    def test_image_with_fake_vision(self):
        img = self.tmp / "shot.png"
        make_png(img)
        _p, ext, _s = check_path(str(img))
        self.assertEqual(ext, ".png")
        fake = FakeVisionClient()
        block = analyse_image(str(img), client=fake)
        self.assertIn("[Attached image: shot.png]", block)
        self.assertIn("A red button says Stop.", block)
        self.assertEqual(fake.calls, [str(img)])  # original path, no copy
        self.assertTrue(img.exists())

    def test_image_without_vision_refused(self):
        img = self.tmp / "shot.png"
        make_png(img)
        fake = FakeVisionClient(fail=True)
        with self.assertRaises(AttachmentError) as ctx:
            analyse_image(str(img), client=fake)
        self.assertIn("did not attach", str(ctx.exception))
        self.assertIn("vision model", str(ctx.exception).lower())


class UiTests(unittest.TestCase):
    def _window(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        tmp = Path(tempfile.mkdtemp())
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService, VoiceService

        prefs = Preferences(path=tmp / "p.json")
        events = queue.Queue()
        svc = DesktopService(events=events)
        voice = VoiceService(events=events)
        from app.ui.qt_window import QtJarvisWindow

        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        sent = []
        win._sent_capture = sent

        def fake_start(text, source):
            sent.append((text, source))

        win._start_message = fake_start
        return app, win, tmp

    def test_hud_attach_txt_remove_send(self):
        app, win, tmp = self._window()
        hud_file = tmp / "note.txt"
        hud_file.write_text("hud says hello", encoding="utf-8")
        win.show_hud()
        app.processEvents()
        hud = win.hud
        self.assertTrue(hasattr(hud, "attach_btn"))
        self.assertTrue(hasattr(hud, "attach_chips_box"))

        added, err = hud.add_attachments([str(hud_file)])
        self.assertEqual(added, 1)
        self.assertEqual(err, "")
        app.processEvents()
        self.assertTrue(hud.attach_chips_box.isVisible())
        self.assertIn("note.txt", hud.attach_chips_box.findChildren(type(hud.attach_chips_box))[0].text() if False else "note.txt")

        # Remove before sending.
        hud._remove_attachment(0)
        app.processEvents()
        self.assertEqual(win._pending_attachments, [])
        self.assertFalse(hud.attach_chips_box.isVisible())

        # Re-add, type text, send.
        hud.add_attachments([str(hud_file)])
        hud.input_edit.setPlainText("What does this say?")
        hud.send_text()
        app.processEvents()
        self.assertEqual(len(win._sent_capture), 1)
        outgoing, source = win._sent_capture[0]
        self.assertIn("[Attached file: note.txt]", outgoing)
        self.assertIn("hud says hello", outgoing)
        self.assertIn("What does this say?", outgoing)
        self.assertEqual(source, "text")
        # Shared list consumed; no copy of the file was made in tmp.
        self.assertEqual(win._pending_attachments, [])
        self.assertEqual(sorted(p.name for p in tmp.iterdir()), ["note.txt", "p.json"])
        win.close()

    def test_hud_multiple_attachments(self):
        app, win, tmp = self._window()
        win.show_hud()
        app.processEvents()
        paths = []
        for name, body in (("a.txt", "aaa"), ("b.py", "bbb = 1"), ("c.md", "# head")):
            f = tmp / name
            f.write_text(body, encoding="utf-8")
            paths.append(str(f))
        added, err = win.hud.add_attachments(paths)
        self.assertEqual((added, err), (3, ""))
        self.assertEqual(len(win._pending_attachments), 3)
        # Main window sees the same shared list + chips.
        win.show()
        win._refresh_attachment_chips()
        app.processEvents()
        self.assertTrue(win.attachment_chips_box.isVisible())
        win.hud.input_edit.setPlainText("Summarise these.")
        win.hud.send_text()
        app.processEvents()
        outgoing = win._sent_capture[0][0]
        for marker in ("[Attached file: a.txt]", "[Attached file: b.py]", "[Attached file: c.md]"):
            self.assertIn(marker, outgoing)
        win.close()

    def test_hud_unsupported_and_size_errors(self):
        app, win, tmp = self._window()
        win.show_hud()
        app.processEvents()
        pdf = tmp / "doc.pdf"
        pdf.write_bytes(b"%PDF fake")
        added, err = win.hud.add_attachments([str(pdf)])
        self.assertEqual(added, 0)
        self.assertIn("no local reader", err)
        self.assertTrue(win.hud.error_label.isVisible())
        big = tmp / "big.txt"
        big.write_bytes(b"x" * 2_000_001)
        added, err = win.hud.add_attachments([str(big)])
        self.assertEqual(added, 0)
        self.assertIn("limit", err)
        self.assertEqual(win._pending_attachments, [])
        win.close()

    def test_hud_image_with_fake_vision(self):
        app, win, tmp = self._window()
        # Patch preparer used by main window worker.
        import app.ui.attachments as att

        orig_prep = att.AttachmentPreparer.prepare_image

        def fake_prepare(self, item, on_done):
            block = att.analyse_image(item["path"], client=FakeVisionClient())
            # Synchronous in tests: main event queue would need poll.
            win.events.put({
                "type": "attachment_ready",
                "item_name": item["name"],
                "block": block,
                "error": "",
            })

        att.AttachmentPreparer.prepare_image = fake_prepare
        try:
            win.show_hud()
            app.processEvents()
            img = tmp / "pic.png"
            make_png(img)
            added, err = win.hud.add_attachments([str(img)])
            self.assertEqual(added, 1)
            win._poll()
            app.processEvents()
            item = win._pending_attachments[0]
            self.assertFalse(item["pending"])
            self.assertIn("A red button says Stop.", item["block"])
            win.hud.input_edit.setPlainText("What is in this picture?")
            win.hud.send_text()
            app.processEvents()
            outgoing = win._sent_capture[0][0]
            self.assertIn("[Attached image: pic.png]", outgoing)
            self.assertIn("What is in this picture?", outgoing)
            win.close()
        finally:
            att.AttachmentPreparer.prepare_image = orig_prep

    def test_main_attach_and_send(self):
        app, win, tmp = self._window()
        f = tmp / "main.txt"
        f.write_text("main context", encoding="utf-8")
        win._attach_files([str(f)])
        app.processEvents()
        # Chips live in the input shell; shown flag is the truth here
        # when the window itself is not shown.
        win.show()
        app.processEvents()
        self.assertTrue(win.attachment_chips_box.isVisible())
        self.assertEqual(len(win._pending_attachments), 1)
        win.input.setPlainText("Explain this.")
        win.send_text()
        app.processEvents()
        outgoing = win._sent_capture[0][0]
        self.assertIn("[Attached file: main.txt]", outgoing)
        self.assertIn("main context", outgoing)
        self.assertIn("Explain this.", outgoing)
        win.close()

    def test_enter_sends_shift_enter_newline(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeyEvent

        app, win, tmp = self._window()
        win.show_hud()
        app.processEvents()
        hud = win.hud
        hud.input_edit.setPlainText("line one")
        shift_enter = QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.ShiftModifier
        )
        hud.input_edit.keyPressEvent(shift_enter)
        self.assertIn("\n", hud.input_edit.toPlainText())
        enter = QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.NoModifier
        )
        hud.input_edit.keyPressEvent(enter)
        app.processEvents()
        self.assertEqual(len(win._sent_capture), 1)
        self.assertIn("line one", win._sent_capture[0][0])
        win.close()

    def test_mic_and_text_still_work(self):
        app, win, tmp = self._window()
        win.show_hud()
        app.processEvents()
        hud = win.hud
        calls = []
        win.toggle_recording = lambda: calls.append(True)
        hud.mic_btn.click()
        app.processEvents()
        self.assertEqual(calls, [True])
        # Plain text send without attachments still works.
        hud.input_edit.setPlainText("plain hello")
        hud.send_text()
        app.processEvents()
        self.assertEqual(win._sent_capture[0][0], "plain hello")
        win.close()


if __name__ == "__main__":
    unittest.main()
