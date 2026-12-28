"""Provider selection, FreeLLMAPI discovery and honest connection checks.

JARVIS keeps LM Studio as the default provider. FreeLLMAPI is a separate
provider whose base URL is discovered from an explicit setting, the documented
FreeLLMAPI desktop config file, a controlled probe of documented defaults, or
an explicit manual override. The API key is read from the OS credential store
(or the ``FREELLMAPI_API_KEY`` environment variable) and is never logged.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

from app import secure_store
from config.settings import Settings

LMSTUDIO = "lmstudio"
FREELLMAPI = "freellmapi"
PROVIDERS = (LMSTUDIO, FREELLMAPI)
PROVIDER_LABELS = {LMSTUDIO: "LM Studio", FREELLMAPI: "FreeLLMAPI"}
PROVIDER_ENV_NAMES = {
    LMSTUDIO: "LM_STUDIO_BASE_URL",
    FREELLMAPI: "FREELLMAPI_BASE_URL",
}

DEFAULT_DESKTOP_PORT = 31415
DEFAULT_SELF_HOSTED_PORT = 3001
DEFAULT_DESKTOP_URL = f"http://127.0.0.1:{DEFAULT_DESKTOP_PORT}/v1"
DEFAULT_SELF_HOSTED_URL = f"http://127.0.0.1:{DEFAULT_SELF_HOSTED_PORT}/v1"
FREELMAPI_CONFIG_DIR_ENV = "FREELLMAPI_CONFIG_DIR"
FREELMAPI_API_KEY_ENV = "FREELLMAPI_API_KEY"

# Endpoint paths relative to the detected origin's /v1 base. The same server
# origin and port are used for every operation.
OPENAI_PATHS = {
    "models": "models",
    "chat_completions": "chat/completions",
    "responses": "responses",
    "embeddings": "embeddings",
}
ANTHROPIC_MESSAGES_PATH = "messages"

# Status values shown by the interface.
CONNECTED = "connected"
CONNECTING = "connecting"
DISCONNECTED = "disconnected"
AUTH_FAILED = "auth_failed"
SERVICE_UNAVAILABLE = "service_unavailable"
MODEL_UNAVAILABLE = "model_unavailable"

STATUS_LABELS = {
    CONNECTED: "Connected",
    CONNECTING: "Connecting…",
    DISCONNECTED: "Disconnected",
    AUTH_FAILED: "Authentication failed",
    SERVICE_UNAVAILABLE: "Service unavailable",
    MODEL_UNAVAILABLE: "Model unavailable",
}


def normalize_provider(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("freellmapi", "free-llm-api", "free_llm_api", "freellm"):
        return FREELLMAPI
    return LMSTUDIO


# ---------------------------------------------------------------------------
# URL handling
# ---------------------------------------------------------------------------

def normalize_base_url(raw: Any) -> str:
    """Return a clean OpenAI-compatible base URL ending at the API root.

    An origin such as ``http://127.0.0.1:31415`` becomes ``.../v1``. A URL that
    already ends in ``/v1`` stays unchanged, so ``/v1`` is never appended twice.
    Other gateway paths are preserved; query strings, fragments and user-info
    are refused because credentials belong in the Authorization header.
    """
    value = str(raw or "").strip()
    if not value:
        return ""
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("The base URL must start with http:// or https:// and include a host.")
    if parsed.username or parsed.password:
        raise ValueError("A base URL cannot contain a user name or password.")
    if parsed.query or parsed.fragment:
        raise ValueError("A base URL cannot contain a query string or fragment.")
    if any(char.isspace() or ord(char) < 32 for char in parsed.netloc):
        raise ValueError("The base URL cannot contain spaces or control characters.")
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("The base URL has an invalid port.") from error
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("The base URL port must be between 1 and 65535.")
    path = (parsed.path or "").rstrip("/")
    if not path:
        path = "/v1"
    while path.endswith("/v1/v1"):
        path = path[:-3]
    if not path.endswith("/v1") and "/v1/" not in path:
        # A bare origin was handled above. A custom prefix is kept as typed,
        # because some self-hosted gateways mount the API under a prefix.
        pass
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def endpoint_url(base_url: Any, path: str) -> str:
    base = normalize_base_url(base_url)
    if not base:
        raise ValueError("The provider base URL is not configured.")
    return f"{base}/{str(path).lstrip('/')}"


def openai_chat_url(base_url: Any) -> str:
    return endpoint_url(base_url, OPENAI_PATHS["chat_completions"])


def openai_responses_url(base_url: Any) -> str:
    return endpoint_url(base_url, OPENAI_PATHS["responses"])


def openai_embeddings_url(base_url: Any) -> str:
    return endpoint_url(base_url, OPENAI_PATHS["embeddings"])


def anthropic_messages_url(base_url: Any) -> str:
    return endpoint_url(base_url, ANTHROPIC_MESSAGES_PATH)


def host_and_port(base_url: Any) -> tuple[str, int, str]:
    """(host, port, origin) for display and diagnostics."""
    try:
        parsed = urllib.parse.urlsplit(normalize_base_url(base_url))
    except ValueError:
        return "", 0, ""
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    origin = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
    return host, int(port), origin


# ---------------------------------------------------------------------------
# FreeLLMAPI desktop config discovery
# ---------------------------------------------------------------------------

def desktop_config_dirs(
    environ: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> list[Path]:
    """Candidate data folders for the FreeLLMAPI desktop app on any OS.

    Verified schema of ``config.json`` (FreeLLMAPI desktop ``config.ts``):
    it holds optional ``port`` (number), ``theme``, ``locale``, ``lanAccess``
    and window/preference fields. No API key lives in this file.
    """
    env = os.environ if environ is None else environ
    if home is None:
        raw_home = env.get("HOME") or env.get("USERPROFILE") or str(Path.home())
        home = Path(raw_home)
    dirs: list[Path] = []
    override = str(env.get(FREELMAPI_CONFIG_DIR_ENV, "") or "").strip()
    if override:
        dirs.append(Path(override))

    appdata = str(env.get("APPDATA", "") or "").strip()
    if appdata:
        dirs.append(Path(appdata) / "FreeLLMAPI")

    localappdata = str(env.get("LOCALAPPDATA", "") or "").strip()
    if localappdata:
        packages = Path(localappdata) / "Packages"
        try:
            entries = sorted(packages.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            entries = []
        for entry in entries:
            if "freellmapi" not in entry.name.lower():
                continue
            dirs.append(
                entry / "LocalCache" / "Roaming" / "FreeLLMAPI"
            )

    dirs.append(home / "Library" / "Application Support" / "FreeLLMAPI")
    dirs.append(home / ".config" / "FreeLLMAPI")

    unique: list[Path] = []
    seen: set[str] = set()
    for directory in dirs:
        key = str(directory).lower()
        if key not in seen:
            seen.add(key)
            unique.append(directory)
    return unique


def desktop_config_info(
    environ: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Read the first usable desktop ``config.json`` and return its port."""
    for directory in desktop_config_dirs(environ, home):
        config_path = directory / "config.json"
        if not config_path.is_file():
            continue
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        raw_port = data.get("port")
        port = DEFAULT_DESKTOP_PORT
        if isinstance(raw_port, int) and not isinstance(raw_port, bool):
            if 1 <= raw_port <= 65535:
                port = raw_port
        return {
            "port": port,
            "path": str(config_path),
            "lan_access": bool(data.get("lanAccess", False)),
        }
    return None


def default_candidates(environ: Optional[Mapping[str, str]] = None) -> list[tuple[str, str]]:
    """Documented defaults only. No arbitrary port scanning happens here."""
    env = os.environ if environ is None else environ
    platform_default = (
        DEFAULT_SELF_HOSTED_URL
        if sys.platform.startswith("linux") and not env.get("APPDATA")
        else DEFAULT_DESKTOP_URL
    )
    other = (
        DEFAULT_DESKTOP_URL
        if platform_default == DEFAULT_SELF_HOSTED_URL
        else DEFAULT_SELF_HOSTED_URL
    )
    return [(platform_default, "default"), (other, "default")]


@dataclass(frozen=True)
class DiscoveryCandidate:
    url: str
    source: str  # configured | desktop_config | default
    host: str = "127.0.0.1"
    port: int = 0


def discovery_candidates(
    manual_url: str = "",
    environ: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> list[DiscoveryCandidate]:
    """Candidates in documented priority order.

    1. Explicit configured base URL (manual setting or FREELLMAPI_BASE_URL).
    2. FreeLLMAPI desktop config.json port.
    3. Documented installation defaults (desktop 31415, self-hosted 3001).
    Runtime probing of these candidates happens in ``discover_freellmapi``.
    """
    env = os.environ if environ is None else environ
    explicit = str(manual_url or "").strip() or str(
        getattr(Settings, "FREELLMAPI_BASE_URL", "")
        or env.get("FREELLMAPI_BASE_URL", "")
        or ""
    ).strip()
    candidates: list[DiscoveryCandidate] = []
    seen: set[str] = set()

    def add(url: str, source: str, port: Optional[int] = None) -> None:
        clean = normalize_base_url(url)
        if not clean or clean in seen:
            return
        seen.add(clean)
        host, detected_port, _origin = host_and_port(clean)
        candidates.append(
            DiscoveryCandidate(
                url=clean,
                source=source,
                host=host or "127.0.0.1",
                port=int(port or detected_port),
            )
        )

    if explicit:
        add(explicit, "configured")
        return candidates

    info = desktop_config_info(env, home)
    if info is not None:
        add(f"http://127.0.0.1:{info['port']}/v1", "desktop_config", info["port"])

    for url, source in default_candidates(env):
        add(url, source)
    return candidates


# ---------------------------------------------------------------------------
# Credential helpers
# ---------------------------------------------------------------------------

def get_freellmapi_api_key() -> str:
    """Return the stored key, or the environment key. Never logs the value."""
    try:
        stored = secure_store.load_secret(
            secure_store.FREELMAPI_SERVICE,
            secure_store.FREELMAPI_ACCOUNT,
        )
    except secure_store.CredentialStoreError:
        stored = None
    if stored and stored.strip():
        return stored.strip()
    env_value = os.environ.get(FREELMAPI_API_KEY_ENV, "").strip()
    return env_value


def freellmapi_key_status() -> dict[str, Any]:
    """Configured/source facts for the UI. Never includes the key itself."""
    error = ""
    stored: Optional[str] = None
    try:
        stored = secure_store.load_secret(
            secure_store.FREELMAPI_SERVICE,
            secure_store.FREELMAPI_ACCOUNT,
        )
    except secure_store.CredentialStoreError as exc:
        error = str(exc)
    if stored and stored.strip():
        return {
            "configured": True,
            "source": "credential_store",
            "label": "Configured in the OS credential store",
            "error": "",
        }
    env_value = os.environ.get(FREELMAPI_API_KEY_ENV, "").strip()
    if env_value:
        return {
            "configured": True,
            "source": "environment",
            "label": f"Configured by {FREELMAPI_API_KEY_ENV}",
            "error": "",
        }
    return {
        "configured": False,
        "source": "none",
        "label": "Not configured",
        "error": error,
    }


def save_freellmapi_api_key(value: str) -> None:
    key = str(value or "").strip()
    if not key:
        raise ValueError("Paste the FreeLLMAPI unified API key first.")
    if len(key) > 4096:
        raise ValueError("The FreeLLMAPI API key is too long.")
    if any(ord(char) < 32 or ord(char) == 127 for char in key):
        raise ValueError("The FreeLLMAPI API key contains control characters.")
    secure_store.save_secret(
        secure_store.FREELMAPI_SERVICE,
        secure_store.FREELMAPI_ACCOUNT,
        key,
    )


def delete_freellmapi_api_key() -> None:
    secure_store.delete_secret(
        secure_store.FREELMAPI_SERVICE,
        secure_store.FREELMAPI_ACCOUNT,
    )


# ---------------------------------------------------------------------------
# Connection state and active provider
# ---------------------------------------------------------------------------

def resolve_freellmapi_base_url(
    manual_url: str = "",
    environ: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> tuple[str, str]:
    """Resolve without network access. Returns (base_url, source)."""
    env = os.environ if environ is None else environ
    explicit = str(manual_url or "").strip() or str(
        getattr(Settings, "FREELLMAPI_BASE_URL", "") or ""
    ).strip() or str(env.get("FREELLMAPI_BASE_URL", "") or "").strip()
    if explicit:
        return normalize_base_url(explicit), "configured"
    info = desktop_config_info(env, home)
    if info is not None:
        return f"http://127.0.0.1:{info['port']}/v1", "desktop_config"
    defaults = default_candidates(env)
    return defaults[0][0], "default"


@dataclass
class ProviderConnection:
    provider: str
    label: str
    base_url: str
    model: str
    api_key: str = ""
    timeout: float = 180.0
    base_url_source: str = ""
    key_source: str = ""

    def __repr__(self) -> str:  # Do not leak the key in logs or debug output.
        return (
            f"ProviderConnection(provider={self.provider!r}, label={self.label!r}, "
            f"base_url={self.base_url!r}, model={self.model!r}, "
            f"api_key={'***' if self.api_key else ''!r}, timeout={self.timeout!r})"
        )


def active_connection() -> ProviderConnection:
    """The provider every LLM request should use right now."""
    provider = normalize_provider(getattr(Settings, "LLM_PROVIDER", LMSTUDIO))
    if provider == FREELLMAPI:
        manual = str(getattr(Settings, "FREELLMAPI_ACTIVE_BASE_URL", "") or "").strip()
        source = "configured" if manual else ""
        base_url = manual
        if not base_url:
            try:
                base_url, source = resolve_freellmapi_base_url()
            except ValueError:
                base_url = ""
                source = "invalid"
        else:
            try:
                base_url = normalize_base_url(base_url)
            except ValueError:
                base_url = ""
                source = "invalid"
        model = str(getattr(Settings, "FREELLMAPI_MODEL", "") or "auto").strip() or "auto"
        key = get_freellmapi_api_key()
        key_source = "environment" if (
            key and not _stored_key_present()
        ) else ("credential_store" if key else "none")
        return ProviderConnection(
            provider=FREELLMAPI,
            label=PROVIDER_LABELS[FREELLMAPI],
            base_url=base_url,
            model=model,
            api_key=key,
            timeout=float(getattr(Settings, "LLM_TIMEOUT", 180) or 180),
            base_url_source=source,
            key_source=key_source,
        )
    base_url = str(getattr(Settings, "LM_STUDIO_BASE_URL", "") or "").strip()
    try:
        base_url = normalize_base_url(base_url)
    except ValueError:
        base_url = str(getattr(Settings, "LM_STUDIO_BASE_URL", "") or "").rstrip("/")
    model = str(getattr(Settings, "LLM_MODEL", "") or "").strip()
    return ProviderConnection(
        provider=LMSTUDIO,
        label=PROVIDER_LABELS[LMSTUDIO],
        base_url=base_url,
        model=model,
        api_key="",
        timeout=float(getattr(Settings, "LLM_TIMEOUT", 180) or 180),
        base_url_source="configured",
        key_source="not_required",
    )


def _stored_key_present() -> bool:
    try:
        return bool(
            secure_store.load_secret(
                secure_store.FREELMAPI_SERVICE,
                secure_store.FREELMAPI_ACCOUNT,
            )
        )
    except secure_store.CredentialStoreError:
        return False


def apply_preferences(prefs) -> ProviderConnection:
    """Apply persisted provider/model/URL choices to the runtime Settings."""
    provider = normalize_provider(prefs.get("llm_provider"))
    Settings.LLM_PROVIDER = provider
    if provider == FREELLMAPI:
        model = prefs.get("freellmapi_model")
        if not isinstance(model, str) or not model.strip():
            model = str(getattr(Settings, "FREELLMAPI_MODEL", "") or "auto")
        model = model.strip() or "auto"
        Settings.FREELLMAPI_MODEL = model
        Settings.LLM_MODEL = model
        manual = prefs.get("freellmapi_base_url")
        manual = manual.strip() if isinstance(manual, str) else ""
        try:
            base, source = resolve_freellmapi_base_url(manual)
        except ValueError:
            base, source = "", "invalid"
        Settings.FREELLMAPI_BASE_URL_SOURCE = source
        Settings.FREELLMAPI_ACTIVE_BASE_URL = base
    else:
        model = prefs.get("model")
        if not isinstance(model, str) or not model.strip():
            model = str(
                getattr(Settings, "LM_STUDIO_MODEL", "")
                or getattr(Settings, "LLM_MODEL", "")
                or ""
            )
        Settings.LLM_MODEL = model.strip()
        Settings.FREELLMAPI_ACTIVE_BASE_URL = ""
    return active_connection()


def set_provider(prefs, provider: str) -> ProviderConnection:
    chosen = normalize_provider(provider)
    prefs.set("llm_provider", chosen)
    return apply_preferences(prefs)


def save_selected_model(prefs, provider: str, model: str) -> None:
    chosen = normalize_provider(provider)
    value = str(model or "").strip()
    if chosen == FREELLMAPI:
        value = value or "auto"
        prefs.set("freellmapi_model", value)
        Settings.FREELLMAPI_MODEL = value
        if normalize_provider(getattr(Settings, "LLM_PROVIDER", LMSTUDIO)) == FREELLMAPI:
            Settings.LLM_MODEL = value
    else:
        prefs.set("model", value)
        Settings.LM_STUDIO_MODEL = value
        if normalize_provider(getattr(Settings, "LLM_PROVIDER", LMSTUDIO)) == LMSTUDIO:
            Settings.LLM_MODEL = value


# ---------------------------------------------------------------------------
# Probing helpers
# ---------------------------------------------------------------------------

@dataclass
class ProviderProbe:
    provider: str = FREELLMAPI
    base_url: str = ""
    state: str = DISCONNECTED
    message: str = ""
    stage: str = ""
    reachable: bool = False
    authenticated: bool = False
    models: list[str] = field(default_factory=list)
    loaded_models: list[str] = field(default_factory=list)
    selected_model: str = "auto"
    model_available: bool = False
    inference_ok: bool = False
    http_status: int = 0
    host: str = ""
    port: int = 0
    api_key_configured: bool = False
    candidates: list[dict[str, Any]] = field(default_factory=list)
    multiple_candidates: bool = False
    base_url_source: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status_label"] = STATUS_LABELS.get(self.state, self.state)
        return data


def _safe_text(text: Any, secret: str = "") -> str:
    value = " ".join(str(text or "").split())
    if secret:
        value = value.replace(secret, "[redacted]")
    if len(value) > 400:
        value = value[:397].rstrip() + "..."
    return value


def _parse_error_body(raw: bytes) -> str:
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return raw.decode("utf-8", errors="replace")[:300]
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("code") or ""
            if message:
                return str(message)
        if isinstance(error, str) and error:
            return error
        message = data.get("message")
        if message:
            return str(message)
    return ""


def _http_json(
    url: str,
    *,
    api_key: str = "",
    timeout: float = 3.0,
    method: str = "GET",
    payload: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """One HTTP call. Returns status/body/error without ever exposing the key."""
    headers = {"Accept": "application/json"}
    data: Optional[bytes] = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200) or 200)
            raw = response.read()
            try:
                body = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                body = None
            return {"status": status, "body": body, "raw": raw, "error": "", "kind": "response"}
    except urllib.error.HTTPError as error:
        try:
            raw = error.read()
        except Exception:
            raw = b""
        try:
            body = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            body = None
        detail = _safe_text(_parse_error_body(raw), api_key)
        return {
            "status": int(error.code or 0),
            "body": body,
            "raw": raw,
            "error": detail,
            "kind": "http",
        }
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as error:
        reason = getattr(error, "reason", error)
        return {
            "status": 0,
            "body": None,
            "raw": b"",
            "error": _safe_text(reason, api_key),
            "kind": "connection",
        }


def _model_ids_from_payload(payload: Any) -> Optional[list[str]]:
    if not isinstance(payload, dict):
        return None
    rows = payload.get("data")
    if not isinstance(rows, list):
        return None
    ids: list[str] = []
    for row in rows:
        model_id = None
        if isinstance(row, dict):
            model_id = row.get("id") or row.get("model")
        elif isinstance(row, str):
            model_id = row
        if model_id is None:
            continue
        text = str(model_id).strip()
        if text and text not in ids:
            ids.append(text)
    return ids


def _models_request(base_url: str, api_key: str, timeout: float) -> dict[str, Any]:
    url = endpoint_url(base_url, OPENAI_PATHS["models"])
    return _http_json(url, api_key=api_key, timeout=timeout)


def _model_is_available(model: str, models: list[str]) -> bool:
    chosen = str(model or "").strip() or "auto"
    if chosen in models:
        return True
    if chosen == "auto" or chosen.startswith("auto:"):
        return bool(models)
    return False


def _finish_model_check(probe: ProviderProbe) -> ProviderProbe:
    if probe.state != CONNECTED:
        return probe
    chosen = probe.selected_model or "auto"
    probe.model_available = _model_is_available(chosen, probe.models)
    if not probe.model_available:
        probe.state = MODEL_UNAVAILABLE
        if not probe.models:
            probe.message = (
                "FreeLLMAPI is connected, but it lists no available models. "
                "Add a provider key in FreeLLMAPI and refresh."
            )
        else:
            probe.message = (
                f"Model '{chosen}' is not available from FreeLLMAPI. "
                "Refresh models and choose a listed model or 'auto'."
            )
        probe.stage = "models"
    return probe


def _basic_freellmapi_probe(
    base_url: str,
    api_key: str,
    model: str,
    timeout: float,
) -> ProviderProbe:
    probe = ProviderProbe(
        provider=FREELLMAPI,
        base_url=base_url,
        selected_model=str(model or "auto").strip() or "auto",
        api_key_configured=bool(api_key),
        state=SERVICE_UNAVAILABLE,
        stage="connection",
    )
    host, port, origin = host_and_port(base_url)
    probe.host = host
    probe.port = port
    if not base_url:
        probe.state = DISCONNECTED
        probe.message = (
            "FreeLLMAPI base URL is not configured. Set it in Settings > AI."
        )
        probe.stage = "configuration"
        return probe
    if not origin:
        probe.state = DISCONNECTED
        probe.message = "FreeLLMAPI base URL is invalid."
        probe.stage = "configuration"
        return probe
    response = _models_request(base_url, api_key, timeout)
    probe.http_status = int(response["status"] or 0)
    if response["kind"] == "connection":
        probe.state = SERVICE_UNAVAILABLE
        probe.reachable = False
        probe.message = (
            f"FreeLLMAPI is not reachable at {origin}. Start FreeLLMAPI, "
            "then refresh the connection. No other ports were scanned."
        )
        probe.stage = "connection"
        return probe
    probe.reachable = True
    status = probe.http_status
    if status in (401, 403):
        probe.authenticated = False
        probe.state = AUTH_FAILED
        if not api_key:
            probe.message = (
                "FreeLLMAPI is reachable, but no API key is configured. "
                "Add the unified API key in Settings > AI."
            )
        else:
            probe.message = (
                "FreeLLMAPI authentication failed. Check the unified API key."
            )
        probe.stage = "authentication"
        return probe
    if status != 200:
        detail = response.get("error") or ""
        probe.state = SERVICE_UNAVAILABLE
        probe.message = (
            f"FreeLLMAPI answered with HTTP {status}. "
            + (detail if detail else "Check the service log.")
        ).strip()
        probe.stage = "models"
        return probe
    models = _model_ids_from_payload(response["body"])
    if models is None:
        probe.state = SERVICE_UNAVAILABLE
        probe.authenticated = True
        probe.message = "FreeLLMAPI answered, but not with a model list."
        probe.stage = "models"
        return probe
    probe.models = models
    probe.authenticated = True
    probe.state = CONNECTED
    probe.stage = "models"
    probe.message = "FreeLLMAPI is reachable and the API key was accepted."
    return _finish_model_check(probe)


def _lmstudio_probe() -> ProviderProbe:
    # Keep the exact LM Studio status wording used by existing JARVIS code.
    from app.model_commands import LMStudioStatus, adopt_loaded_model

    try:
        models, loaded, error = LMStudioStatus().details()
    except Exception as exc:  # Defensive: a broken probe must not crash the UI.
        models, loaded, error = [], None, str(exc)

    if not error and isinstance(loaded, list):
        try:
            adopt_loaded_model(loaded)
        except Exception:
            pass

    connection = active_connection()
    model = connection.model

    if error:
        return ProviderProbe(
            provider=LMSTUDIO,
            base_url=connection.base_url,
            state=SERVICE_UNAVAILABLE,
            message=error,
            stage="connection",
            selected_model=model,
            host=host_and_port(connection.base_url)[0],
            port=host_and_port(connection.base_url)[1],
            base_url_source="configured",
        )

    loaded_ids = loaded if isinstance(loaded, list) else []

    if not models:
        return ProviderProbe(
            provider=LMSTUDIO,
            base_url=connection.base_url,
            state=MODEL_UNAVAILABLE,
            message="LM Studio is reachable, but it lists no models. Load a model or choose one in Settings > AI.",
            stage="models",
            reachable=True,
            loaded_models=loaded_ids,
            selected_model=model,
            host=host_and_port(connection.base_url)[0],
            port=host_and_port(connection.base_url)[1],
            base_url_source="configured",
        )

    available = _model_is_available(model, models) if model else False

    return ProviderProbe(
        provider=LMSTUDIO,
        base_url=connection.base_url,
        state=CONNECTED if available else MODEL_UNAVAILABLE,
        message=(
            "LM Studio is reachable."
            if available
            else f"The selected model '{model}' is not loaded in LM Studio."
        ),
        stage="models",
        reachable=True,
        authenticated=True,
        models=models,
        loaded_models=loaded_ids,
        selected_model=model,
        model_available=available,
        host=host_and_port(connection.base_url)[0],
        port=host_and_port(connection.base_url)[1],
        base_url_source="configured",
    )


def probe_active_provider() -> ProviderProbe:
    """Basic connectivity probe: GET /models only, no inference requests."""
    connection = active_connection()
    if connection.provider == LMSTUDIO:
        return _lmstudio_probe()
    probe = _basic_freellmapi_probe(
        connection.base_url,
        connection.api_key,
        connection.model,
        float(getattr(Settings, "FREELLMAPI_STATUS_TIMEOUT", 2) or 2),
    )
    probe.base_url_source = connection.base_url_source
    return probe


def probe_freellmapi(
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: Optional[float] = None,
) -> ProviderProbe:
    connection = active_connection()
    try:
        clean_url = normalize_base_url(base_url) if base_url is not None else connection.base_url
    except ValueError as error:
        return ProviderProbe(
            provider=FREELLMAPI,
            base_url=str(base_url or ""),
            state=DISCONNECTED,
            message=str(error),
            stage="configuration",
            selected_model=str(model or connection.model or "auto"),
            api_key_configured=bool(api_key if api_key is not None else connection.api_key),
        )
    key = connection.api_key if api_key is None else str(api_key)
    chosen = connection.model if model is None else str(model)
    chosen = chosen.strip() or "auto"
    if timeout is None:
        timeout = float(getattr(Settings, "FREELLMAPI_STATUS_TIMEOUT", 2) or 2)
    return _basic_freellmapi_probe(clean_url, key, chosen, float(timeout))


def discover_freellmapi(
    api_key: Optional[str] = None,
    explicit_url: str = "",
    model: Optional[str] = None,
    timeout: Optional[float] = None,
    environ: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> dict[str, Any]:
    """Controlled discovery over candidates. Basic GET /models only."""
    connection = active_connection()
    key = connection.api_key if api_key is None else str(api_key)
    chosen = (connection.model if model is None else str(model)).strip() or "auto"
    if timeout is None:
        timeout = float(getattr(Settings, "FREELLMAPI_STATUS_TIMEOUT", 2) or 2)
    env = os.environ if environ is None else environ
    try:
        candidates = discovery_candidates(explicit_url, env, home)
    except ValueError as error:
        return {
            "state": DISCONNECTED,
            "message": str(error),
            "selected_url": "",
            "multiple": False,
            "candidates": [],
            "probe": ProviderProbe(
                provider=FREELLMAPI,
                state=DISCONNECTED,
                message=str(error),
                stage="configuration",
                selected_model=chosen,
                api_key_configured=bool(key),
            ).to_dict(),
            "api_key_configured": bool(key),
        }
    rows: list[dict[str, Any]] = []
    responsive: list[ProviderProbe] = []
    for candidate in candidates:
        probe = _basic_freellmapi_probe(candidate.url, key, chosen, float(timeout))
        probe.base_url_source = candidate.source
        row = {
            "url": candidate.url,
            "source": candidate.source,
            "host": candidate.host or probe.host,
            "port": candidate.port or probe.port,
            "reachable": probe.reachable,
            "authenticated": probe.authenticated,
            "state": probe.state,
            "status_label": STATUS_LABELS.get(probe.state, probe.state),
            "message": probe.message,
            "models": probe.models,
            "api_key_configured": probe.api_key_configured,
        }
        rows.append(row)
        if probe.reachable:
            responsive.append(probe)

    explicit = bool(explicit_url.strip()) or any(
        candidate.source == "configured" for candidate in candidates
    )
    if explicit:
        selected_url = candidates[0].url if candidates else ""
        probe = _basic_freellmapi_probe(selected_url, key, chosen, float(timeout))
        probe.base_url_source = "configured"
        # Refresh the row from the probe result (same candidate).
        if rows:
            rows[0]["reachable"] = probe.reachable
            rows[0]["authenticated"] = probe.authenticated
            rows[0]["state"] = probe.state
            rows[0]["status_label"] = STATUS_LABELS.get(probe.state, probe.state)
            rows[0]["message"] = probe.message
            rows[0]["models"] = probe.models
        multiple = False
    elif len(responsive) == 1:
        selected_url = responsive[0].base_url
        probe = responsive[0]
        multiple = False
    elif len(responsive) > 1:
        selected_url = ""
        multiple = True
        probe = ProviderProbe(
            provider=FREELLMAPI,
            selected_model=chosen,
            api_key_configured=bool(key),
            state=DISCONNECTED,
            message=(
                "More than one FreeLLMAPI service responded. Choose the service "
                "you want to use."
            ),
            stage="discovery",
        )
    else:
        multiple = False
        preferred = candidates[0] if candidates else None
        selected_url = preferred.url if preferred else ""
        if preferred and not explicit:
            probe = _basic_freellmapi_probe(preferred.url, key, chosen, float(timeout))
            probe.base_url_source = preferred.source
        elif explicit and candidates:
            probe = _basic_freellmapi_probe(candidates[0].url, key, chosen, float(timeout))
            probe.base_url_source = "configured"
        else:
            probe = ProviderProbe(
                provider=FREELLMAPI,
                selected_model=chosen,
                api_key_configured=bool(key),
                state=DISCONNECTED,
                message="No FreeLLMAPI candidates were found.",
                stage="discovery",
            )
    result = probe.to_dict()
    result.update(
        {
            "selected_url": selected_url,
            "multiple": multiple,
            "candidates": rows,
            "api_key_configured": bool(key),
            "models": probe.models,
        }
    )
    return result


def _inference_request(
    base_url: str,
    api_key: str,
    model: str,
    timeout: float,
) -> dict[str, Any]:
    url = endpoint_url(base_url, OPENAI_PATHS["chat_completions"])
    payload = {
        "model": str(model or "auto").strip() or "auto",
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "max_tokens": 1,
        "temperature": 0,
        "stream": False,
    }
    return _http_json(
        url,
        api_key=api_key,
        timeout=timeout,
        method="POST",
        payload=payload,
    )


def test_freellmapi_connection(
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: Optional[float] = None,
    inference_timeout: Optional[float] = None,
) -> ProviderProbe:
    """Full layered check: reachability, auth, models, then one tiny inference.

    Only the explicit Test connection action calls this. Basic status and
    discovery use GET /models and never send an inference request.
    """
    probe = probe_freellmapi(base_url, model, api_key, timeout)
    probe.inference_ok = False
    if probe.state in (AUTH_FAILED, DISCONNECTED, SERVICE_UNAVAILABLE):
        return probe
    if probe.state == MODEL_UNAVAILABLE:
        return probe
    if not probe.authenticated or probe.http_status != 200:
        return probe
    chosen = probe.selected_model or "auto"
    connection = active_connection()
    key = connection.api_key if api_key is None else str(api_key)
    if inference_timeout is None:
        inference_timeout = float(
            getattr(Settings, "FREELLMAPI_TEST_TIMEOUT", 30) or 30
        )
    response = _inference_request(
        probe.base_url, key, chosen, float(inference_timeout)
    )
    probe.stage = "inference"
    status = int(response["status"] or 0)
    if response["kind"] == "connection":
        probe.state = SERVICE_UNAVAILABLE
        probe.inference_ok = False
        probe.message = (
            "FreeLLMAPI answered the model list, but the minimal inference "
            f"request did not finish: {response['error']}"
        )
        return probe
    probe.http_status = status
    if status in (401, 403):
        probe.state = AUTH_FAILED
        probe.authenticated = False
        probe.message = (
            "FreeLLMAPI authentication failed during the inference request. "
            "Check the unified API key."
        )
        return probe
    detail = _safe_text(response.get("error") or "", key)
    lowered = detail.lower()
    if status == 404 or (
        status in (400, 422)
        and ("model" in lowered and any(
            word in lowered
            for word in ("not found", "not available", "unknown", "does not exist", "invalid")
        ))
    ):
        probe.state = MODEL_UNAVAILABLE
        probe.model_available = False
        probe.message = (
            f"The model '{chosen}' was rejected during the inference request. "
            "Refresh models and choose a listed model or 'auto'."
        )
        return probe
    if status != 200:
        probe.state = SERVICE_UNAVAILABLE
        probe.message = (
            "FreeLLMAPI was reachable and the API key worked, but the minimal "
            f"inference request failed with HTTP {status}"
            + (f": {detail}" if detail else ".")
        )
        return probe
    body = response.get("body")
    choices = body.get("choices") if isinstance(body, dict) else None
    message = choices[0].get("message") if isinstance(choices, list) and choices else None
    if not isinstance(choices, list) or not choices or not isinstance(message, dict):
        probe.state = SERVICE_UNAVAILABLE
        probe.message = (
            "FreeLLMAPI accepted the inference request, but the answer did "
            "not contain a chat completion."
        )
        return probe
    probe.inference_ok = True
    probe.state = CONNECTED
    probe.message = (
        "Connected. The server is reachable, the API key was accepted, the "
        "model list was read, and a minimal inference request succeeded."
    )
    return probe


def test_active_provider_connection() -> ProviderProbe:
    """Explicit Test connection action for the selected provider."""
    connection = active_connection()
    if connection.provider == LMSTUDIO:
        probe = _lmstudio_probe()
        if probe.state != CONNECTED:
            return probe
        # Minimal inference check for LM Studio too, without touching any
        # model or quota if the basic probe already failed.
        url = endpoint_url(probe.base_url, OPENAI_PATHS["chat_completions"])
        payload = {
            "model": connection.model,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": 1,
            "temperature": 0,
            "stream": False,
        }
        response = _http_json(
            url,
            timeout=float(getattr(Settings, "FREELLMAPI_TEST_TIMEOUT", 30) or 30),
            method="POST",
            payload=payload,
        )
        probe.stage = "inference"
        if response["kind"] == "connection" or response["status"] != 200:
            probe.state = SERVICE_UNAVAILABLE
            probe.message = (
                "LM Studio answered the model list, but the minimal inference "
                "request failed"
                + (f": {response['error'] or 'HTTP ' + str(response['status'])}" if response["error"] or response["status"] else ".")
            )
            return probe
        choices = (
            response["body"].get("choices")
            if isinstance(response["body"], dict)
            else None
        )
        if not isinstance(choices, list) or not choices:
            probe.state = SERVICE_UNAVAILABLE
            probe.message = "LM Studio answered, but not with a chat completion."
            return probe
        probe.inference_ok = True
        probe.message = (
            "Connected. LM Studio is reachable, the model is listed, and a "
            "minimal inference request succeeded."
        )
        return probe
    return test_freellmapi_connection(connection.base_url, connection.model, connection.api_key)
