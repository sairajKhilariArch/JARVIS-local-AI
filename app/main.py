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


def main():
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
