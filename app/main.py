"""
JARVIS desktop application.

This is the one primary entry point for text and voice:

    python -m app.main

Both inputs use the same JARVIS assistant, the same conversation and the same
tool executor. The diagnostic modes still work on their own:

    python -m app.text_ui          (text only)
    python -m app.voice_assistant  (wake word and voice only)
"""

import sys


def check_dependencies():
    """Warn when a required control library is missing.

    The desktop window still starts without it, but mouse, keyboard and
    screen tools cannot work. That usually means the app was started with a
    different Python than the one that installed the requirements.
    """

    try:
        import pyautogui  # noqa: F401
    except ImportError:
        print(
            "WARNING: PyAutoGUI is not installed for this Python. "
            "JARVIS cannot control the mouse or keyboard.\n"
            "Activate the project virtual environment (.venv) and run:\n"
            "    .venv/Scripts/python.exe -m app.main\n"
            "or install the requirements with pip install -r requirements.txt."
        )


def main():
    from app.crash_log import install as install_crash_log

    install_crash_log()

    try:
        from PySide6.QtWidgets import QApplication

        from app.ui.qt_window import QtJarvisWindow
    except ImportError:
        print(
            "I cannot start the JARVIS window: PySide6 is not installed.\n"
            "Install the desktop GUI with:\n"
            "    .venv/Scripts/python.exe -m pip install -r requirements.txt\n"
            "or run the text mode with: python -m app.text_ui"
        )
        return 1

    application = QApplication.instance() or QApplication([])
    application.setApplicationName("JARVIS")
    application.setOrganizationName("JARVIS")

    # Import pyautogui only after QApplication. On Windows, pyautogui ->
    # mouseinfo calls SetProcessDPIAware(), which makes Qt log a harmless
    # "Access is denied" DPI warning when QApplication tries to initialize.
    check_dependencies()

    window = QtJarvisWindow()
    hud = getattr(window, "hud", None)
    if hud is not None and hud.isVisible():
        # "Open HUD on start" chose the HUD. Keep the main window hidden.
        hud.raise_()
        hud.activateWindow()
    else:
        window.show()
        window.raise_()
        window.activateWindow()

    try:
        return application.exec()
    except KeyboardInterrupt:
        return 0
    finally:
        if not window._closed:
            window.close()


if __name__ == "__main__":
    sys.exit(main())
