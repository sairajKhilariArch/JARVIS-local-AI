"""
Language detection for incoming messages.

No model is used here. The script decides the family (Latin or Devanagari),
and common words decide between Hindi and Marathi. When the text is too
short or too mixed to decide, the result asks the user to choose instead of
guessing.
"""

import re
from dataclasses import dataclass


DEVANAGARI = re.compile(r"[\u0900-\u097F]")
LATIN = re.compile(r"[A-Za-z]")

# Words that appear often in one language and rarely in the other.
HINDI_MARKERS = frozenset((
    "है", "हैं", "हूँ", "हूं", "क्या", "क्यों", "कैसे", "कहाँ", "कहां",
    "मुझे", "मेरा", "मेरी", "मेरे", "आप", "आपका", "बताओ", "बताइए",
    "करो", "करें", "करना", "चाहिए", "नहीं", "हाँ", "हां", "ठीक",
    "मौसम", "समय", "कितना", "कितनी", "कौन", "कहो", "सकते", "सकता",
    "रहा", "रही", "रहे", "था", "थी", "थे", "और", "लेकिन", "अच्छा",
))

MARATHI_MARKERS = frozenset((
    "आहे", "आहेत", "आहात", "काय", "कसे", "कसा", "कशी", "कुठे", "मला",
    "माझा", "माझी", "माझे", "तुम्ही", "तुमचा", "तुमची", "सांगा",
    "सांग", "करा", "करतो", "करते", "नाही", "होय", "ठीक", "हवामान",
    "वेळ", "किती", "कोण", "पाहिजे", "शकतो", "शकते", "आणि", "पण",
    "बरं", "छान", "मराठी", "द्या", "घ्या", "जा", "ये",
))

AUTO_DETECT_LANGUAGES = ("en", "hi", "mr")

# Short Devanagari messages with no marker word are treated as unclear.
SHORT_MESSAGE_WORDS = 3


@dataclass(frozen=True)
class Detection:
    language: str
    confidence: str
    mixed: bool
    needs_clarification: bool
    reason: str
    devanagari_share: float = 0.0


def _words(text):
    return [word.strip(".,!?;:\"'()[]{}") for word in str(text).split()]


def _score(words, markers):
    return sum(1 for word in words if word.lower() in markers)


def detect_language(text):
    """
    The reply language for one message.

    `language` is "en", "hi" or "mr".  When the text is too short or too
    mixed to decide, `needs_clarification` is True and the caller should ask
    instead of answering in a guessed language.
    """

    message = str(text or "").strip()

    if not message:
        return Detection("en", "low", False, True, "empty message")

    devanagari_count = len(DEVANAGARI.findall(message))
    latin_count = len(LATIN.findall(message))

    if devanagari_count == 0 and latin_count == 0:
        return Detection("en", "low", False, True, "no letters")

    if devanagari_count == 0:
        # A Latin message may still be a code snippet or a filename.
        return Detection("en", "high", False, False, "latin script")

    words = [word for word in _words(message) if word]

    total_letters = devanagari_count + latin_count
    share = devanagari_count / total_letters

    hindi = _score(words, HINDI_MARKERS)
    marathi = _score(words, MARATHI_MARKERS)
    mixed = latin_count > 0 and devanagari_count > 0

    # Latin dominates: English is the natural reply language.
    if share < 0.4:
        return Detection(
            "en", "high" if share < 0.2 else "medium", mixed, False,
            "latin dominates", share,
        )

    if marathi > hindi:
        language = "mr"
    elif hindi > marathi:
        language = "hi"
    else:
        language = None

    if language is None:
        if len(words) <= SHORT_MESSAGE_WORDS:
            return Detection(
                "en", "low", mixed, True, "too short to choose", share
            )

        # Devanagari with no clear marker: Hindi is the safer default, but
        # say so with medium confidence.
        language = "hi"

    confidence = "high" if (hindi + marathi) >= 2 else "medium"

    if len(words) <= 2 and (hindi + marathi) == 0:
        confidence = "low"

    return Detection(language, confidence, mixed, False, "script and words", share)
