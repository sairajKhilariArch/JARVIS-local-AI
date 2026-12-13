"""TTS Phase 1: speech text cleaning for Piper.

The visual reply keeps Markdown, emojis and code. These tests pin the
speech-only copy: no formatting symbols reach Piper, fenced code
becomes one short line, and Hindi/Marathi words survive.
"""

import unittest

from voice.speech_text import clean_speech_text


class CleanSpeechTextTests(unittest.TestCase):

    def test_bold(self):
        self.assertEqual(
            clean_speech_text("**Hello, how are you?**"),
            "Hello, how are you?",
        )

    def test_italic(self):
        self.assertEqual(
            clean_speech_text("*Rust* is a systems programming language."),
            "Rust is a systems programming language.",
        )

    def test_heading(self):
        self.assertEqual(clean_speech_text("## Introduction"), "Introduction")

    def test_emoji_removed(self):
        self.assertEqual(clean_speech_text("I love this! 😊"), "I love this!")

    def test_link_keeps_label_only(self):
        self.assertEqual(
            clean_speech_text("[OpenAI](https://openai.com)"), "OpenAI"
        )

    def test_inline_code_keeps_words(self):
        self.assertEqual(
            clean_speech_text('`print("Hello")`'), "print(Hello)"
        )

    def test_fenced_rust_becomes_one_line(self):
        text = 'Code:\n```rust\nfn main() { println!("Hi"); }\n```\nDone.'
        self.assertEqual(
            clean_speech_text(text),
            "Code: I've included a Rust code example on screen. Done.",
        )

    def test_fenced_python_becomes_one_line(self):
        self.assertEqual(
            clean_speech_text("```python\nprint(1)\n```"),
            "I've included a Python code example on screen.",
        )

    def test_fenced_without_language(self):
        self.assertEqual(
            clean_speech_text("```\ncode only here\n```"),
            "I've included the code example on screen.",
        )

    def test_only_code_still_speaks_one_line(self):
        result = clean_speech_text("```rust\nfn main() {}\n```")
        self.assertEqual(
            result, "I've included a Rust code example on screen."
        )

    def test_open_fence_from_stopped_stream(self):
        self.assertEqual(
            clean_speech_text("Text.\n```python\nprint(2)"),
            "Text. I've included a Python code example on screen.",
        )

    def test_lists(self):
        self.assertEqual(
            clean_speech_text("- one\n- two\n1. first\n2. second"),
            "one two first second",
        )

    def test_hindi(self):
        self.assertEqual(
            clean_speech_text("नमस्ते! मैं **जार्विस** हूँ। 😊"),
            "नमस्ते! मैं जार्विस हूँ।",
        )

    def test_marathi(self):
        self.assertEqual(
            clean_speech_text("नमस्कार! मी **जार्विस** आहे. 😊"),
            "नमस्कार! मी जार्विस आहे.",
        )

    def test_mixed_english_and_hindi(self):
        self.assertEqual(
            clean_speech_text("Hello नमस्ते, how are you?"),
            "Hello नमस्ते, how are you?",
        )

    def test_empty(self):
        self.assertEqual(clean_speech_text(""), "")
        self.assertEqual(clean_speech_text("   "), "")
        self.assertEqual(clean_speech_text(None), "")

    def test_html_tags_removed_text_kept(self):
        self.assertEqual(
            clean_speech_text("<p>Rich <b>text</b> here.</p>"),
            "Rich text here.",
        )

    def test_no_markdown_marks_reach_speech(self):
        result = clean_speech_text(
            "## Title\n\n**Bold** *italic* `code` [link](https://x.com) 😊"
        )
        for mark in ("*", "`", "#", "[", "]", "(", ")"):
            self.assertNotIn(mark, result)

    def test_input_not_changed(self):
        original = "**Hi** 😊"
        clean_speech_text(original)
        self.assertEqual(original, "**Hi** 😊")


if __name__ == "__main__":
    unittest.main()
