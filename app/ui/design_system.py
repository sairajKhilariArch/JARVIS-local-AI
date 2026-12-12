"""One design system for the whole Qt UI. Import from qt_theme.py."""
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QAbstractButton, QCheckBox, QLabel, QVBoxLayout, QWidget

ICON_DIR = Path(__file__).parent / "icons"
_ICON_CACHE = {}

# nav key -> icon name (Lucide names)
NAV_ICONS = {
    "home": "home",
    "chat": "message-square",
    "code": "code",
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


class Switch(QCheckBox):
    """A real on/off switch. Checked = on (green). Saves via toggled signal."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setObjectName("switch")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(26)
        self.setToolTip("On" if self.isChecked() else "Off")
        self.toggled.connect(self._sync_tip)

    def _sync_tip(self, on):
        self.setToolTip("On" if on else "Off")

    def state_label(self):
        return "On" if self.isChecked() else "Off"


class SwitchRow(QWidget):
    """Label + description on the left, switch + On/Off text on the right."""

    def __init__(self, title, description, switch, parent=None):
        super().__init__(parent)
        self.switch = switch
        self.state_text = QLabel("On" if switch.isChecked() else "Off")
        self.state_text.setObjectName("switchState")
        switch.toggled.connect(self._sync)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        from PySide6.QtWidgets import QHBoxLayout
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        title_label = QLabel(title)
        title_label.setObjectName("settingTitle")
        top.addWidget(title_label, 1)
        top.addWidget(self.state_text)
        top.addWidget(switch, 0, Qt.AlignVCenter)
        layout.addLayout(top)
        if description:
            note = QLabel(description)
            note.setObjectName("settingNote")
            note.setWordWrap(True)
            layout.addWidget(note)
        self._sync(switch.isChecked())

    def _sync(self, on):
        self.state_text.setText("On" if on else "Off")
        # state colour also comes from stylesheet via property
        self.switch.setProperty("on", "true" if on else "false")
        self.switch.style().unpolish(self.switch)
        self.switch.style().polish(self.switch)


def apply_icon(button, name, colors, size=18):
    if isinstance(button, QAbstractButton):
        button.setIcon(icon(name, colors, size))
        button.setIconSize(QSize(size, size))
