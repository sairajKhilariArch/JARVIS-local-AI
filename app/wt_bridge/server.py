"""Loopback-only HTTP server for the WTJSE local bridge.

Uses Python's standard library ThreadingHTTPServer. It binds only to
127.0.0.1, requires the bearer token from ``WTJSE_BRIDGE_TOKEN`` and keeps
request bodies and tokens out of logs. It has no CORS wildcard and no remote
listening mode.
"""

import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from app.wt_bridge.config import (
    BridgeConfig,
    BridgeConfigError,
    LOOPBACK_HOST,
)
from app.wt_bridge.protocol import (
    BridgeRequestError,
    MAX_BODY_BYTES,
    validate_chat_request,
    validate_handoff_request,
    validate_research_request,
)
from app.wt_bridge.service import BridgeError, BridgeService


HEALTH_PATH = "/api/wt/v1/health"
CHAT_PATH = "/api/wt/v1/chat"
RESEARCH_PATH = "/api/wt/v1/research"
HANDOFF_PATH = "/api/wt/v1/saarthi-handoff"
POST_PATHS = frozenset({CHAT_PATH, RESEARCH_PATH, HANDOFF_PATH})


class BridgeServerError(RuntimeError):
    """The bridge could not start or stop. Never contains the token."""


class _PayloadTooLarge(ValueError):
    pass


class _BridgeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, service, token, logger):
        self.service = service
        self.token = token
        self.logger = logger
        super().__init__(address, _BridgeHandler)


class _BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "JARVIS-WTJSE-Bridge/1"
    sys_version = ""

    def log_message(self, format, *args):  # noqa: A002
        """Suppress default access logs so paths/headers never reach stderr."""

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.close_connection = True

    def _send_error(self, status, code, message, extra_headers=None):
        self._send_json(
            status,
            {"error": {"code": str(code), "message": str(message)[:300]}},
            extra_headers=extra_headers,
        )

    def _authorized(self) -> bool:
        authorization = self.headers.get("Authorization")
        expected = f"Bearer {self.server.token}".encode("ascii")
        if not isinstance(authorization, str):
            return False
        provided = authorization.encode("utf-8", errors="replace")
        if len(provided) != len(expected):
            return False
        return hmac.compare_digest(provided, expected)

    def _path(self) -> str:
        parsed = urlsplit(self.path)
        if parsed.query or parsed.fragment:
            raise BridgeRequestError("Query strings are not supported.")
        return parsed.path

    def _require_json_type(self):
        content_type = str(self.headers.get("Content-Type") or "")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            raise _UnsupportedMediaType()

    def _read_json(self):
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise BridgeRequestError("Content-Length is required.")
        try:
            length = int(str(raw_length).strip())
        except ValueError:
            raise BridgeRequestError("Content-Length is invalid.") from None
        if length < 0:
            raise BridgeRequestError("Content-Length is invalid.")
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            raise _PayloadTooLarge()
        data = self.rfile.read(length)
        if len(data) != length:
            raise BridgeRequestError("The request body is incomplete.")
        try:
            body = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise BridgeRequestError("Body is not valid JSON.") from None
        if not isinstance(body, dict):
            raise BridgeRequestError("Body must be a JSON object.")
        return body

    def _log(self, status, path):
        try:
            self.server.logger.info(
                "[WTJSE bridge] %s %s -> %s",
                self.command,
                path,
                status,
            )
        except Exception:
            pass

    def _handle_failure(self, error, path):
        if isinstance(error, _UnsupportedMediaType):
            self._send_error(415, "unsupported_media_type", "Use application/json.")
            self._log(415, path)
            return
        if isinstance(error, _PayloadTooLarge):
            self._send_error(413, "payload_too_large", "Request body is too large.")
            self._log(413, path)
            return
        if isinstance(error, BridgeRequestError):
            self._send_error(400, "invalid_request", str(error))
            self._log(400, path)
            return
        if isinstance(error, BridgeError):
            self._send_error(error.status, error.code, error.message)
            self._log(error.status, path)
            return
        try:
            self.server.logger.warning(
                "[WTJSE bridge] internal error: %s",
                type(error).__name__,
            )
        except Exception:
            pass
        self._send_error(500, "internal_error", "JARVIS could not complete the request.")
        self._log(500, path)

    def do_GET(self):
        if not self._authorized():
            self._send_error(401, "authentication_failed", "Missing or invalid bearer token.")
            self._log(401, "/")
            return
        path = "/"
        try:
            path = self._path()
            if path == HEALTH_PATH:
                payload = self.server.service.health()
                self._send_json(200, payload)
                self._log(200, path)
                return
            if path in POST_PATHS:
                self._send_error(
                    405,
                    "method_not_allowed",
                    "Use POST.",
                    extra_headers={"Allow": "POST"},
                )
                self._log(405, path)
                return
            self._send_error(404, "not_found", "Unknown bridge endpoint.")
            self._log(404, path)
        except Exception as error:
            self._handle_failure(error, path)

    def do_POST(self):
        if not self._authorized():
            self._send_error(401, "authentication_failed", "Missing or invalid bearer token.")
            self._log(401, "/")
            return
        path = "/"
        try:
            path = self._path()
            if path == HEALTH_PATH:
                self._send_error(
                    405,
                    "method_not_allowed",
                    "Use GET.",
                    extra_headers={"Allow": "GET"},
                )
                self._log(405, path)
                return
            if path not in POST_PATHS:
                self._send_error(404, "not_found", "Unknown bridge endpoint.")
                self._log(404, path)
                return
            self._require_json_type()
            body = self._read_json()
            service = self.server.service
            if path == CHAT_PATH:
                checked = validate_chat_request(body)
                payload = service.chat(
                    checked["conversationId"],
                    checked["message"],
                    checked["context"],
                )
            elif path == RESEARCH_PATH:
                checked = validate_research_request(body)
                payload = service.research(
                    checked["conversationId"],
                    checked["topic"],
                    checked["sources"],
                )
            else:
                checked = validate_handoff_request(body)
                payload = service.handoff(
                    checked["handoffId"],
                    checked["task"],
                )
            self._send_json(200, payload)
            self._log(200, path)
        except Exception as error:
            self._handle_failure(error, path)

    def _method_not_allowed(self):
        self._send_error(
            405,
            "method_not_allowed",
            "Use GET or POST.",
            extra_headers={"Allow": "GET, POST"},
        )

    do_PUT = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_OPTIONS = _method_not_allowed
    do_HEAD = _method_not_allowed


class _UnsupportedMediaType(ValueError):
    pass


class BridgeServer:
    """Own the loopback HTTP server thread for one JARVIS process."""

    def __init__(self, config: BridgeConfig, service: BridgeService, logger=None):
        if not isinstance(config, BridgeConfig):
            raise TypeError("A BridgeConfig instance is required.")
        if not isinstance(service, BridgeService):
            raise TypeError("A BridgeService instance is required.")
        if not config.enabled:
            raise BridgeConfigError("The WTJSE bridge is disabled.")
        if not config.token:
            raise BridgeConfigError(
                "WTJSE_BRIDGE_TOKEN is required when the WTJSE bridge is enabled."
            )
        self.config = config
        self.service = service
        self.logger = logger or logging.getLogger("jarvis.wt_bridge")
        self._httpd = None
        self._thread = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    @property
    def url(self) -> str:
        if self._httpd is None:
            raise BridgeServerError("The WTJSE bridge is not running.")
        port = self._httpd.server_address[1]
        return f"http://{LOOPBACK_HOST}:{port}"

    def start(self) -> str:
        if self._httpd is not None:
            return self.url
        try:
            self._httpd = _BridgeHTTPServer(
                (LOOPBACK_HOST, self.config.port),
                self.service,
                self.config.token,
                self.logger,
            )
        except OSError as error:
            reason = getattr(error, "strerror", None) or "port is not available"
            raise BridgeServerError(
                f"Could not bind the WTJSE bridge to {LOOPBACK_HOST}:{self.config.port}: {reason}"
            ) from None
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="wtjse-bridge",
            daemon=True,
        )
        self._thread.start()
        try:
            self.logger.info("[WTJSE bridge] listening on %s", self.url)
        except Exception:
            pass
        return self.url

    def stop(self):
        httpd = self._httpd
        thread = self._thread
        self._httpd = None
        self._thread = None
        if httpd is None:
            return
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        try:
            self.logger.info("[WTJSE bridge] stopped")
        except Exception:
            pass
