"""Tests for the chat copy helpers."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ui.copy_text import code_blocks, conversation_text


class CopyTextTests(unittest.TestCase):

    def test_code_blocks_join_every_fence(self):
        text = (
            "First.\n\n```python\nprint(1)\n```\n\n"
            "Second.\n\n```\nx = 2\n```\n"
        )

        self.assertEqual(code_blocks(text), "print(1)\n\nx = 2")

    def test_code_blocks_empty_without_fences(self):
        self.assertEqual(code_blocks("No code here."), "")
        self.assertEqual(code_blocks("```\n\n```"), "")

    def test_conversation_text_uses_speakers_and_skips_tools(self):
        messages = [
            {"role": "system", "text": "old system"},
            {"role": "user", "text": "hello"},
            {"role": "assistant", "text": "hi"},
            {"role": "error", "text": "broken"},
            {"role": "tool", "text": '{"tool": "x"}'},
            {"role": "assistant", "text": ""},
        ]

        self.assertEqual(
            conversation_text(messages),
            "SYSTEM:\nold system\n\n"
            "YOU:\nhello\n\n"
            "JARVIS:\nhi\n\n"
            "PROBLEM:\nbroken",
        )

    def test_conversation_text_empty_for_no_messages(self):
        self.assertEqual(conversation_text([]), "")
        self.assertEqual(conversation_text(None), "")


if __name__ == "__main__":
    unittest.main()
