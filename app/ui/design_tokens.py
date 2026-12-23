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

# -- control padding and internal sizing (px) --------------------------
CONTROL_PAD_X = 12
CONTROL_PAD_X_SMALL = 10
CONTROL_PAD_Y = 6
CONTROL_PAD_Y_SMALL = 2
CONTROL_INNER_HEIGHT = 22  # padding + inner height = CONTROL_HEIGHT
CONTROL_HEIGHT_COMPACT = 24  # message actions, compact toolbar items
INPUT_HEIGHT = 34

# -- floating HUD geometry (px) ----------------------------------------
HUD_HEADER_BUTTON_HEIGHT = 28
HUD_COMPACT_HEIGHT = 30
HUD_COMPOSER_HEIGHT = 32
HUD_COLLAPSED_HEIGHT = 178

# -- panel and container spacing (px) ----------------------------------
PANEL_PAD = 14
PANEL_GAP = 12
FLOW_SPACING = 6
FLOW_ROW_SPACING = 6

# -- scrollbars (px) ---------------------------------------------------
SCROLLBAR_WIDTH = 10
SCROLLBAR_MIN_HANDLE = 30
SCROLLBAR_RADIUS = 5

# -- responsive breakpoints (px) ---------------------------------------
# Window-level width below which compact headers are preferred.
BREAKPOINT_COMPACT = 960
# Content-column width below which a header stacks into two rows.
BREAKPOINT_CONTENT_COMPACT = 820
BREAKPOINT_WIDE = 1440

# -- typography (pt, for QFont objects) --------------------------------
# 1 pt is ~1.33 px at 100% scale. The smallest role is 9 pt (~12 px),
# which keeps metadata readable without flattening the hierarchy.
FONT_TINY = 9
FONT_SMALL = 10
FONT_BODY = 11
FONT_LABEL = 12
FONT_HEADING = 15
FONT_TITLE = 18
FONT_BRAND = 20
FONT_HERO = 24
FONT_CODE = 11

# -- typography scale (px, for QSS and rich text) -----------------------
# One floor (11 px) for all UI text. Roles keep a clear hierarchy:
# meta < small < body < prose < heading < title < hero.
FONT_META_PX = 11
FONT_SMALL_PX = 12
FONT_BODY_PX = 13
FONT_BUTTON_PX = 13
FONT_PROSE_PX = 14
FONT_CODE_PX = 12
FONT_HEADING_PX = 16
FONT_TITLE_PX = 19
FONT_HERO_PX = 24
LINE_HEIGHT_TIGHT = 1.25
LINE_HEIGHT_NORMAL = 1.45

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
        "font_brand": FONT_BRAND, "font_hero": FONT_HERO,
        "font_meta_px": FONT_META_PX, "font_small_px": FONT_SMALL_PX,
        "font_body_px": FONT_BODY_PX, "font_button_px": FONT_BUTTON_PX,
        "font_prose_px": FONT_PROSE_PX, "font_code_px": FONT_CODE_PX,
        "font_heading_px": FONT_HEADING_PX, "font_title_px": FONT_TITLE_PX,
        "font_hero_px": FONT_HERO_PX,
        "control_pad_x": CONTROL_PAD_X,
        "control_pad_x_small": CONTROL_PAD_X_SMALL,
        "control_pad_y": CONTROL_PAD_Y,
        "control_pad_y_small": CONTROL_PAD_Y_SMALL,
        "control_inner_height": CONTROL_INNER_HEIGHT,
        "control_height_compact": CONTROL_HEIGHT_COMPACT,
        "input_height": INPUT_HEIGHT,
        "hud_header_button_height": HUD_HEADER_BUTTON_HEIGHT,
        "hud_compact_height": HUD_COMPACT_HEIGHT,
        "hud_composer_height": HUD_COMPOSER_HEIGHT,
        "hud_collapsed_height": HUD_COLLAPSED_HEIGHT,
        "panel_pad": PANEL_PAD, "panel_gap": PANEL_GAP,
        "flow_spacing": FLOW_SPACING, "flow_row_spacing": FLOW_ROW_SPACING,
        "scrollbar_width": SCROLLBAR_WIDTH,
        "scrollbar_min_handle": SCROLLBAR_MIN_HANDLE,
        "scrollbar_radius": SCROLLBAR_RADIUS,
        "breakpoint_compact": BREAKPOINT_COMPACT,
        "breakpoint_content_compact": BREAKPOINT_CONTENT_COMPACT,
        "breakpoint_wide": BREAKPOINT_WIDE,
    })
    return tokens
