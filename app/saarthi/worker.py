"""Background worker for Saarthi connection checks.

Uses JARVIS's existing daemon-thread + queue event pattern. It imports no Qt
modules and never touches widgets. Results are posted as safe dictionaries to
the shared event queue consumed by the UI poll loop.
"""

import queue
import threading
from typing import Optional

from app.saarthi.client import (
    ConnectionStatus,
    SaarthiClient,
    SaarthiError,
    redact_token,
)
from app.saarthi.config import SaarthiConfig


class SaarthiConnectionWorker:
    """Single background polling worker. No overlapping health checks."""

    def __init__(
        self,
        config: SaarthiConfig,
        events: Optional[queue.Queue] = None,
        client: Optional[SaarthiClient] = None,
        event_type: str = "saarthi_status",
    ):
        if not isinstance(config, SaarthiConfig):
            raise TypeError("A SaarthiConfig instance is required.")
        self.config = config
        self.events = events if events is not None else queue.Queue()
        self.event_type = event_type
        self.client = client if client is not None else SaarthiClient(config)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._checking = False
        self._running = False
        self._thread = None
        self._last_status = None
        self._closed = False

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def polling(self) -> bool:
        with self._lock:
            return self._checking

    def start(self) -> bool:
        if not self.config.enabled:
            return False
        with self._lock:
            if self._running or self._closed:
                return False
            self._running = True
            self._stop.clear()
            self._wake.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="saarthi-connection",
                daemon=True,
            )
            thread = self._thread
        thread.start()
        return True

    def request_check(self) -> bool:
        """Wake the worker for a new check if it is not already checking."""

        with self._lock:
            if not self._running or self._checking or self._closed:
                return False
        self._wake.set()
        return True

    def last_status(self):
        with self._lock:
            return self._last_status

    def stop(self, timeout: float = 2.0) -> bool:
        with self._lock:
            self._closed = True
            self._stop.set()
            self._wake.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        stopped = thread is None or not thread.is_alive()
        if stopped:
            try:
                self.client.close()
            except Exception:
                pass
        with self._lock:
            if stopped:
                self._running = False
                self._checking = False
                self._thread = None
        return stopped

    def _safe_error_status(self, error) -> ConnectionStatus:
        if isinstance(error, SaarthiError):
            status = ConnectionStatus.from_error(error)
            return ConnectionStatus(
                reachable=status.reachable,
                authenticated=status.authenticated,
                error_category=status.error_category,
                error_message=redact_token(
                    status.error_message or "", self.config.host_token
                ),
                retry_after=status.retry_after,
                status_code=status.status_code,
            )
        return ConnectionStatus(
            error_category="invalid_response",
            error_message="Saarthi connection check could not complete.",
        )

    def _perform_check(self) -> ConnectionStatus:
        try:
            status = self.client.check_connection()
        except Exception as error:
            status = self._safe_error_status(error)
        if not isinstance(status, ConnectionStatus):
            status = ConnectionStatus(
                error_category="invalid_response",
                error_message="Saarthi connection check returned an invalid status.",
            )
        return status

    def _run(self):
        interval = self.config.poll_interval
        try:
            while not self._stop.is_set():
                self._wake.clear()
                with self._lock:
                    if self._stop.is_set():
                        break
                    self._checking = True
                try:
                    status = self._perform_check()
                finally:
                    with self._lock:
                        self._checking = False
                if self._stop.is_set():
                    break
                status_dict = status.to_dict()
                safe_dict = _redact_status_dict(status_dict, self.config.host_token)
                with self._lock:
                    self._last_status = safe_dict
                try:
                    self.events.put({"type": self.event_type, "status": safe_dict})
                except Exception:
                    pass
                self._wake.wait(interval)
        finally:
            try:
                self.client.close()
            except Exception:
                pass
            with self._lock:
                self._running = False
                self._checking = False
                self._thread = None


def _redact_status_dict(status: dict, token: str) -> dict:
    """Defensively redact token text from every string value."""

    cleaned = {}
    for key, value in status.items():
        if isinstance(value, str):
            cleaned[key] = redact_token(value, token)
        elif isinstance(value, dict):
            cleaned[key] = _redact_status_dict(value, token)
        else:
            cleaned[key] = value
    return cleaned
