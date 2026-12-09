"""
Windows application-window control through the Win32 API.

This is the only module that asks Windows about windows, so another
platform can be added later by writing one WindowBackend subclass.

No extra packages are used: ctypes ships with Python, and psutil (already
required by the voice pipeline) supplies process names.
"""

import ctypes
import os
import platform

from config.settings import Settings


# ShowWindow commands.
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9

# Posted to an application so it can close itself; it never kills a process.
WM_CLOSE = 0x0010

# Window styles used to skip invisible helper windows.
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000

# Shell and text-input windows that are not application windows.
SKIPPED_TITLES = frozenset((
    "program manager",
    "windows input experience",
    "default ime",
    "msctfime ui",
    "microsoft text input application",
))

_USER32 = None


class WindowError(Exception):
    """A window could not be found, or Windows refused the request."""


class WindowInfo:
    """One open window."""

    def __init__(
        self,
        handle,
        title,
        process_name="",
        process_id=0,
        minimized=False,
        maximized=False,
    ):
        self.handle = int(handle)
        self.title = str(title)
        self.process_name = str(process_name or "")
        self.process_id = int(process_id or 0)
        self.minimized = bool(minimized)
        self.maximized = bool(maximized)

    def label(self):
        """'title (chrome.exe)', or just the title when it is unknown."""

        if self.process_name:
            return f"{self.title} ({self.process_name})"

        return self.title

    def __repr__(self):
        return (
            f"WindowInfo(handle={self.handle}, title={self.title!r}, "
            f"process_name={self.process_name!r})"
        )


class WindowBackend:
    """The small interface every window backend must provide."""

    def list_windows(self):
        """All ordinary application windows, as WindowInfo objects."""

        raise NotImplementedError

    def foreground(self):
        """The window in front, or None when it is unknown."""

        return None

    def focus(self, window):
        raise NotImplementedError

    def minimize(self, window):
        raise NotImplementedError

    def maximize(self, window):
        raise NotImplementedError

    def restore(self, window):
        raise NotImplementedError

    def close(self, window):
        raise NotImplementedError


class UnsupportedWindowBackend(WindowBackend):
    """Fallback for platforms that are not implemented yet."""

    MESSAGE = "Window management is only available on Windows for now."

    def list_windows(self):
        raise WindowError(self.MESSAGE)

    def focus(self, window):
        raise WindowError(self.MESSAGE)

    def minimize(self, window):
        raise WindowError(self.MESSAGE)

    def maximize(self, window):
        raise WindowError(self.MESSAGE)

    def restore(self, window):
        raise WindowError(self.MESSAGE)

    def close(self, window):
        raise WindowError(self.MESSAGE)


def _user32():
    """Win32 functions with fixed argument types, loaded once."""

    global _USER32

    if _USER32 is None:

        user32 = ctypes.windll.user32

        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindow.argtypes = [ctypes.c_void_p]
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsZoomed.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int,
        ]
        user32.GetWindowThreadProcessId.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
        ]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.PostMessageW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
        ]

        _USER32 = user32

    return _USER32


class WindowsWindowBackend(WindowBackend):
    """Real windows on Windows 11, through user32."""

    def __init__(self):

        # Process names never change while JARVIS runs, so look them up once.
        self._process_names = {}

    # ------------------------------------------------------------------
    # reading windows
    # ------------------------------------------------------------------

    def list_windows(self):

        windows = []
        own_pid = os.getpid()
        handles = []
        user32 = _user32()

        enum_proc = ctypes.WINFUNCTYPE(
            ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p
        )

        def callback(hwnd, _lparam):
            handles.append(hwnd)
            return True

        user32.EnumWindows(enum_proc(callback), 0)

        for hwnd in handles:

            if not hwnd or not user32.IsWindowVisible(hwnd):
                continue

            title = self._title(hwnd)

            if not title or title.lower() in SKIPPED_TITLES:
                continue

            if hwnd == 0:
                continue

            if self._is_helper_window(hwnd):
                continue

            process_id = self._process_id(hwnd)

            if process_id == own_pid:
                continue

            process_name = self._process_name(process_id)

            if process_name.lower() in self._ignored_processes():
                continue

            windows.append(
                WindowInfo(
                    handle=hwnd,
                    title=title,
                    process_name=process_name,
                    process_id=process_id,
                    minimized=bool(user32.IsIconic(hwnd)),
                    maximized=bool(user32.IsZoomed(hwnd)),
                )
            )

        return windows

    def foreground(self):
        """The window in front, or None."""

        hwnd = _user32().GetForegroundWindow()

        if not hwnd:
            return None

        process_id = self._process_id(hwnd)
        user32 = _user32()

        return WindowInfo(
            handle=hwnd,
            title=self._title(hwnd),
            process_name=self._process_name(process_id),
            process_id=process_id,
            minimized=bool(user32.IsIconic(hwnd)),
            maximized=bool(user32.IsZoomed(hwnd)),
        )

    @staticmethod
    def _title(hwnd):

        user32 = _user32()
        length = user32.GetWindowTextLengthW(hwnd)

        if length <= 0:
            return ""

        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)

        return buffer.value.strip()

    @staticmethod
    def _process_id(hwnd):

        user32 = _user32()
        process_id = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))

        return int(process_id.value)

    @staticmethod
    def _is_helper_window(hwnd):
        """True for tool windows that are not normal application windows."""

        user32 = _user32()
        get_long = getattr(
            user32, "GetWindowLongPtrW", user32.GetWindowLongW
        )
        style = get_long(hwnd, GWL_EXSTYLE) or 0

        return bool(style & WS_EX_TOOLWINDOW) and not bool(
            style & WS_EX_APPWINDOW
        )

    def _process_name(self, process_id):

        if process_id in self._process_names:
            return self._process_names[process_id]

        name = ""

        try:
            import psutil

            name = psutil.Process(process_id).name()
        except Exception:
            # Access denied or the process ended: the title still works.
            name = ""

        self._process_names[process_id] = name

        return name

    @staticmethod
    def _ignored_processes():

        return {
            str(name).strip().lower()
            for name in getattr(
                Settings, "WINDOW_IGNORED_PROCESSES", ()
            )
        }

    # ------------------------------------------------------------------
    # changing windows
    # ------------------------------------------------------------------

    @staticmethod
    def _require(window):

        if not isinstance(window, WindowInfo):
            raise WindowError("I do not know which window you mean.")

        if not _user32().IsWindow(window.handle):
            raise WindowError(f"'{window.title}' is no longer open.")

    def focus(self, window):

        self._require(window)
        user32 = _user32()

        if user32.IsIconic(window.handle):
            user32.ShowWindow(window.handle, SW_RESTORE)

        if user32.SetForegroundWindow(window.handle):
            return

        # Windows only lets the foreground application give away focus.
        # Minimising and restoring first makes this work in practice.
        user32.ShowWindow(window.handle, SW_MINIMIZE)
        user32.ShowWindow(window.handle, SW_RESTORE)

        if not user32.SetForegroundWindow(window.handle):
            raise WindowError(
                "Windows would not let me switch to that window."
            )

    def minimize(self, window):

        self._require(window)
        _user32().ShowWindow(window.handle, SW_MINIMIZE)

    def maximize(self, window):

        self._require(window)
        _user32().ShowWindow(window.handle, SW_MAXIMIZE)

    def restore(self, window):

        self._require(window)
        _user32().ShowWindow(window.handle, SW_RESTORE)

    def close(self, window):
        """Ask the application to close, exactly like its X button.

        This only posts a close request; the application decides whether to
        exit, so JARVIS never terminates a process itself.
        """

        self._require(window)

        if not _user32().PostMessageW(window.handle, WM_CLOSE, 0, 0):
            raise WindowError(
                f"Windows would not let me close '{window.title}'."
            )


def create_backend():
    """The window backend for this operating system."""

    if platform.system() == "Windows":
        return WindowsWindowBackend()

    return UnsupportedWindowBackend()
