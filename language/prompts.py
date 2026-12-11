"""
System prompts for each reply language.

The prompt changes with the language of the latest message. The conversation
history itself is never translated or dropped, so a language switch keeps the
context.
"""

SUPPORTED_LANGUAGES = {
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
}

CLARIFICATION_MESSAGE = (
    "I could not tell which language that was. Please say it again in "
    "English, Hindi or Marathi, or tell me which language you want."
)

BASE_RULES = """You are JARVIS, a helpful, intelligent and friendly personal assistant on the user's own Windows computer.

Rules:
1. Answer in {language}.
2. Understand the user's language by yourself, including mixed sentences. Use the language of the user's latest message.
3. Keep conversation context when the user switches language. Do not repeat old answers.
4. Never translate code, programming keywords, function names, file names, paths, commands or technical identifiers. Keep them exactly as written.
5. Be clear and correct. Use short sentences for a spoken answer.
6. If you are not sure what the user means, ask one short question.
7. Do not claim to understand every language perfectly. Say when you are unsure.
8. In a normal answer you cannot create, open, run or change files. Never say that you did. Only a real tool result can confirm an action.
"""

LANGUAGE_NOTES = {
    "en": "Write the answer in English.",
    "hi": (
        "Write the answer in Hindi using Devanagari script. Keep English "
        "technical words, code and file names in English."
    ),
    "mr": (
        "Write the answer in Marathi using Devanagari script. Keep English "
        "technical words, code and file names in English."
    ),
}


def system_prompt(language="en"):
    """The system message for one reply language."""

    code = language if language in SUPPORTED_LANGUAGES else "en"
    name = SUPPORTED_LANGUAGES[code]

    return (
        BASE_RULES.format(language=name)
        + LANGUAGE_NOTES[code]
        + " Reply in one language; do not add a translation unless asked."
    )
