"""Find the applications installed on this device.

The agent runs when JARVIS starts. It scans the operating system for
installed programs and keeps the found list up to date, so a program
installed later is found without editing any list by hand.
"""

import threading

from agents.base import Agent
from computer_control.app_directory import (
    discovered_applications,
    scan_installed_applications,
)


class AppDiscoveryAgent(Agent):
    """Search the device for installed applications."""

    name = "app_discovery"
    description = (
        "Searches the device for installed applications and keeps the "
        "found list up to date."
    )

    # Alternate names, so callers can use either spelling.
    APP_DISCOVERY = "app_discovery"
    APPLICATION_DISCOVERY = "application_discovery"

    def __init__(self, manager=None, on_complete=None):
        self.manager = manager
        self.on_complete = on_complete
        self._lock = threading.Lock()
        self.applications = []
        self._thread = None
        self._stop = threading.Event()
        self._running = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        """Start the background scan. Safe to call more than once."""
        if self._running:
            return
        self._running = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="jarvis-app-discovery",
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        """Ask the worker to finish and exit."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._running = False

    @property
    def running(self):
        return self._running

    # ------------------------------------------------------------------
    # work
    # ------------------------------------------------------------------

    def _run(self):
        # Scan once at startup, then refresh from time to time.
        while not self._stop.is_set():
            try:
                entries = discovered_applications()
                with self._lock:
                    self.applications = list(entries)
            except Exception:
                pass
            self._stop.wait(300)

    def refresh(self):
        """Read the installed apps again now."""
        try:
            entries = discovered_applications()
            with self._lock:
                self.applications = list(entries)
        except Exception:
            pass
        return list(self.applications)

    def scan(self):
        """A short summary of the installed list."""
        try:
            return scan_installed_applications()
        except Exception:
            return {"count": 0, "names": []}

    def list_applications(self):
        """The application objects found so far."""
        with self._lock:
            return list(self.applications)

    def handle(self, text):
        """Reply to a discovery request, or None for other sentences."""
        return None


# Alternate names.
ApplicationDiscoveryAgent = AppDiscoveryAgent
AppDiscovery = AppDiscoveryAgent
ApplicationDiscovery = AppDiscoveryAgent
