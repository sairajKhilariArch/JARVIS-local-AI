import pathlib

# ---------- prefs.py ----------
p = pathlib.Path("app/ui/prefs.py")
t = p.read_text(encoding="utf-8")

old = '''    "computer_control": None,
    "screen_capture": None,
    "confirm_destructive": None,
}'''
new = '''    "computer_control": None,
    "screen_capture": None,
    "confirm_destructive": None,
    # Floating HUD (see app/ui/hud_window.py).
    "hud_enabled": True,
    "hud_always_on_top": True,
    "hud_shortcut": "Ctrl+Shift+H",
    "hud_launch_on_start": False,
    "hud_position": None,
    "hud_size": None,
    "hud_transparency": 95,
    "hud_show_activity": True,
    "hud_voice": True,
    "hud_screen_permission": False,
    "hud_collapsed": False,
}'''
assert old in t
t = t.replace(old, new, 1)

old = '''        for key in ("animations", "sidebar", "right_panel", "wake_word"):
            if not isinstance(self.values.get(key), bool):
                self.values[key] = DEFAULTS[key]'''
new = '''        for key in ("animations", "sidebar", "right_panel", "wake_word",
                    "hud_enabled", "hud_always_on_top", "hud_launch_on_start",
                    "hud_show_activity", "hud_voice",
                    "hud_screen_permission", "hud_collapsed"):
            if not isinstance(self.values.get(key), bool):
                self.values[key] = DEFAULTS[key]

        # HUD shortcut must be usable text; bad value falls back.
        shortcut = self.values.get("hud_shortcut")
        if not isinstance(shortcut, str) or not shortcut.strip():
            self.values["hud_shortcut"] = DEFAULTS["hud_shortcut"]
        else:
            self.values["hud_shortcut"] = shortcut.strip()

        transparency = self.values.get("hud_transparency")
        if (not isinstance(transparency, (int, float))
                or isinstance(transparency, bool)):
            self.values["hud_transparency"] = DEFAULTS["hud_transparency"]
        else:
            self.values["hud_transparency"] = max(
                40, min(100, int(transparency))
            )

        for key in ("hud_position", "hud_size"):
            value = self.values.get(key)
            if value is not None:
                ok = (
                    isinstance(value, (list, tuple))
                    and len(value) == 2
                    and all(isinstance(v, int) and not isinstance(v, bool)
                            for v in value)
                )
                if not ok:
                    self.values[key] = None'''
assert old in t
t = t.replace(old, new, 1)
p.write_text(t, encoding="utf-8")
print("prefs hud keys added")
