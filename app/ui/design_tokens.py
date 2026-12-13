"""
Universal design tokens for the whole Qt UI (one source of truth).

Colours come from the active palette in qt_theme.py (12 palettes,
dark and light). This module adds the fixed dimensions, spacing,
typography scale and control heights that every component shares, so
no window invents its own numbers. Components in design_system.py
consume only these tokens plus the palette colours.

Token meaning is fixed across palettes:
- background / panel / card / elevated: surfaces, darkest to highest
- text / muted / subtle: primary, secondary, tertiary text
- accent: the one main action colour of the palette
- success / warning / error / info: state colours, same meaning in
  every palette
- border / border_soft: separators
"""

# -- spacing scale (px) -------------------------------------------------
SPACE_1 = 4
SPACE_2 = 8
SPACE_3 = 12
SPACE_4 = 16
SPACE_5 = 24
SPACE_6 = 32

# -- corner radius (px) -------------------------------------------------
RADIUS_SMALL = 6
RADIUS_MEDIUM = 8
RADIUS_LARGE = 12
RADIUS_PILL = 999

# -- border -------------------------------------------------------------
BORDER_WIDTH = 1
FOCUS_WIDTH = 2

# -- control heights (px) ----------------------------------------------
CONTROL_HEIGHT_SMALL = 28
CONTROL_HEIGHT = 34
CONTROL_HEIGHT_LARGE = 40
ICON_BUTTON_SIZE = 34
ICON_SIZE_SMALL = 16
ICON_SIZE = 18
ICON_SIZE_LARGE = 20

# -- switch geometry (px) ----------------------------------------------
SWITCH_WIDTH = 44
SWITCH_HEIGHT = 24
SWITCH_THUMB = 18
SWITCH_PAD = 3

# -- typography (pt) ----------------------------------------------------
FONT_TINY = 9
FONT_SMALL = 10
FONT_BODY = 11
FONT_LABEL = 12
FONT_HEADING = 15
FONT_TITLE = 18

# -- motion -------------------------------------------------------------
ANIMATION_MS = 140


def tokens_for(colors):
    """Full token dict for one palette. Colour keys pass through."""
    tokens = dict(colors or {})
    tokens.update({
        "space_1": SPACE_1, "space_2": SPACE_2, "space_3": SPACE_3,
        "space_4": SPACE_4, "space_5": SPACE_5, "space_6": SPACE_6,
        "radius_small": RADIUS_SMALL, "radius_medium": RADIUS_MEDIUM,
        "radius_large": RADIUS_LARGE,
        "border_width": BORDER_WIDTH, "focus_width": FOCUS_WIDTH,
        "control_height_small": CONTROL_HEIGHT_SMALL,
        "control_height": CONTROL_HEIGHT,
        "control_height_large": CONTROL_HEIGHT_LARGE,
        "icon_button_size": ICON_BUTTON_SIZE,
        "icon_size_small": ICON_SIZE_SMALL, "icon_size": ICON_SIZE,
        "icon_size_large": ICON_SIZE_LARGE,
        "switch_width": SWITCH_WIDTH, "switch_height": SWITCH_HEIGHT,
        "font_tiny": FONT_TINY, "font_small": FONT_SMALL,
        "font_body": FONT_BODY, "font_label": FONT_LABEL,
        "font_heading": FONT_HEADING, "font_title": FONT_TITLE,
    })
    return tokens
