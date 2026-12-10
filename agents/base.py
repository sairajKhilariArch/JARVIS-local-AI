"""Base class for JARVIS agents."""


class Agent:
    """A named capability JARVIS can run.

    Subclasses decide whether work is inline or on a background thread. The
    base class is intentionally small so a new agent only needs a name, a
    description, and whatever execute method it requires.
    """

    name = "agent"
    description = ""

    def start(self):
        """Start any background work. No-op by default."""

    def stop(self):
        """Stop any background work. No-op by default."""

    @property
    def running(self):
        """True while the agent has a worker running."""

        return False