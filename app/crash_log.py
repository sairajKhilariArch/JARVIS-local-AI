"""Crash and memory evidence for JARVIS.

The log is written before the window starts. Native crashes (for example a
segfault in an audio or model library) go to a separate file. Python and
thread exceptions go to the normal log. A small watchdog writes the memory
level and dumps all thread stacks when the UI stops sending a heartbeat.
"""

import atexit
import faulthandler
import logging
import logging.handlers
import sys
import threading
import time
from pathlib import Path

try:
    import psutil
except Exception:  # pragma: no cover - optional on a broken install
    psutil = None


LOG_DIR = None
LOG_PATH = None
NATIVE_LOG_PATH = None
LOCK = threading.Lock()
_last_heartbeat = 0.0
_heartbeat_seen = False
_stalled = False
_stop = threading.Event()
_installed = False
_logger = None
_native_file = None


def _memory_line():
    if psutil is None:
        return ""
    try:
        memory = psutil.virtual_memory()
        process = psutil.Process()
        rss = process.memory_info().rss
        return (
            f"ram_available={memory.available / 1024**3:.2f}GB "
            f"ram_total={memory.total / 1024**3:.2f}GB "
            f"ram_used={memory.percent:.0f}% "
            f"process_rss={rss / 1024**3:.2f}GB"
        )
    except Exception:
        return ""


def _write_native_stacks(reason):
    if _native_file is None:
        return
    try:
        with LOCK:
            _native_file.write(f"\n--- {reason} ---\n")
            _native_file.flush()
            faulthandler.dump_traceback(
                file=_native_file, all_threads=True
            )
            _native_file.flush()
    except Exception:
        pass


def heartbeat():
    """The UI calls this from its event loop."""
    global _last_heartbeat, _heartbeat_seen, _stalled
    _last_heartbeat = time.monotonic()
    _heartbeat_seen = True
    _stalled = False


def _watchdog(interval=5.0):
    global _stalled
    last_memory_log = 0.0

    while not _stop.wait(interval):
        now = time.monotonic()

        if _heartbeat_seen and now - _last_heartbeat > 15.0:
            if not _stalled:
                _stalled = True
                if _logger is not None:
                    _logger.warning(
                        "UI heartbeat stopped for %.1f seconds. %s",
                        now - _last_heartbeat,
                        _memory_line(),
                    )
                _write_native_stacks("UI heartbeat stalled")
        elif _stalled:
            _stalled = False
            if _logger is not None:
                _logger.info("UI heartbeat returned. %s", _memory_line())

        if now - last_memory_log >= 60.0:
            last_memory_log = now
            line = _memory_line()
            if line and _logger is not None:
                _logger.info("memory %s", line)


def _python_exception(exc_type, value, traceback):
    if _logger is not None:
        _logger.critical(
            "Unhandled Python exception",
            exc_info=(exc_type, value, traceback),
        )
    sys.__excepthook__(exc_type, value, traceback)


def _thread_exception(args):
    if _logger is not None:
        _logger.critical(
            "Unhandled thread exception in %s",
            getattr(args.thread, "name", "thread"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
    threading.__excepthook__(args)


def _unraisable_exception(args):
    if _logger is not None:
        _logger.error(
            "Unraisable exception in %s: %s",
            getattr(args, "object", "object"),
            args.exc_value,
        )


def install(path=None):
    """Install the logs once. Returns the normal log path."""
    global LOG_DIR, LOG_PATH, NATIVE_LOG_PATH, _installed, _logger, _native_file

    if _installed:
        return LOG_PATH

    LOG_DIR = Path(path).parent if path else (
        Path(__file__).resolve().parent.parent / "logs"
    )
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_PATH = Path(path) if path else LOG_DIR / "jarvis.log"
    NATIVE_LOG_PATH = LOG_DIR / "jarvis-native.log"

    logger = logging.getLogger("jarvis.crash")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        handler = logging.handlers.RotatingFileHandler(
            LOG_PATH,
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        logger.addHandler(handler)

    _logger = logger
    _native_file = open(NATIVE_LOG_PATH, "a", encoding="utf-8", buffering=1)
    faulthandler.enable(file=_native_file, all_threads=True)

    sys.excepthook = _python_exception
    threading.excepthook = _thread_exception
    sys.unraisablehook = _unraisable_exception

    _installed = True
    logger.info("JARVIS started. %s", _memory_line())
    logger.info("Python %s on %s", sys.version.split()[0], sys.platform)

    thread = threading.Thread(
        target=_watchdog,
        name="jarvis-crash-watchdog",
        daemon=True,
    )
    thread.start()

    atexit.register(_shutdown)
    return LOG_PATH


def _shutdown():
    global _native_file
    if _logger is not None:
        _logger.info("JARVIS process exit. %s", _memory_line())
    _stop.set()
    try:
        faulthandler.disable()
    except Exception:
        pass
    if _native_file is not None:
        try:
            _native_file.close()
        except Exception:
            pass
        _native_file = None
