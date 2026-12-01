"""App stylesheet, themed from colour roles.

``build_stylesheet()`` with no arguments gives the original quiet dark skin.
``stylesheet_for_palette(pal)`` maps Material roles onto the same slots, so the
app's own interior follows the generated palette (light palettes give a light
app) and doubles as a live preview of the colours being applied.
"""

from __future__ import annotations

from plasmacolorizer.core.palette import MaterialPalette, rgb_to_hex

RGB = tuple[int, int, int]

#: Role → colour for the default (pre-palette) dark skin.
DEFAULT_ROLES: dict[str, str] = {
    "bg": "#0f0f14",            # main window
    "pane": "#12121a",          # tab pane / selected tab
    "card": "#16161e",          # group boxes
    "field": "#1c1c26",         # inputs, tables, slider groove
    "field_alt": "#20202b",     # alternate table rows
    "raised": "#24242e",        # dialogs, table headers, tooltips
    "tab": "#1a1a24",           # unselected tabs
    "hover": "#22222c",         # hover backgrounds / disabled buttons
    "border": "#343442",
    "border_soft": "#2a2a34",
    "text": "#e8e8ef",
    "text_strong": "#f2f2f8",
    "muted": "#a8a8b8",
    "faint": "#6c6c7c",
    "accent": "#3a8eef",        # primary buttons
    "accent_hover": "#5aa0f5",
    "accent_pressed": "#2f78d6",
    "on_accent": "#0d1117",
    "secondary": "#2a2a36",     # secondary buttons
    "secondary_hover": "#34344a",
    "on_secondary": "#f0f0f6",
    "selection": "#3d7ec4",
    "on_selection": "#ffffff",
    "slider": "#5bc986",
    "log_bg": "#0c0c12",
    "disabled_text": "#5c5c6c",
}

_TEMPLATE = """
QWidget {{
  font-size: 13px;
  color: {text};
}}
QMainWindow {{
  background: {bg};
}}
QLabel {{
  color: {text};
}}
QGroupBox {{
  color: {text_strong};
  border: 1px solid {border_soft};
  border-radius: 10px;
  margin-top: 12px;
  padding: 14px 12px 12px 12px;
  font-weight: 600;
  background: {card};
}}
QGroupBox::title {{
  subcontrol-origin: margin;
  left: 16px;
  padding: 0 6px;
}}
QTabWidget::pane {{
  border: 1px solid {border_soft};
  border-radius: 10px;
  top: -1px;
  background: {pane};
}}
QTabBar::tab {{
  background: {tab};
  color: {muted};
  border: 1px solid {border_soft};
  border-bottom: none;
  border-top-left-radius: 8px;
  border-top-right-radius: 8px;
  padding: 10px 18px;
  margin-right: 4px;
}}
QTabBar::tab:selected {{
  background: {pane};
  color: {text_strong};
  font-weight: 600;
}}
QTabBar::tab:hover:!selected {{
  background: {hover};
  color: {text};
}}
QScrollArea {{
  border: none;
  background: transparent;
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
  background: {field};
  border: 1px solid {border};
  border-radius: 8px;
  padding: 8px 10px;
  color: {text_strong};
  selection-background-color: {selection};
  selection-color: {on_selection};
}}
QComboBox QAbstractItemView {{
  background: {field};
  color: {text_strong};
  selection-background-color: {selection};
  selection-color: {on_selection};
  border: 1px solid {border};
}}
QPushButton {{
  background: {accent};
  color: {on_accent};
  border: none;
  border-radius: 10px;
  padding: 10px 16px;
  font-weight: 600;
}}
QPushButton:hover {{
  background: {accent_hover};
}}
QPushButton:pressed {{
  background: {accent_pressed};
}}
QPushButton#secondary {{
  background: {secondary};
  color: {on_secondary};
}}
QPushButton#secondary:hover {{
  background: {secondary_hover};
}}
QPushButton#primary {{
  padding: 12px 28px;
  font-size: 14px;
}}
QPushButton:disabled, QPushButton#secondary:disabled {{
  background: {hover};
  color: {disabled_text};
}}
QLabel#hint {{
  color: {muted};
}}
QLabel#swatchHex {{
  color: {text};
  font-family: monospace;
  font-size: 12px;
}}
QLabel#swatchName {{
  color: {faint};
  font-size: 11px;
}}
QLabel#wallThumb {{
  background: {field};
  border: 1px solid {border};
  border-radius: 8px;
  color: {faint};
}}
QToolButton#sectionToggle, QToolButton#sectionToggle:checked,
QToolButton#sectionToggle:hover {{
  color: {text};
  background: transparent;
  border: none;
  font-weight: 600;
  padding: 4px 2px;
}}
QWidget#scrollContent, QWidget#scrollViewport {{
  background: transparent;
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
  color: {faint};
}}
QStatusBar {{
  color: {muted};
}}
QCheckBox {{
  spacing: 8px;
}}
QTableWidget, QTableView {{
  background: {field};
  alternate-background-color: {field_alt};
  color: {text_strong};
  gridline-color: {border_soft};
  border: 1px solid {border};
  border-radius: 8px;
  selection-background-color: {selection};
  selection-color: {on_selection};
}}
QHeaderView::section {{
  background: {raised};
  color: {muted};
  border: none;
  border-bottom: 1px solid {border};
  padding: 6px 8px;
  font-weight: 600;
}}
QTableCornerButton::section {{
  background: {raised};
  border: none;
}}
QScrollBar:vertical, QScrollBar:horizontal {{
  background: transparent;
  border: none;
  margin: 0;
}}
QScrollBar:vertical {{ width: 10px; }}
QScrollBar:horizontal {{ height: 10px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
  background: {border};
  border-radius: 5px;
  min-height: 28px;
  min-width: 28px;
}}
QScrollBar::handle:hover {{
  background: {faint};
}}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
  background: none;
  border: none;
  width: 0;
  height: 0;
}}
QSlider::groove:horizontal {{
  height: 8px;
  background: {field};
  border-radius: 4px;
}}
QSlider::handle:horizontal {{
  width: 18px;
  background: {slider};
  margin: -6px 0;
  border-radius: 9px;
}}
QTextEdit {{
  background: {log_bg};
  color: {text};
  border: 1px solid {border_soft};
  border-radius: 10px;
  padding: 8px;
  selection-background-color: {selection};
  selection-color: {on_selection};
}}

/* Alerts / progress: Fusion + app QSS often leaves dialogs light while text stays
   tuned for the main window — force themed chrome + readable body copy. */
QMessageBox {{
  background-color: {raised};
}}
QMessageBox QLabel {{
  color: {text_strong};
  background-color: transparent;
}}
QMessageBox QPushButton {{
  background-color: {accent};
  color: {on_accent};
  min-width: 88px;
  padding: 8px 14px;
}}
QMessageBox QPushButton:hover {{
  background-color: {accent_hover};
}}
QDialog {{
  background-color: {card};
}}
QDialog QLabel {{
  color: {text_strong};
}}
QProgressDialog {{
  background-color: {card};
}}
QProgressDialog QLabel {{
  color: {text_strong};
}}
QProgressBar {{
  background-color: {field};
  border: 1px solid {border};
  border-radius: 6px;
  text-align: center;
  color: {text_strong};
  min-height: 22px;
}}
QProgressBar::chunk {{
  background-color: {accent};
  border-radius: 5px;
}}

QToolTip {{
  background-color: {raised};
  color: {text_strong};
  border: 1px solid {border};
  padding: 6px 8px;
}}
"""


def build_stylesheet(roles: dict[str, str] | None = None) -> str:
    """Render the stylesheet; missing roles fall back to the default dark skin."""
    merged = dict(DEFAULT_ROLES)
    if roles:
        merged.update(roles)
    return _TEMPLATE.format(**merged)


def _mix(a: RGB, b: RGB, t: float) -> str:
    """Hex of ``a`` blended toward ``b`` by ``t`` (0 = a, 1 = b)."""
    return rgb_to_hex(tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)))  # type: ignore[arg-type]


def roles_from_palette(pal: MaterialPalette) -> dict[str, str]:
    """Map Material roles onto the stylesheet slots (works for light and dark)."""
    c = pal.colors

    def h(name: str) -> str:
        return rgb_to_hex(c[name])

    on_surface = c["onSurface"]
    return {
        "bg": h("surfaceContainerLowest"),
        "pane": h("surfaceContainerLow"),
        "card": h("surfaceContainer"),
        "field": h("surfaceContainerHigh"),
        "field_alt": h("surfaceContainerHighest"),
        "raised": h("surfaceContainerHighest"),
        "tab": h("surfaceContainer"),
        "hover": h("surfaceContainerHighest"),
        "border": h("outlineVariant"),
        "border_soft": _mix(c["outlineVariant"], c["surfaceContainer"], 0.4),
        "text": h("onSurface"),
        "text_strong": h("onSurface"),
        "muted": h("onSurfaceVariant"),
        "faint": h("outline"),
        "accent": h("primary"),
        "accent_hover": _mix(c["primary"], on_surface, 0.15),
        "accent_pressed": _mix(c["primary"], c["surface"], 0.2),
        "on_accent": h("onPrimary"),
        "secondary": h("secondaryContainer"),
        "secondary_hover": _mix(c["secondaryContainer"], on_surface, 0.12),
        "on_secondary": h("onSecondaryContainer"),
        "selection": h("primaryContainer"),
        "on_selection": h("onPrimaryContainer"),
        "slider": h("primary"),
        "log_bg": h("surfaceContainerLowest"),
        "disabled_text": _mix(c["onSurface"], c["surfaceContainerHighest"], 0.62),
    }


def stylesheet_for_palette(pal: MaterialPalette | None) -> str:
    return build_stylesheet(roles_from_palette(pal) if pal is not None else None)


#: Original dark skin (used until the first palette is loaded).
APP_STYLESHEET = build_stylesheet()
