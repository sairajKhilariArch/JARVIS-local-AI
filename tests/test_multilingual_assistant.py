"""
Multilingual understanding and reply tests.

The language model is faked, so no LM Studio request is made. These tests
check detection, the system prompt, language switching and history.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS, default_language
from language.detector import detect_language
from language.prompts import (
    CLARIFICATION_MESSAGE,
    SUPPORTED_LANGUAGES,
    system_prompt,
)


class FakeLLM:
    """Returns a fixed answer and remembers every request."""

    def __init__(self, answer="The answer.", error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        if self.error is not None:
            raise self.error

        return self.answer

    @property
    def last_system(self):
        return self.calls[-1][0]["content"]

    @property
    def last_user(self):
        return self.calls[-1][-1]["content"]


def make_jarvis(answer="The answer."):
    jarvis = JARVIS()
    jarvis.llm = FakeLLM(answer)

    return jarvis, jarvis.llm


class DetectionTests(unittest.TestCase):

    def test_english(self):
        result = detect_language("What is Python?")

        self.assertEqual(result.language, "en")
        self.assertEqual(result.confidence, "high")
        self.assertFalse(result.needs_clarification)
        self.assertFalse(result.mixed)

    def test_hindi(self):
        result = detect_language("मुझे आज का मौसम बताओ")

        self.assertEqual(result.language, "hi")
        self.assertFalse(result.needs_clarification)

    def test_marathi(self):
        result = detect_language("मला आजचे हवामान सांगा")

        self.assertEqual(result.language, "mr")
        self.assertFalse(result.needs_clarification)

    def test_marathi_short_question(self):
        self.assertEqual(detect_language("काय आहे हे?").language, "mr")

    def test_hindi_question_words(self):
        self.assertEqual(
            detect_language("यह क्या है और कैसे काम करता है?").language, "hi"
        )

    def test_mixed_hindi_english(self):
        result = detect_language("मुझे weather बताओ")

        self.assertEqual(result.language, "hi")
        self.assertTrue(result.mixed)
        self.assertFalse(result.needs_clarification)

    def test_mixed_marathi_english(self):
        result = detect_language("मला Python बद्दल सांगा")

        self.assertEqual(result.language, "mr")
        self.assertTrue(result.mixed)

    def test_english_dominates_a_mixed_message(self):
        result = detect_language("Please tell me about the आज का मौसम report")

        self.assertEqual(result.language, "en")

    def test_short_devanagari_asks(self):
        for text in ("नमस्ते", "हो", "ठीक"):
            result = detect_language(text)

            self.assertTrue(result.needs_clarification, text)
            self.assertIn("short", result.reason)

    def test_no_letters_asks(self):
        result = detect_language("12345 !!!")

        self.assertTrue(result.needs_clarification)
        self.assertEqual(result.reason, "no letters")

    def test_empty_message_asks(self):
        self.assertTrue(detect_language("").needs_clarification)
        self.assertTrue(detect_language("   ").needs_clarification)

    def test_code_is_english(self):
        result = detect_language("def hello():\n    return 1")

        self.assertEqual(result.language, "en")
        self.assertFalse(result.needs_clarification)

    def test_filename_is_english(self):
        self.assertEqual(detect_language("open report.pdf").language, "en")


class PromptTests(unittest.TestCase):

    def test_each_language_names_itself(self):
        for code, name in SUPPORTED_LANGUAGES.items():
            prompt = system_prompt(code)

            self.assertIn(name, prompt)
            self.assertIn("JARVIS", prompt)

    def test_devanagari_is_requested_for_hindi_and_marathi(self):
        for code in ("hi", "mr"):
            self.assertIn("Devanagari", system_prompt(code))

    def test_technical_terms_are_protected(self):
        for code in ("en", "hi", "mr"):
            prompt = system_prompt(code)

            self.assertIn("Never translate code", prompt)
            self.assertIn("file names", prompt)

    def test_unknown_language_falls_back_to_english(self):
        self.assertEqual(system_prompt("fr"), system_prompt("en"))

    def test_default_language_setting(self):
        self.assertIn(default_language(), SUPPORTED_LANGUAGES)


class AssistantLanguageTests(unittest.TestCase):

    def test_english_question_gets_an_english_prompt(self):
        jarvis, llm = make_jarvis("Python is a programming language.")

        reply = jarvis.ask("What is Python?")

        self.assertEqual(reply, "Python is a programming language.")
        self.assertIn("English", llm.last_system)
        self.assertEqual(jarvis.language, "en")

    def test_hindi_question_gets_a_hindi_prompt(self):
        jarvis, llm = make_jarvis("पायथन एक प्रोग्रामिंग भाषा है।")

        reply = jarvis.ask("पायथन क्या है?")

        self.assertEqual(reply, "पायथन एक प्रोग्रामिंग भाषा है।")
        self.assertIn("Hindi", llm.last_system)
        self.assertIn("पायथन क्या है?", llm.last_user)
        self.assertEqual(jarvis.language, "hi")

    def test_marathi_question_gets_a_marathi_prompt(self):
        jarvis, llm = make_jarvis("पायथन ही एक प्रोग्रामिंग भाषा आहे.")

        reply = jarvis.ask("पायथन म्हणजे काय?")

        self.assertIn("Marathi", llm.last_system)
        self.assertIn("प्रोग्रामिंग", reply)
        self.assertEqual(jarvis.language, "mr")

    def test_english_to_hindi_switch_keeps_history(self):
        jarvis, llm = make_jarvis("उत्तर.")

        jarvis.ask("What is Python?")
        history_length = len(jarvis.conversation)

        jarvis.ask("और मुझे Java के बारे में बताओ")

        self.assertEqual(jarvis.language, "hi")
        self.assertIn("Hindi", llm.last_system)
        self.assertEqual(len(jarvis.conversation), history_length + 2)

        contents = [message["content"] for message in llm.calls[-1]]

        self.assertIn("What is Python?", " ".join(contents))
        self.assertIn("और मुझे Java के बारे में बताओ", " ".join(contents))

    def test_hindi_to_marathi_switch(self):
        jarvis, llm = make_jarvis("उत्तर.")

        jarvis.ask("मुझे मौसम बताओ")
        self.assertEqual(jarvis.language, "hi")

        jarvis.ask("मला हवामान सांगा")

        self.assertEqual(jarvis.language, "mr")
        self.assertIn("Marathi", llm.last_system)

    def test_switch_back_to_english(self):
        jarvis, llm = make_jarvis("Answer.")

        jarvis.ask("मला हवामान सांगा")
        jarvis.ask("What is the time complexity of binary search?")

        self.assertEqual(jarvis.language, "en")
        self.assertIn("English", llm.last_system)

    def test_mixed_message_uses_the_dominant_language(self):
        jarvis, llm = make_jarvis("उत्तर.")

        jarvis.ask("मला Python बद्दल सांगा")

        self.assertEqual(jarvis.language, "mr")
        self.assertIn("Marathi", llm.last_system)
        self.assertIn("Python", llm.last_user)

    def test_multi_turn_conversation_across_languages(self):
        jarvis, llm = make_jarvis("answer")

        jarvis.ask("What is a loop?")
        jarvis.ask("इसे उदाहरण से समझाओ")
        jarvis.ask("मराठीत उदाहरण द्या")
        jarvis.ask("Why is that useful?")

        self.assertEqual(jarvis.language, "en")
        self.assertEqual(len(llm.calls), 4)

        # Each request carries the whole history, so context is kept.
        sizes = [len(call) for call in llm.calls]
        self.assertEqual(sizes, [2, 4, 6, 8])

    def test_unclear_message_asks_and_does_not_call_the_model(self):
        jarvis, llm = make_jarvis()

        reply = jarvis.ask("नमस्ते")

        self.assertEqual(reply, CLARIFICATION_MESSAGE)
        self.assertEqual(llm.calls, [])
        self.assertEqual(len(jarvis.conversation), 1)

    def test_reset_restores_english_and_clears_history(self):
        jarvis, llm = make_jarvis("उत्तर.")

        jarvis.ask("मुझे मौसम बताओ")

        jarvis.reset()

        self.assertEqual(len(jarvis.conversation), 1)
        self.assertEqual(jarvis.language, "en")
        self.assertIn("English", jarvis.conversation[0]["content"])

        jarvis.llm = llm
        jarvis.ask("What is Python?")

        self.assertEqual(len(llm.calls[-1]), 2)

    def test_code_is_sent_unchanged(self):
        jarvis, llm = make_jarvis("यह कोड जोड़ता है।")

        code = "def add(a, b):\n    return a + b"

        jarvis.ask(f"यह कोड क्या करता है?\n{code}")

        self.assertIn(code, llm.last_user)
        self.assertIn("Never translate code", llm.last_system)

    def test_technical_terms_are_kept_in_the_question(self):
        jarvis, llm = make_jarvis("JavaScript.")

        jarvis.ask("What is the difference between JavaScript and TypeScript?")

        self.assertIn("JavaScript", llm.last_user)
        self.assertIn("TypeScript", llm.last_user)

    def test_model_error_is_raised_and_history_is_clean(self):
        jarvis, _llm = make_jarvis()
        jarvis.llm = FakeLLM(error=RuntimeError("LM Studio down"))

        before = len(jarvis.conversation)

        with self.assertRaises(RuntimeError):
            jarvis.ask("What is Python?")

        self.assertEqual(len(jarvis.conversation), before)

    def test_local_commands_still_win(self):
        jarvis, llm = make_jarvis()

        jarvis.ask("how much RAM is being used?")

        self.assertEqual(llm.calls, [])

    def test_settings_block(self):
        from config.settings import Settings

        self.assertIsInstance(Settings.LANGUAGE_AUTO_DETECT, bool)
        self.assertIn(Settings.DEFAULT_REPLY_LANGUAGE, SUPPORTED_LANGUAGES)
        self.assertIsInstance(Settings.LANGUAGE_ASK_WHEN_UNSURE, bool)


if __name__ == "__main__":
    unittest.main()
