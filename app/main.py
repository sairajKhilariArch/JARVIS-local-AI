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
    check_dependencies()

    try:
        import tkinter as tk
    except ImportError:
        print("I cannot start the window: Tkinter is not available.")
        print("Use the text mode instead: python -m app.text_ui")
        return 1

    try:
        root = tk.Tk()
    except Exception as error:
        print(f"I cannot start the JARVIS window: {error}")
        print("Use the text mode instead: python -m app.text_ui")
        return 1

    from app.ui.window import JarvisWindow

    window = JarvisWindow(root)

    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        if not window._closed:
            window.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
