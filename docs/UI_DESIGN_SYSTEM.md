# JARVIS UI Design System

JARVIS uses one shared layout, typography and control system across Chat, Code
Studio, Settings, the Saarthi page and the floating HUD. New UI must use these
pieces instead of local font sizes, fixed pixel sizes or `setStyleSheet`
overrides for static colours.

## Where the system lives

| File | Responsibility |
| --- | --- |
| `app/ui/design_tokens.py` | Single source of truth for typography, controls, spacing, radii, scrollbars, breakpoints, HUD geometry and the light/dark palettes' shared tokens. |
| `app/ui/qt_theme.py` | Builds `QFont` objects from tokens and generates every theme's QSS. All font sizes in QSS are token placeholders (`${font_*_px}`), never raw pixel values. Adds shared rules for buttons, icon buttons, toolbars, tabs, menus, tooltips and scrollbars. |
| `app/ui/design_system.py` | Shared widgets: `Button`, `IconButton`, `Switch`, `SwitchRow`, `Badge`, `Card`, `CompactScroll`, `ElidedLabel`, `ElidedButton`, `FlowLayout`, `FlowWidget`, `apply_icon()` and `refresh_icons()`. |
| `app/ui/qt_render.py` | Markdown and code-block rendering with token font sizes (never smaller than 11 px). |

## Typography

- **Families:** `Segoe UI` for interface text, `Cascadia Mono` / `Consolas` fallback for code. Both come from `design_tokens`.
- **Point roles (`qt_theme.fonts()`):** `tiny` (meta, 9 pt), `small` (secondary, 10 pt), `body` / `bold` (11 pt), `prose` (conversation prose, 12 pt), `heading` (14 pt), `title` (20 pt / `FONT_TITLE`), `hero` (24 pt), `brand` (20 pt), `code` (11 pt).
- **Pixel floor for QSS and rendered HTML:** meta 11 px, small 12 px, body/button 13 px, prose 14 px, code 12 px, heading 16 px, title 19 px, hero 24 px. Do not add text below the floor.
- **Line height:** body and prose use 1.45–1.5; headings use 1.25.
- **Hierarchy:** keep the role distinctions: meta < small < body < prose < heading < title < hero. Use the role that describes the text; do not shrink a role to make it fit a container. Make the container wrap or elide instead.

## Controls

- Standard control height is `CONTROL_HEIGHT` (34 px) from `CONTROL_INNER_HEIGHT` (22 px) + `CONTROL_PAD_Y` (6 px) top and bottom; compact controls (message actions, small toolbars) are 24 px; small controls are 28 px; large controls are 40 px.
- Horizontal padding is `CONTROL_PAD_X` (12 px). Use the shared QSS `QPushButton` rules; do not add inline padding.
- **Icon buttons** are 34 × 34 and use `apply_icon(button, name, colors, size)`. `refresh_icons(root, colors)` retints every icon after a runtime theme switch.
- **Tabs and segmented buttons** use `ElidedButton` where the label is dynamic (Code Studio editor tabs) so a long name truncates with a full-path tooltip instead of crashing into neighbours.
- **Toggle switches** keep the fixed 76 × 28 geometry and use `SwitchRow` / `switch_with_label`; their labels elide and carry tooltips.

## Layout rules

- **Never squeeze a button label.** Put toolbars, composer rows and button groups in a `FlowWidget`. It wraps controls onto a new row and reports height-for-width, so the parent layout gives it the height it needs at every width. Do not replace this with `overflow: hidden`.
- **Elide single-line titles and paths.** Use `ElidedLabel` for conversation titles, workspace/file labels and subtitles; `text()` keeps the full string and the tooltip always has the full text. `minimumWidth(0)` is built in.
- **Wrapping text:** set `setWordWrap(True)` and `minimumWidth(0)` on descriptions, status messages and error labels.
- **Shrinking fields:** combo boxes and inputs use `setMinimumWidth(0)` plus a sensible maximum; avoid large fixed minimum widths.
- **Panels and scrolling:** pages use `CompactScroll`; independent scroll areas are preferred over fixed heights. Chat history, the right panel and Code Studio panels scroll independently.
- **Breakpoints:** `BREAKPOINT_COMPACT = 960`, `BREAKPOINT_CONTENT_COMPACT = 820`, `BREAKPOINT_WIDE = 1440`. The Saarthi page header and the main center header switch between a compact stacked layout and a wide single-row layout at `BREAKPOINT_CONTENT_COMPACT` when the center width changes.

## Chat

- Composer controls live in the `chatBar` `FlowWidget`: Attach, Screen, Speak, model selector, prompt-mode chips, Continuous, Voice output and Send. At narrow widths they wrap; they are never compressed.
- Message bubble action rows use a `FlowWidget` (`messageActions`) with compact 24 px buttons. Message headers keep the sender name as an `ElidedLabel`, the timestamp and Copy button at the right.
- Long user and assistant messages word-wrap inside their bubble; code blocks scroll horizontally inside the bubble instead of widening it.

## Code Studio

- The tools bar, terminal header, Git row, Find/Replace rows and AI row use `FlowWidget` so every button stays readable at 900 px width.
- Editor tabs are `ElidedButton`s (`codeTabButton`), 44–180 px wide, 34 px tall, with the full path in the tooltip. Active tab styling and icon alignment are preserved.
- Keep the file explorer and side panels in their existing splitters; do not overlay the editor.

## Floating HUD

- The HUD uses the shared control and HUD geometry tokens: header buttons 28 px, compact row 30 px, composer row 32 px, collapsed height 178 px.
- **Expanded:** the full composer is visible. The compact mini-input row folds to zero height and its buttons are hidden, so there is only one input area.
- **Collapsed:** the body and composer hide; the compact mic, mini input and New button appear. Collapse keeps the saved expanded size and restores it on expand.
- Dragging, topmost, translucency and saved geometry behaviour are unchanged.
- Header labels use `ElidedButton` / tooltips where space is tight.

## Settings and Saarthi

- Settings pages are built inside `CompactScroll` with wrapping descriptions and shrinkable combos/fields. The dialog's 900 px minimum width is unchanged.
- Settings rows with options use `FlowWidget`, so long options wrap to another line at narrow dialog sizes.
- The Saarthi page header, project cards, run cards and action rows wrap instead of clipping. Project names elide with the full name and folder path in a tooltip.

## Theme switching

- Static label colours use semantic QSS properties (`role="subtle"`, `"muted"`, `"text"`, `"error"`, `"caption"`, `"sidebarProject"`) so Qt re-polishes them automatically when the application stylesheet changes. Do not hard-code a theme colour in `setStyleSheet` for a static label.
- Dynamic status colours (connection dots, recording dot, model status) are updated in the window's `set_theme` / refresh methods.
- Icons applied through `apply_icon()` are re-created by `refresh_icons()` in `set_theme` for the main window, HUD and Settings.

## Adding or changing UI

1. Use tokens from `design_tokens` for sizes and spacing. Add a new token there if none fits.
2. Use shared widgets and object names that already have QSS rules.
3. Put button rows and toolbars in `FlowWidget`.
4. Use `ElidedLabel` / `ElidedButton` for dynamic single-line text and always give a tooltip.
5. Use `role` properties for static label colours.
6. For dynamic icons call `apply_icon()`, never `button.setIcon()` directly.
7. Run the UI quality tests and the existing UI tests (see below).

## Verification tests

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
.venv\Scripts\python.exe -m unittest tests.test_ui_quality
.venv\Scripts\python.exe -m unittest tests.test_design_system
.venv\Scripts\python.exe -m unittest tests.test_hud_polish
.venv\Scripts\python.exe -m unittest tests.test_saarthi_ui
.venv\Scripts\python.exe -m unittest tests.test_qt_app
```

`tests/test_ui_quality.py` covers tokenized typography and the pixel floor,
shared theme typography structure, markdown tokens, FlowLayout wrapping,
ElidedLabel/ElidedButton behaviour, Chat composer and bubble fit at 1280 and
900 px, title/header elision and tooltips, Code Studio toolbar and tab fit,
Saarthi header reflow, HUD expanded/collapsed single input state, Settings
narrow-size overflow, and runtime theme switching (icon retint and label roles).
