"""Language detection and reply-language prompts for JARVIS."""

from language.detector import Detection, detect_language
from language.prompts import (
    CLARIFICATION_MESSAGE,
    SUPPORTED_LANGUAGES,
    system_prompt,
)

__all__ = [
    "CLARIFICATION_MESSAGE",
    "Detection",
    "SUPPORTED_LANGUAGES",
    "detect_language",
    "system_prompt",
]
