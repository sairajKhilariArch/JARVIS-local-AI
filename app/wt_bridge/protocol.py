"""Strict request validation and safe text helpers for the WTJSE bridge.

The rules match the proposed WTJSE -> JARVIS local bridge contract v1 in the
WT repository. Unknown fields are rejected. Nothing here performs network,
storage or Saarthi operations.
"""

import re
from urllib.parse import urlsplit


PROTOCOL_VERSION = 1
MAX_BODY_BYTES = 256 * 1024
MAX_MESSAGE_CHARS = 4000
MAX_TOPIC_CHARS = 2000
MAX_TASK_CHARS = 5000
MAX_REPLY_CHARS = 16000
MAX_PAGE_TITLE_CHARS = 300
MAX_URL_CHARS = 2048
MAX_SELECTION_CHARS = 2000
MAX_PAGE_TEXT_CHARS = 8000
MAX_RESEARCH_SOURCES = 3
CLIENT_VERSION_MAX_CHARS = 32

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CHAT_KEYS = ("protocolVersion", "conversationId", "message", "context", "client")
RESEARCH_KEYS = ("protocolVersion", "conversationId", "topic", "sources", "client")
HANDOFF_KEYS = ("protocolVersion", "handoffId", "task", "client")
CONTEXT_KEYS = ("pageTitle", "url", "selectionText", "pageText")
CLIENT_KEYS = ("name", "version")


class BridgeRequestError(ValueError):
    """Safe request validation error. The message is shown in a 400 reply."""


def sanitize_multiline(value) -> str:
    """Normalize newlines, remove unsafe controls and trim text."""

    if not isinstance(value, str):
        return ""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS.sub(" ", text)
    return text.strip()


def sanitize_reply(value, limit: int = MAX_REPLY_CHARS) -> str:
    """Return bounded plain text for a JARVIS reply."""

    text = sanitize_multiline(value)
    if len(text) > limit:
        text = text[:limit].rstrip()
    return text


def is_valid_id(value) -> bool:
    return isinstance(value, str) and bool(ID_PATTERN.fullmatch(value))


def _is_record(value) -> bool:
    return isinstance(value, dict)


def _has_exact_keys(value, keys) -> bool:
    return (
        isinstance(value, dict)
        and len(value) == len(keys)
        and all(key in value for key in keys)
    )


def _validate_client(value) -> bool:
    if not _has_exact_keys(value, CLIENT_KEYS):
        return False
    if value.get("name") != "WTJSE":
        return False
    version = value.get("version")
    if not isinstance(version, str) or not version:
        return False
    if len(version) > CLIENT_VERSION_MAX_CHARS:
        return False
    return all(0x21 <= ord(char) <= 0x7E for char in version)


def _valid_http_url(value) -> bool:
    if not isinstance(value, str) or not value or len(value) > MAX_URL_CHARS:
        return False
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if parts.fragment:
        return False
    return True


def _validate_context(value) -> bool:
    if not _has_exact_keys(value, CONTEXT_KEYS):
        return False
    title = value.get("pageTitle")
    if not isinstance(title, str) or len(title) > MAX_PAGE_TITLE_CHARS:
        return False
    if not _valid_http_url(value.get("url")):
        return False
    selection = value.get("selectionText")
    if selection is not None:
        if not isinstance(selection, str) or len(selection) > MAX_SELECTION_CHARS:
            return False
    page_text = value.get("pageText")
    if page_text is not None:
        if not isinstance(page_text, str) or len(page_text) > MAX_PAGE_TEXT_CHARS:
            return False
    return True


def _require_object(body, keys, label):
    if not _has_exact_keys(body, keys):
        raise BridgeRequestError(f"Invalid {label} request.")
    if body.get("protocolVersion") != PROTOCOL_VERSION:
        raise BridgeRequestError("Unsupported protocol version.")


def validate_chat_request(body) -> dict:
    _require_object(body, CHAT_KEYS, "chat")
    conversation_id = body.get("conversationId")
    if not is_valid_id(conversation_id):
        raise BridgeRequestError("Invalid conversation id.")
    message = sanitize_multiline(body.get("message"))
    if not message:
        raise BridgeRequestError("Enter a message for JARVIS.")
    if len(message) > MAX_MESSAGE_CHARS:
        raise BridgeRequestError("The message is too long.")
    context = body.get("context")
    if context is not None and not _validate_context(context):
        raise BridgeRequestError("Invalid page context.")
    if not _validate_client(body.get("client")):
        raise BridgeRequestError("Invalid client metadata.")
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "conversationId": conversation_id,
        "message": message,
        "context": dict(context) if context is not None else None,
        "client": dict(body["client"]),
    }


def validate_research_request(body) -> dict:
    _require_object(body, RESEARCH_KEYS, "research")
    conversation_id = body.get("conversationId")
    if not is_valid_id(conversation_id):
        raise BridgeRequestError("Invalid conversation id.")
    topic = sanitize_multiline(body.get("topic"))
    if not topic:
        raise BridgeRequestError("Enter a research topic.")
    if len(topic) > MAX_TOPIC_CHARS:
        raise BridgeRequestError("The research topic is too long.")
    sources = body.get("sources")
    if not isinstance(sources, list):
        raise BridgeRequestError("Invalid research sources.")
    if not 1 <= len(sources) <= MAX_RESEARCH_SOURCES:
        raise BridgeRequestError("Research needs 1 to 3 sources.")
    if any(not _validate_context(source) for source in sources):
        raise BridgeRequestError("Invalid research source.")
    if not _validate_client(body.get("client")):
        raise BridgeRequestError("Invalid client metadata.")
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "conversationId": conversation_id,
        "topic": topic,
        "sources": [dict(source) for source in sources],
        "client": dict(body["client"]),
    }


def validate_handoff_request(body) -> dict:
    _require_object(body, HANDOFF_KEYS, "handoff")
    handoff_id = body.get("handoffId")
    if not is_valid_id(handoff_id):
        raise BridgeRequestError("Invalid handoff id.")
    task = sanitize_multiline(body.get("task"))
    if not task:
        raise BridgeRequestError("Enter a development task.")
    if len(task) > MAX_TASK_CHARS:
        raise BridgeRequestError("The development task is too long.")
    if not _validate_client(body.get("client")):
        raise BridgeRequestError("Invalid client metadata.")
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "handoffId": handoff_id,
        "task": task,
        "client": dict(body["client"]),
    }
