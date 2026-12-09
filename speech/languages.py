"""
Language table and text helpers for multilingual speech recognition.

The Whisper model does the recognising; this module only says which
languages JARVIS accepts, how they are named, and how a result is judged.
Keeping it free of audio code makes it easy to test.
"""


# Language code -> spoken name.
SUPPORTED_LANGUAGES = {
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
}

# Extra names a user or another module may use.
ALIASES = {
    "english": "en",
    "eng": "en",
    "en-us": "en",
    "en-gb": "en",
    "en-in": "en",
    "hindi": "hi",
    "हिंदी": "hi",
    "हिन्दी": "hi",
    "hin": "hi",
    "hi-in": "hi",
    "marathi": "mr",
    "मराठी": "mr",
    "mar": "mr",
    "mr-in": "mr",
}

AUTO_WORDS = frozenset((
    "", "auto", "automatic", "detect", "detected", "none", "unknown",
))


def is_auto(value):
    """True when the value means 'let the model decide'."""

    if value is None:
        return True

    return str(value).strip().lower() in AUTO_WORDS


def resolve_language(value):
    """
    A language code from a code, an English name, or a local script name.

    Returns None for 'auto' and for a code we do not know, so the caller can
    tell the two apart with is_auto().
    """

    if is_auto(value):
        return None

    cleaned = str(value).strip().lower().split("-")[0]

    if cleaned in SUPPORTED_LANGUAGES:
        return cleaned

    return ALIASES.get(str(value).strip().lower()) or ALIASES.get(cleaned)


def language_name(code):
    """'hi' -> 'Hindi'; an unknown code is returned unchanged."""

    if not code:
        return "Unknown"

    return SUPPORTED_LANGUAGES.get(str(code).lower(), str(code))


def is_supported(code):
    return str(code or "").lower() in SUPPORTED_LANGUAGES


def supported_languages():
    """A spoken-style list, for example 'English, Hindi and Marathi'."""

    names = list(SUPPORTED_LANGUAGES.values())

    if len(names) <= 1:
        return "".join(names)

    return ", ".join(names[:-1]) + " and " + names[-1]


def normalise_spaces(text):
    return " ".join(str(text or "").split())


def collapse_repeats(text, max_phrase=4):
    """
    Remove words or short phrases that the model repeated next to each other.

    'the the the weather' -> 'the weather'.  'very very good' also becomes
    'very good'; the model repeats far more often than a person does.
    """

    words = str(text or "").split()

    if len(words) < 2:
        return normalise_spaces(text)

    # Repeat until nothing changes, so "the the the" also becomes "the".
    for _pass in range(6):
        before = list(words)

        for size in range(max_phrase, 0, -1):
            result = []
            index = 0

            while index < len(words):
                first = words[index:index + size]
                second = words[index + size:index + size * 2]

                if len(first) == size and first == second:
                    result.extend(first)
                    index += size * 2
                else:
                    result.append(words[index])
                    index += 1

            words = result

        if words == before:
            break

    return " ".join(words)


def confidence_label(
    avg_logprob,
    no_speech_prob,
    min_logprob=-1.0,
    max_no_speech=0.6,
):
    """'high', 'medium', 'low' or 'unknown' for one transcription."""

    if isinstance(no_speech_prob, (int, float)) and no_speech_prob >= max_no_speech:
        return "low"

    if not isinstance(avg_logprob, (int, float)):
        return "unknown"

    if avg_logprob <= min_logprob:
        return "low"

    if avg_logprob <= -0.5:
        return "medium"

    return "high"


def build_result(
    text,
    language=None,
    probability=None,
    avg_logprob=None,
    no_speech_prob=None,
    confidence="unknown",
    fallback_language="en",
    segment_count=0,
):
    """The dictionary JARVIS returns for one recording."""

    known_language = language or fallback_language
    supported = is_supported(known_language)

    warning = ""

    if not str(text or "").strip():
        warning = "I did not hear any clear speech."
    elif confidence == "low":
        warning = (
            "The speech was unclear, so this may be wrong. "
            "Please repeat it."
        )
    elif not supported:
        warning = (
            f"{language_name(known_language)} is not one of my languages "
            f"yet. I support {supported_languages()}."
        )

    return {
        "text": str(text or ""),
        "language": str(known_language).lower(),
        "language_name": language_name(known_language),
        "language_probability": probability,
        "language_known": bool(language),
        "supported": supported,
        "confidence": confidence,
        "low_confidence": confidence == "low",
        "segment_count": segment_count,
        "warning": warning,
    }
