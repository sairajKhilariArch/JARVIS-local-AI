"""One design system for the whole Qt UI.

Components (buttons, icon buttons, cards, badges, segmented
controls, headings) plus the shared Lucide icon set and the pill
Switch. All components take their colours from the active palette
(qt_theme.py) and their sizes from design_tokens.py, so every
screen looks like part of the same application in all 12 palettes.
Existing object names (primary, ghost, iconButton, ...) are kept:
they are the component kinds, styled once in qt_theme.py.
"""
from pathlib import Path

from PySide6.QtCore import Property, QPoint, QPropertyAnimation, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QKeyEvent, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLabel,
    QLayout, QPushButton, QSizePolicy, QStyle, QStyleOptionButton,
    QStylePainter, QToolButton, QVBoxLayout, QWidget,
)

from app.ui import design_tokens as _tokens

ICON_DIR = Path(__file__).parent / "icons"
_ICON_CACHE = {}

# nav key -> icon name (Lucide names)
NAV_ICONS = {
    "home": "home",
    "chat": "message-square",
    "code": "code",
    "saarthi": "sparkles",
    "tasks": "list-checks",
    "memory": "brain",
    "tools": "wrench",
    "terminal": "terminal",
    "settings": "settings",
    "help": "help",
    "computer": "monitor",
    "files": "folder",
}

# settings page key -> icon name
PAGE_ICONS = {
    "general": "settings",
    "ai": "bot",
    "voice": "mic",
    "computer": "monitor",
    "access": "shield-check",
    "about": "info",
}


def _variant_for(colors):
    name = str(colors.get("name", ""))
    bg = str(colors.get("background", "#111827"))
    # dark themes use light line icons; light theme uses dark line icons
    if name == "Light":
        return "dark"
    try:
        r = int(bg[1:3], 16); g = int(bg[3:5], 16); b = int(bg[5:7], 16)
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        return "light" if lum < 140 else "dark"
    except Exception:
        return "light"


def icon(name, colors=None, size=18):
    """Return a QIcon for a Lucide name, tinted by theme brightness."""
    variant = _variant_for(colors or {})
    key = (name, variant, size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    path = ICON_DIR / f"{name}_{variant}.png"
    if not path.exists():
        path = ICON_DIR / f"{name}_light.png"
    pix = QPixmap(str(path))
    if not pix.isNull():
        pix = pix.scaled(QSize(size * 2, size * 2), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ic = QIcon(pix) if not pix.isNull() else QIcon()
    _ICON_CACHE[key] = ic
    return ic


def clear_icon_cache():
    _ICON_CACHE.clear()


# File-type badges for the explorer and editor tabs. They look like the
# small coloured file logos in a code editor, but they are drawn here: no
# new asset files and no external icon pack.
_FILE_NAMES = {
    "package.json": ("N", "#CB3837"),
    "package-lock.json": ("N", "#7A4B3A"),
    "requirements.txt": ("PY", "#3572A5"),
    "pyproject.toml": ("PY", "#3572A5"),
    "readme.md": ("MD", "#519ABA"),
    ".gitignore": ("G", "#F05032"),
    ".gitattributes": ("G", "#F05032"),
    "dockerfile": ("D", "#2496ED"),
    "makefile": ("M", "#6D8086"),
    "license": ("L", "#D4A72C"),
    "license.txt": ("L", "#D4A72C"),
}

_FILE_BADGES = {
    ".py": ("PY", "#3572A5"),
    ".pyw": ("PY", "#3572A5"),
    ".js": ("JS", "#EAB308"),
    ".jsx": ("JS", "#61DAFB"),
    ".mjs": ("JS", "#EAB308"),
    ".ts": ("TS", "#3178C6"),
    ".tsx": ("TS", "#3178C6"),
    ".json": ("{}", "#CBCB41"),
    ".md": ("MD", "#519ABA"),
    ".rst": ("R", "#6D8086"),
    ".html": ("<>", "#E34C26"),
    ".htm": ("<>", "#E34C26"),
    ".css": ("#", "#563D7C"),
    ".scss": ("S", "#C6538C"),
    ".txt": ("T", "#9CA3AF"),
    ".yml": ("Y", "#CB171E"),
    ".yaml": ("Y", "#CB171E"),
    ".toml": ("T", "#9C6B3C"),
    ".ini": ("I", "#6D8086"),
    ".cfg": ("C", "#6D8086"),
    ".sh": (">_", "#4EAA25"),
    ".bash": (">_", "#4EAA25"),
    ".bat": (">_", "#4EAA25"),
    ".cmd": (">_", "#4EAA25"),
    ".ps1": (">_", "#4EAA25"),
    ".png": ("IMG", "#A855F7"),
    ".jpg": ("IMG", "#A855F7"),
    ".jpeg": ("IMG", "#A855F7"),
    ".gif": ("IMG", "#A855F7"),
    ".webp": ("IMG", "#A855F7"),
    ".svg": ("<>", "#FFB13B"),
    ".ico": ("IMG", "#A855F7"),
    ".pdf": ("PDF", "#DC2626"),
    ".db": ("DB", "#0EA5E9"),
    ".sqlite": ("DB", "#0EA5E9"),
    ".sql": ("DB", "#0EA5E9"),
    ".lock": ("L", "#9CA3AF"),
    ".log": ("LOG", "#9CA3AF"),
    ".onnx": ("AI", "#22C55E"),
    ".gguf": ("AI", "#22C55E"),
    ".whl": ("WHL", "#EAB308"),
}


def file_icon(name, colors=None, size=16):
    """A small coloured badge for one file name (explorer and tabs)."""
    leaf = Path(str(name or "")).name.lower()
    badge = _FILE_NAMES.get(leaf)

    if badge is None:
        badge = _FILE_BADGES.get(Path(leaf).suffix.lower())

    if badge is None:
        suffix = Path(leaf).suffix.lower().lstrip(".")

        if not suffix:
            return icon("file", colors, size)

        badge = (suffix[:2].upper(), "#64748B")

    text, color = badge
    key = ("file-badge", text, color, size)

    if key in _ICON_CACHE:
        return _ICON_CACHE[key]

    scale = 2
    pix = QPixmap(size * scale, size * scale)
    pix.setDevicePixelRatio(scale)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    # Paint in logical pixels: the painter scales to the 2x pixmap.
    painter.drawRoundedRect(0, 0, size, size, max(2, size // 4), max(2, size // 4))
    fill = QColor(color)
    dark = fill.lightness() > 160
    painter.setPen(QColor("#111827") if dark else QColor("#FFFFFF"))
    font = QFont("Segoe UI")
    font.setBold(True)
    font.setPixelSize(max(6, int(size * (0.46 if len(text) > 2 else 0.62))))
    painter.setFont(font)
    painter.drawText(0, 0, size, size, Qt.AlignCenter, text)
    painter.end()
    result = QIcon(pix)
    _ICON_CACHE[key] = result

    return result


# --- Switch colours (kept in sync with qt_theme palette via set_theme) ---
# Defaults are the Studio dark values; set_theme() overwrites them per theme.
_TRACK_OFF = "#3A465E"      # muted dark grey, darker than panel card
_TRACK_OFF_BORDER = "#42536C"
_TRACK_ON = "#F5C842"       # yellow / theme accent
_THUMB_ON = "#FFFFFF"
_THUMB_OFF = "#E6EDF5"
_FOCUS = "#38BDF8"

# Registered track colours for every palette name. Light theme keeps a
# visible grey track on white panels.
_TRACKS = {
    "OpenCode": ("#3A465E", "#42536C", "#F5C842", "#FFFFFF", "#E6EDF5", "#38BDF8"),
    "Tokyonight": ("#1B424A", "#23525A", "#2DD4BF", "#FFFFFF", "#E6FFF9", "#22D3EE"),
    "Dracula": ("#3A3170", "#4C3F85", "#A78BFA", "#FFFFFF", "#F3EFFF", "#60A5FA"),
    "Rose Pine": ("#552A40", "#6B354E", "#FB7185", "#FFFFFF", "#FFF1F2", "#38BDF8"),
    "VS Code": ("#24365C", "#35507C", "#60A5FA", "#FFFFFF", "#D7E6F5", "#22D3EE"),
    "Everforest": ("#274C36", "#2F5C40", "#4ADE80", "#052E16", "#ECFDF5", "#2DD4BF"),
    "Alabaster": ("#EADFC6", "#D8C9A3", "#B78A12", "#FFFFFF", "#FFFFFF", "#0284C7"),
    "GitHub": ("#C4EAE2", "#9FD4CB", "#0F766E", "#FFFFFF", "#FFFFFF", "#0284C7"),
    "Catppuccin": ("#DDD0FA", "#C4B5FD", "#7C3AED", "#FFFFFF", "#FFFFFF", "#7C3AED"),
    "Sakura": ("#FBD3DC", "#F3B8C6", "#E11D48", "#FFFFFF", "#FFFFFF", "#E11D48"),
    "Vercel": ("#BFDBFE", "#93C5FD", "#2563EB", "#FFFFFF", "#FFFFFF", "#2563EB"),
    "Flexoki": ("#BBF7D0", "#86EFAC", "#16A34A", "#FFFFFF", "#FFFFFF", "#16A34A"),
}


def apply_switch_theme(colors):
    """Set the track/thumb colours from a palette dict (name-matched)."""
    global _TRACK_OFF, _TRACK_OFF_BORDER, _TRACK_ON, _THUMB_ON, _THUMB_OFF, _FOCUS
    track = _TRACKS.get(str(colors.get("name", "")))
    if track is None:
        # Old saved names (Studio dark / Midnight cyan / Electric blue / Light)
        # and any future palette: derive from the palette itself.
        try:
            from app.ui import qt_theme as _qt
            for _pal in _qt.PALETTES.values():
                if _pal.get("name") == str(colors.get("name", "")):
                    track = _TRACKS.get(_pal["name"])
                    break
        except Exception:
            track = None
    if track is None:
        track = (
            str(colors.get("border_soft", "#33445E")),
            str(colors.get("border", "#42536C")),
            str(colors.get("accent", "#F5C842")),
            str(colors.get("on_accent", "#FFFFFF")),
            "#FFFFFF",
            str(colors.get("focus", colors.get("accent", "#38BDF8"))),
        )
    (_TRACK_OFF, _TRACK_OFF_BORDER, _TRACK_ON, _THUMB_ON, _THUMB_OFF, _FOCUS) = track


def refresh_switches(root):
    """Repaint every Switch under root after a theme change."""
    widget = root if isinstance(root, QWidget) else None
    if widget is None:
        return
    for sw in widget.findChildren(Switch):
        sw.update()


_TRACK_W = _tokens.SWITCH_WIDTH
_TRACK_H = _tokens.SWITCH_HEIGHT
_THUMB_D = _tokens.SWITCH_THUMB
_THUMB_PAD = _tokens.SWITCH_PAD
_ANIM_MS = _tokens.ANIMATION_MS


class Switch(QCheckBox):
    """A pill toggle switch: grey track + left thumb off, accent track +
    right thumb on. Custom-painted so it never reads as a coloured block.
    Checked = on. Keeps the QCheckBox API (toggled/stateChanged/isChecked).
    """

    def __init__(self, text="", parent=None, colors=None):
        # Text argument is kept for API compatibility but never drawn as a
        # card/button label; the setting name lives next to the switch.
        super().__init__("", parent)
        if text:
            # Remember it as accessible name so screen readers still announce it.
            self.setAccessibleName(text)
        self.setObjectName("switch")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(_TRACK_W, _TRACK_H)
        self.setFocusPolicy(Qt.StrongFocus)
        self._thumb = 0.0  # 0 = left/off, 1 = right/on
        self._hover = False
        if colors:
            apply_switch_theme(colors)
        self._anim = QPropertyAnimation(self, b"thumbPos", self)
        self._anim.setDuration(_ANIM_MS)
        self.setChecked(False)
        self._sync_tip(False)
        self.toggled.connect(self._sync_tip)
        self.toggled.connect(self._animate)

    # -- animated thumb position (property so QPropertyAnimation can drive it)
    def _get_thumb(self):
        return self._thumb

    def _set_thumb(self, value):
        self._thumb = float(value)
        self.update()

    thumbPos = Property(float, _get_thumb, _set_thumb)

    def _sync_tip(self, on):
        # Keep any custom descriptive tip, but always show On/Off in the
        # tooltip text content used by tests; accessible name carries detail.
        self.setToolTip("On" if on else "Off")

    def state_label(self):
        return "On" if self.isChecked() else "Off"

    def _animate(self, on):
        # Snap instantly if animations are off in prefs when reachable.
        try:
            win = self.window()
            if win is not None and hasattr(win, "prefs"):
                if not bool(win.prefs.get("animations", True)):
                    self._anim.stop()
                    self._thumb = 1.0 if on else 0.0
                    self.update()
                    return
        except Exception:
            pass
        self._anim.stop()
        self._anim.setStartValue(self._thumb)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, checked):  # noqa: N802 (Qt naming)
        super().setChecked(bool(checked))
        # Move thumb without animation for programmatic restore, then
        # let toggled() animate only on user clicks. If toggled already
        # fired, _animate ran; snap here only when setting same state
        # is avoided by checking the animation state.
        anim = getattr(self, "_anim", None)
        if anim is None or not anim.state():
            self._thumb = 1.0 if checked else 0.0
            self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hover = False
        self.update()

    # A QCheckBox only accepts a click on its small indicator box.
    # The pill must accept a click on the whole track, so handle the
    # mouse here: press arms the switch, release on the pill toggles.
    def mousePressEvent(self, event):
        if not self.isEnabled():
            super().mousePressEvent(event)
            return
        if event.button() == Qt.LeftButton:
            self._pressed_inside = True
            self.setFocus(Qt.MouseFocusReason)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed = getattr(self, "_pressed_inside", False)
        self._pressed_inside = False
        if (
            self.isEnabled()
            and pressed
            and event.button() == Qt.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.toggle()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Select):
            # Holding the key must not flip the switch again and again.
            if not event.isAutoRepeat():
                self.toggle()
            event.accept()
            return
        if event.key() == Qt.Key_Right:
            self.setChecked(True)
            event.accept()
            return
        if event.key() == Qt.Key_Left:
            self.setChecked(False)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        track = self.rect().adjusted(1, 1, -1, -1)
        radius = track.height() / 2.0

        t = max(0.0, min(1.0, self._thumb))
        # Track colour interpolates between off grey and on accent.
        off_c = QColor(_TRACK_OFF)
        on_c = QColor(_TRACK_ON)
        track_c = QColor(
            int(off_c.red() + (on_c.red() - off_c.red()) * t),
            int(off_c.green() + (on_c.green() - off_c.green()) * t),
            int(off_c.blue() + (on_c.blue() - off_c.blue()) * t),
        )
        if not self.isEnabled():
            track_c = QColor(_TRACK_OFF)
            track_c.setAlpha(110)
        elif self._hover:
            track_c = track_c.lighter(112)

        painter.setPen(QColor(_TRACK_OFF_BORDER if t < 0.5 else _TRACK_ON))
        painter.setBrush(track_c)
        if self.hasFocus():
            painter.setPen(QColor(_FOCUS))
            # outer focus ring: draw a slightly larger rounded rect first
            ring = self.rect().adjusted(0, 0, 0, 0)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(ring, h / 2.0, h / 2.0)
        painter.setBrush(track_c)
        painter.setPen(QColor(_TRACK_OFF_BORDER))
        painter.drawRoundedRect(track, radius, radius)

        # Thumb: bright circle sliding from left to right.
        thumb_d = _THUMB_D
        travel = w - 2 - 2 * _THUMB_PAD - thumb_d
        tx = 1 + _THUMB_PAD + travel * t
        ty = (h - thumb_d) / 2.0
        thumb_c = QColor(_THUMB_ON if t > 0.5 else _THUMB_OFF)
        if not self.isEnabled():
            thumb_c.setAlpha(120)
        painter.setPen(QColor("#1F2937"))
        painter.setBrush(thumb_c)
        painter.drawEllipse(int(tx), int(ty), thumb_d, thumb_d)
        painter.end()


class SwitchRow(QWidget):
    """Setting name is the button. No separate switch.

    Left: name (checkable button, accent when on) + description.
    Right: small On/Off text. Click the name to toggle.
    The hidden Switch still holds the value, so all old code works.
    """

    def __init__(self, title, description, switch, parent=None):
        super().__init__(parent)
        self.switch = switch
        self.state_text = QLabel("On" if switch.isChecked() else "Off")
        self.state_text.setObjectName("switchState")
        self.title_button = ElidedButton(title)
        self.title_button.setObjectName("settingToggle")
        self.title_button.setToolTip(title)
        self.title_button.setCheckable(True)
        self.title_button.setCursor(Qt.PointingHandCursor)
        self.title_button.setAccessibleName(title)
        self.title_button.setFocusPolicy(Qt.StrongFocus)
        self.title_button.setChecked(bool(switch.isChecked()))
        self.title_button.toggled.connect(self._title_toggled)
        switch.toggled.connect(self._sync)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        top.addWidget(self.title_button, 1)
        top.addWidget(self.state_text)
        top.addWidget(switch, 0, Qt.AlignVCenter)
        layout.addLayout(top)
        if description:
            note = QLabel(description)
            note.setObjectName("settingNote")
            note.setWordWrap(True)
            layout.addWidget(note)
        switch.setVisible(False)
        self._sync(switch.isChecked())

    def _title_toggled(self, on):
        # Title click drives the real switch. Block feedback loop.
        if bool(self.switch.isChecked()) == bool(on):
            return
        self.switch.blockSignals(True)
        self.switch.setChecked(bool(on))
        self.switch.blockSignals(False)
        self._sync(bool(on))
        self.switch.toggled.emit(bool(on))

    def _sync(self, on):
        self.state_text.setText("On" if on else "Off")
        self.switch.setProperty("on", "true" if on else "false")
        self.switch.update()
        if bool(self.title_button.isChecked()) != bool(on):
            self.title_button.blockSignals(True)
            self.title_button.setChecked(bool(on))
            self.title_button.blockSignals(False)


def switch_with_label(text, switch, parent=None, state=True):
    """Small inline row: name is the button + On/Off text. No visible switch."""
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    button = ElidedButton(text)
    button.setObjectName("settingToggle")
    button.setToolTip(text)
    button.setCheckable(True)
    button.setCursor(Qt.PointingHandCursor)
    button.setAccessibleName(text)
    button.setFocusPolicy(Qt.StrongFocus)
    button.setChecked(bool(switch.isChecked()))
    layout.addWidget(button)
    state_label = QLabel(switch.state_label() if hasattr(switch, "state_label") else ("On" if switch.isChecked() else "Off"))
    state_label.setObjectName("switchState")
    layout.addWidget(state_label)
    switch.setVisible(False)
    layout.addWidget(switch, 0, Qt.AlignVCenter)

    def _on_title(on):
        if bool(switch.isChecked()) == bool(on):
            return
        switch.blockSignals(True)
        switch.setChecked(bool(on))
        switch.blockSignals(False)
        state_label.setText("On" if on else "Off")
        switch.toggled.emit(bool(on))

    def _on_switch(on):
        state_label.setText("On" if on else "Off")
        if bool(button.isChecked()) != bool(on):
            button.blockSignals(True)
            button.setChecked(bool(on))
            button.blockSignals(False)

    button.toggled.connect(_on_title)
    if hasattr(switch, "toggled"):
        switch.toggled.connect(_on_switch)
    return row


def apply_icon(button, name, colors, size=18):
    if isinstance(button, QAbstractButton):
        button.setProperty("dsIconName", str(name))
        button.setProperty("dsIconSize", int(size))
        button.setIcon(icon(name, colors, size))
        button.setIconSize(QSize(size, size))


def refresh_icons(root, colors):
    """Retint every icon that was applied through apply_icon()."""
    if root is None:
        return
    if isinstance(root, QAbstractButton):
        buttons = [root]
    else:
        buttons = root.findChildren(QAbstractButton)
    for button in buttons:
        name = button.property("dsIconName")
        if not name:
            continue
        try:
            size = int(button.property("dsIconSize") or _tokens.ICON_SIZE)
            button.setIcon(icon(str(name), colors, size))
            button.setIconSize(QSize(size, size))
        except (RuntimeError, TypeError, ValueError):
            continue


# ======================================================================
# Universal components. Every screen uses these instead of raw
# QPushButton/QFrame/QLabel with one-off styles. Each component only
# sets its object name (the kind), its size token and its icon; the
# colours and states (hover, pressed, focus, checked, disabled) come
# from qt_theme.py, so all 12 palettes work with no extra code.
# ======================================================================

_BUTTON_KINDS = {
    "primary": "primary",
    "secondary": "secondary",
    "tertiary": "ghost",
    "ghost": "ghost",
    "danger": "danger",
    "success": "success",
    # HUD kinds keep their existing stylesheet object names.
    "hud_primary": "hudSendButton",
    "hud_text": "hudOpenButton",
    "hud_icon": "hudIconButton",
    "hud_attach": "hudAttachButton",
    # Code Studio kinds keep their existing stylesheet object names.
    "ai": "aiAction",
    "code_tab": "codeTabButton",
}


class Button(QPushButton):
    """Universal button. kind: primary, secondary, tertiary (ghost),
    danger, success, hud_primary, hud_text, hud_icon, hud_attach.
    Optional Lucide icon name, sized by token. The caller may change
    the object name after construction for screen-specific styles."""

    def __init__(self, text="", kind="secondary", icon_name=None,
                 colors=None, parent=None, tool_tip=""):
        super().__init__(text, parent)
        self.setObjectName(_BUTTON_KINDS.get(kind, "secondary"))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(_tokens.CONTROL_HEIGHT)
        if tool_tip:
            self.setToolTip(tool_tip)
        if icon_name:
            apply_icon(self, icon_name, colors or {}, _tokens.ICON_SIZE)


class IconButton(QToolButton):
    """Universal square icon button (toolbar / header / HUD style)."""

    def __init__(self, icon_name, colors=None, tool_tip="", parent=None,
                 size=None):
        super().__init__(parent)
        self.setObjectName("iconButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        box = size or _tokens.ICON_BUTTON_SIZE
        self.setFixedSize(box, box)
        if tool_tip:
            self.setToolTip(tool_tip)
        if icon_name:
            apply_icon(self, icon_name, colors or {}, _tokens.ICON_SIZE)


class Card(QFrame):
    """Universal panel card. kind: plain (panel), alt, elevated."""

    _KINDS = {"": "section", "plain": "section", "alt": "runCard",
              "elevated": "inputCard"}

    def __init__(self, kind="plain", parent=None):
        super().__init__(parent)
        self.setObjectName(self._KINDS.get(kind, "section"))


class Badge(QLabel):
    """Small status pill. kind: ok, warning, error, info, muted."""

    def __init__(self, text="", kind="muted", parent=None):
        super().__init__(text, parent)
        self.setObjectName("statusPill")
        self.setProperty("kind", kind)


class SegmentedControl(QWidget):
    """Tab-style segmented control: one row of checkable buttons,
    exactly one selected. Emits activated(index, key) on change."""

    def __init__(self, items, parent=None):
        """items: list of (key, label) pairs."""
        super().__init__(parent)
        self._buttons = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_tokens.SPACE_2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for key, label in items:
            btn = Button(label, kind="tertiary", parent=self)
            btn.setObjectName("modeSegment")
            btn.setCheckable(True)
            btn.setProperty("seg_key", key)
            self._group.addButton(btn)
            layout.addWidget(btn)
            self._buttons.append(btn)
        if self._buttons:
            self._buttons[0].setChecked(True)

    def current_key(self):
        for btn in self._buttons:
            if btn.isChecked():
                return btn.property("seg_key")
        return None

    def set_current(self, key):
        for btn in self._buttons:
            if btn.property("seg_key") == key:
                btn.setChecked(True)
                return True
        return False

    def buttons(self):
        return list(self._buttons)


def heading_label(text, level=2, parent=None):
    """Universal heading. level 1 = title, 2 = heading, 3 = label."""
    names = {1: "settingTitle", 2: "settingTitle", 3: "hudTitle"}
    label = QLabel(text, parent)
    label.setObjectName(names.get(level, "settingTitle"))
    label.setWordWrap(True)
    return label


class ElidedLabel(QLabel):
    """Single-line label that elides to its width and keeps the full text.

    text() still returns the full string, so callers and tests keep the real
    value. The full text is always available as a tooltip. The label can
    shrink inside horizontal layouts instead of pushing siblings out.
    """

    def __init__(self, text="", parent=None, mode=Qt.ElideRight):
        super().__init__(parent)
        self._full_text = ""
        self._elide_mode = mode
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text):
        value = "" if text is None else str(text)
        old = self._full_text
        self._full_text = value
        super().setText(value)
        if not self.toolTip() or self.toolTip() == old:
            self.setToolTip(value)
        self.updateGeometry()
        self.update()

    def full_text(self):
        return self._full_text

    def set_elide_mode(self, mode):
        self._elide_mode = mode
        self.update()

    def sizeHint(self):
        metrics = self.fontMetrics()
        width = metrics.horizontalAdvance(self._full_text) + 8
        return QSize(min(width, 560), metrics.height() + 4)

    def minimumSizeHint(self):
        return QSize(40, self.fontMetrics().height() + 2)

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self.contentsRect()
        elided = self.fontMetrics().elidedText(
            self._full_text, self._elide_mode, max(0, rect.width())
        )
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(rect, int(self.alignment() | Qt.AlignVCenter), elided)
        painter.end()


class ElidedButton(QPushButton):
    """Push button that draws elided text and exposes the full text.

    QSS still paints the button surface (normal, hover, checked, disabled).
    The text is elided only when the button is narrower than its label, and
    the full label is always in the tooltip.
    """

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full_text = ""
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text):
        value = "" if text is None else str(text)
        old = self._full_text
        self._full_text = value
        super().setText(value)
        if not self.toolTip() or self.toolTip() == old:
            self.setToolTip(value)
        self.updateGeometry()
        self.update()

    def full_text(self):
        return self._full_text

    def sizeHint(self):
        hint = super().sizeHint()
        right_pad = 28
        if not self.icon().isNull():
            right_pad += self.iconSize().width() + 4
        needed = (
            self.fontMetrics().horizontalAdvance(self._full_text) + right_pad
        )
        width = min(max(hint.width(), needed), 320)
        return QSize(width, hint.height())

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        option.icon = QIcon()
        painter.drawControl(QStyle.CE_PushButton, option)
        left_pad = 10
        icon = self.icon()
        if not icon.isNull():
            size = self.iconSize()
            icon_rect = QRect(
                left_pad, (self.height() - size.height()) // 2,
                size.width(), size.height(),
            )
            icon.paint(painter, icon_rect)
            left_pad += size.width() + 4
        rect = self.contentsRect().adjusted(left_pad, 0, -10, 0)
        elided = self.fontMetrics().elidedText(
            self._full_text, Qt.ElideRight, max(0, rect.width())
        )
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(
            rect, int(Qt.AlignLeft | Qt.AlignVCenter), elided
        )
        painter.end()


class FlowLayout(QLayout):
    """Left-to-right layout that wraps items to the next line.

    Qt box layouts squeeze children below their readable size when the
    window gets narrow. This layout keeps every item at its sizeHint and
    wraps overflow to a new row, so button labels and controls never clip.
    """

    def __init__(self, parent=None, spacing=None, row_spacing=None):
        super().__init__(parent)
        self._items = []
        self._spacing = (
            _tokens.FLOW_SPACING if spacing is None else int(spacing)
        )
        self._row_spacing = (
            _tokens.FLOW_ROW_SPACING
            if row_spacing is None else int(row_spacing)
        )
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):  # noqa: N802 (Qt naming)
        self._items.append(item)
        self.invalidate()

    def addWidget(self, widget):  # noqa: N802 (Qt naming)
        super().addWidget(widget)

    def count(self):
        return len(self._items)

    def itemAt(self, index):  # noqa: N802 (Qt naming)
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):  # noqa: N802 (Qt naming)
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self.invalidate()
            return item
        return None

    def expandingDirections(self):  # noqa: N802 (Qt naming)
        return Qt.Horizontal

    def hasHeightForWidth(self):  # noqa: N802 (Qt naming)
        return True

    def heightForWidth(self, width):  # noqa: N802 (Qt naming)
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):  # noqa: N802 (Qt naming)
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):  # noqa: N802 (Qt naming)
        left, top, right, bottom = self.getContentsMargins()
        width = 0
        height = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            width += hint.width() + self._spacing
            height = max(height, hint.height())
        if width:
            width -= self._spacing
        return QSize(
            width + left + right, height + top + bottom
        )

    def minimumSize(self):  # noqa: N802 (Qt naming)
        left, top, right, bottom = self.getContentsMargins()
        width = 0
        height = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            if item.isEmpty():
                continue
            hint = item.minimumSize()
            width = max(width, hint.width())
            height = max(height, hint.height())
        return QSize(width + left + right, height + top + bottom)

    def _do_layout(self, rect, test_only):
        left, top, right, bottom = self.getContentsMargins()
        area = rect.adjusted(left, top, -right, -bottom)
        x = area.x()
        y = area.y()
        line_height = 0
        used_width = 0
        max_width = max(0, area.width())
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width()
            if line_height > 0 and next_x > area.x() + max_width:
                x = area.x()
                y += line_height + self._row_spacing
                line_height = 0
                next_x = x + hint.width()
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x + self._spacing
            used_width = max(used_width, next_x - area.x())
            line_height = max(line_height, hint.height())
        total_height = (y - area.y()) + line_height
        return total_height + top + bottom


class FlowWidget(QWidget):
    """QWidget that hosts a FlowLayout and reports height-for-width.

    A plain QWidget around a layout can be given its one-line sizeHint by
    a parent box layout, which clips wrapped rows. This container advertises
    height-for-width so the parent allocates every wrapped row.
    """

    def __init__(self, parent=None, spacing=None, row_spacing=None):
        super().__init__(parent)
        self.flow = FlowLayout(self, spacing, row_spacing)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(0)

    def hasHeightForWidth(self):  # noqa: N802 (Qt naming)
        return True

    def heightForWidth(self, width):  # noqa: N802 (Qt naming)
        return self.flow.heightForWidth(width)

    def _sync_min_height(self, width=None):
        current_width = int(self.width() if width is None else width)
        if current_width <= 0:
            return
        needed = int(self.flow.heightForWidth(current_width))
        if needed > 0 and self.minimumHeight() != needed:
            self.setMinimumHeight(needed)
            self.updateGeometry()

    def resizeEvent(self, event):  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._sync_min_height(event.size().width())

    def showEvent(self, event):  # noqa: N802 (Qt naming)
        super().showEvent(event)
        self._sync_min_height()
