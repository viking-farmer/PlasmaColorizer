"""Primary window with Colorizer, Conky, and Log tabs."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QPoint, QSize, Qt, QThread, QTimer, QUrl
from PyQt6.QtGui import QColor, QCloseEvent, QDesktopServices, QFont, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from plasmacolorizer.conky import presets as conky_presets
from plasmacolorizer.conky import themes as conky_themes
from plasmacolorizer.conky.fetch import GeocodeHit
from plasmacolorizer.conky.weather_locations import WEATHER_PRESETS
from plasmacolorizer.conky.settings_store import (
    ConkyShortcut,
    ConkySettings,
    SHORTCUT_SETS,
    load_conky_settings,
    normalize_shortcut_set,
    save_conky_settings,
)
from plasmacolorizer.conky.templating import render_template
from plasmacolorizer.core import plasma_scheme
from plasmacolorizer.core import wallpaper as wp
from plasmacolorizer.core.app_settings import (
    AppSettings,
    load_app_settings,
    save_app_settings,
    swatch_overrides_from_tuples,
    swatch_overrides_to_tuples,
)
from plasmacolorizer.core.wallpaper_watch import (
    WALLPAPER_CHANGE_DEBOUNCE_MS,
    WALLPAPER_POLL_INTERVAL_MS,
    record_applied_wallpaper_fingerprint,
    wallpaper_fingerprint,
    wallpaper_fingerprint_for_path,
    wallpaper_watch_skipped,
)
from plasmacolorizer import wallpaper_daemon
from plasmacolorizer.core.component_colors import (
    COMPONENT_BY_ID,
    PLASMA_COMPONENTS,
    ComponentColorOverride,
    apply_component_color_overrides,
    component_tooltip,
    effective_component_rgb,
    overrides_from_settings_dict,
    overrides_to_settings_dict,
    resolve_override_rgb,
)
from plasmacolorizer.core.last_apply import last_apply_mtime_ns, read_last_apply
from plasmacolorizer.core.logger import get_logger, log_file_path
from plasmacolorizer.core.palette import (
    PALETTE_STYLES,
    MaterialPalette,
    merge_palette_color_overrides,
    normalize_palette_style,
    rgb_to_hex,
)
from plasmacolorizer.core.plasma_scheme import SchemeApplyChoices, str_to_panel_opacity_mode
from plasmacolorizer.core import terminals as terminal_backends
from plasmacolorizer.core.terminal_settings import (
    TerminalSettings,
    load_terminal_settings,
    parse_hex_rgb,
    save_terminal_settings,
)
from plasmacolorizer.ui.component_color_dialog import ComponentColorDialog
from plasmacolorizer.ui.style import stylesheet_for_palette
from plasmacolorizer.workers import (
    GeocodeSearchWorker,
    GenerateSchemeWorker,
    PreviewPaletteWorker,
    WorkerResult,
)


_SWATCH_KEYS = ("primary", "secondary", "tertiary", "surface", "onSurface")


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PlasmaColorizer")
        self.resize(QSize(900, 520))

        self._log_file = log_file_path()
        self._logger = get_logger()
        self._logger.info("MainWindow started; log file: %s", self._log_file)

        self._last_palette: MaterialPalette | None = None
        self._swatch_overrides: dict[str, tuple[int, int, int]] = {}
        self._component_overrides: dict[str, ComponentColorOverride] = {}
        self._last_wallpaper_src: str = ""
        self._thread: QThread | None = None
        self._worker: QObject | None = None
        self._busy: QProgressDialog | None = None
        self._last_wallpaper_fingerprint: str | None = None
        self._pending_wallpaper_path: str | None = None
        self._suppress_apply_dialogs = False
        # True while widgets are being built / populated from settings.json.
        # Widget signals fire during that phase and must not save a half-loaded UI.
        self._loading_settings = True

        # Timers must exist before building tabs: loading app settings toggles the
        # wallpaper-daemon checkbox, which used to call into these before init.
        self._wallpaper_debounce_timer = QTimer(self)
        self._wallpaper_debounce_timer.setSingleShot(True)
        self._wallpaper_debounce_timer.setInterval(WALLPAPER_CHANGE_DEBOUNCE_MS)
        self._wallpaper_debounce_timer.timeout.connect(self._on_wallpaper_change_debounced)

        self._wallpaper_poll_timer = QTimer(self)
        self._wallpaper_poll_timer.setInterval(WALLPAPER_POLL_INTERVAL_MS)
        self._wallpaper_poll_timer.timeout.connect(self._on_wallpaper_poll_tick)

        # Follow applies made by the background watcher (another process).
        self._last_apply_seen_ns = last_apply_mtime_ns()
        self._last_apply_timer = QTimer(self)
        self._last_apply_timer.setInterval(2000)
        self._last_apply_timer.timeout.connect(self._on_last_apply_tick)
        self._last_apply_timer.start()

        tabs = QTabWidget()
        log_tab = self._build_log_tab()
        color_tab = self._build_color_tab()
        terminal_tab = self._build_terminal_tab()
        conky_tab = self._build_conky_tab()
        tabs.addTab(color_tab, "Colorizer")
        tabs.addTab(terminal_tab, "Terminal")
        tabs.addTab(conky_tab, "Conky")
        tabs.addTab(self._troubleshoot_page, "Troubleshooting")
        tabs.addTab(log_tab, "Log")
        self.setCentralWidget(tabs)
        self._loading_settings = False
        self._update_terminal_apply_label()

        self._append_log(
            "Ready.\n"
            "  - The Plasma wallpaper is detected and previewed when the window opens.\n"
            "  - The preview updates by itself when you change the image, style, contrast or light/dark.\n"
            "  - Click Apply to write the colours; click a swatch to pin your own colour.\n"
            f"  - A detailed log is written to {self._log_file}"
        )
        if plasma_scheme.theme_plasmarc_has_breaking_sections():
            self._append_log(
                "WARN: PlasmaColorizer theme plasmarc contains opacity-breaking sections — "
                "panel Solid / Adaptive / Translucent may all look the same. "
                "Use Repair theme for panel opacity on the Colorizer tab."
            )
        self._update_panel_opacity_repair_btn()

        self._sync_wallpaper_watchers()
        self._update_daemon_status_label()

        QTimer.singleShot(0, self._startup_autodetect_preview)

    # --- Colorizer tab -------------------------------------------------
    def _build_color_tab(self) -> QWidget:
        content = QWidget()
        content.setObjectName("scrollContent")
        layout = QVBoxLayout(content)
        layout.setSpacing(14)

        # ── Wallpaper ─────────────────────────────────────────────────────
        wall_box = QGroupBox("Wallpaper")
        wall_row = QHBoxLayout(wall_box)
        wall_row.setSpacing(14)
        self._wall_thumb = QLabel()
        self._wall_thumb.setObjectName("wallThumb")
        self._wall_thumb.setFixedSize(208, 117)
        self._wall_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._wall_thumb.setText("No image")
        wall_row.addWidget(self._wall_thumb)

        wall_right = QVBoxLayout()
        self._path_display = QLineEdit()
        self._path_display.setReadOnly(True)
        self._path_display.setPlaceholderText("Detecting the Plasma wallpaper…")
        self._path_display.textChanged.connect(self._update_wallpaper_thumbnail)
        wall_right.addWidget(self._path_display)

        # The Override path is still a line edit (saved in settings), but it is
        # driven by the buttons below rather than typed into.
        self._manual_path = QLineEdit()
        self._manual_path.setVisible(False)
        self._manual_path.editingFinished.connect(self._on_override_path_changed)

        wall_btns = QHBoxLayout()
        choose_btn = QPushButton("Choose image…")
        choose_btn.setObjectName("secondary")
        choose_btn.setToolTip(
            "Use a specific image instead of the Plasma wallpaper. "
            "Automatic updates pause while an image is chosen."
        )
        choose_btn.clicked.connect(self._on_choose_override_image)
        self._use_plasma_btn = QPushButton("Use Plasma wallpaper")
        self._use_plasma_btn.setObjectName("secondary")
        self._use_plasma_btn.setToolTip("Forget the chosen image and follow the Plasma wallpaper again.")
        self._use_plasma_btn.clicked.connect(self._on_use_plasma_wallpaper)
        wall_btns.addWidget(choose_btn)
        wall_btns.addWidget(self._use_plasma_btn)
        wall_btns.addStretch(1)
        wall_btns.addWidget(QLabel("Screen"))
        self._monitor = QSpinBox()
        self._monitor.setRange(0, 16)
        self._monitor.setValue(0)
        self._monitor.setToolTip("Which screen's wallpaper to follow (0 = first screen).")
        self._monitor.valueChanged.connect(self._save_app_settings_from_ui)
        self._monitor.valueChanged.connect(self._on_palette_option_changed)
        wall_btns.addWidget(self._monitor)
        wall_right.addLayout(wall_btns)

        self._override_note = QLabel()
        self._override_note.setObjectName("hint")
        self._override_note.setWordWrap(True)
        wall_right.addWidget(self._override_note)
        wall_right.addStretch(1)
        wall_row.addLayout(wall_right, 1)
        layout.addWidget(wall_box)

        # ── Palette ───────────────────────────────────────────────────────
        pal_box = QGroupBox("Palette")
        pal_layout = QVBoxLayout(pal_box)
        pal_layout.setSpacing(10)

        sw_row = QHBoxLayout()
        sw_row.setSpacing(12)
        self._swatch_buttons: list[QToolButton] = []
        self._swatch_hex_labels: list[QLabel] = []
        for key in _SWATCH_KEYS:
            btn = QToolButton()
            btn.setFixedSize(64, 40)
            btn.setAutoRaise(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(
                f"{key} — click to open the color dialog. "
                "On Plasma, the system picker often includes a screen color dropper. "
                "Right-click to reset this swatch."
            )
            btn.clicked.connect(lambda checked=False, k=key: self._edit_swatch_color(k))
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(
                lambda pos, k=key, b=btn: self._on_swatch_context_menu(k, b.mapToGlobal(pos))
            )
            self._swatch_buttons.append(btn)
            cell = QVBoxLayout()
            cell.setSpacing(2)
            cell.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
            hex_label = QLabel("—")
            hex_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            hex_label.setObjectName("swatchHex")
            hex_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._swatch_hex_labels.append(hex_label)
            cell.addWidget(hex_label)
            name_label = QLabel(key)
            name_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            name_label.setObjectName("swatchName")
            cell.addWidget(name_label)
            sw_row.addLayout(cell)
        sw_row.addStretch(1)
        reset_sw = QPushButton("Reset swatches")
        reset_sw.setObjectName("secondary")
        reset_sw.setToolTip("Unpin all manually chosen swatch colours.")
        reset_sw.clicked.connect(self._on_reset_swatches)
        sw_row.addWidget(reset_sw, 0, Qt.AlignmentFlag.AlignTop)
        pal_layout.addLayout(sw_row)
        sw_hint = QLabel(
            "Click a swatch to pin your own colour (gold border = pinned; it stays on "
            "new wallpapers). Right-click a swatch to unpin it."
        )
        sw_hint.setObjectName("hint")
        sw_hint.setWordWrap(True)
        pal_layout.addWidget(sw_hint)

        self._quality = QSpinBox()
        self._quality.setRange(1, 10)
        self._quality.setValue(4)
        self._quality.setToolTip(
            "Pixel sampling step when extracting colours: 1 = every pixel (slowest), "
            "higher = faster. 4 is plenty for wallpapers."
        )
        self._quality.valueChanged.connect(self._on_palette_option_changed)

        self._dark_combo = QComboBox()
        self._dark_combo.addItems(["Follow KDE", "Dark", "Light"])
        self._dark_combo.currentIndexChanged.connect(self._on_palette_option_changed)

        self._style_combo = QComboBox()
        for key, (label, desc, _cls) in PALETTE_STYLES.items():
            self._style_combo.addItem(label, key)
            self._style_combo.setItemData(
                self._style_combo.count() - 1, desc, Qt.ItemDataRole.ToolTipRole,
            )
        self._style_combo.setToolTip(
            "How the wallpaper colour is turned into a palette. Tonal spot is muted; "
            "Vibrant and Content keep much more of the wallpaper's colour."
        )

        contrast_row = QHBoxLayout()
        self._contrast_slider = QSlider(Qt.Orientation.Horizontal)
        self._contrast_slider.setRange(0, 100)
        self._contrast_slider.setValue(0)
        self._contrast_slider.setToolTip(
            "Material contrast level: 0% = standard, 50% = medium, 100% = high. "
            "Higher values push text and accents further from their backgrounds."
        )
        self._contrast_label = QLabel("0%")
        self._contrast_slider.valueChanged.connect(
            lambda v: self._contrast_label.setText(f"{v}%")
        )
        contrast_row.addWidget(self._contrast_slider, 1)
        contrast_row.addWidget(self._contrast_label)
        # Re-preview (no disk writes) so the swatches reflect the new choice.
        self._style_combo.currentIndexChanged.connect(self._on_palette_option_changed)
        self._contrast_slider.sliderReleased.connect(self._on_palette_option_changed)

        pal_form = QFormLayout()
        pal_form.addRow("Light / dark", self._dark_combo)
        pal_form.addRow("Palette style", self._style_combo)
        pal_form.addRow("Contrast", contrast_row)
        pal_layout.addLayout(pal_form)
        layout.addWidget(pal_box)

        # ── Apply ─────────────────────────────────────────────────────────
        apply_row = QHBoxLayout()
        self._apply_btn = QPushButton("Apply")
        self._apply_btn.setObjectName("primary")
        self._apply_btn.setMinimumWidth(160)
        self._apply_btn.setToolTip(
            "Write the colour scheme for the image above and refresh KDE, the panel, "
            "the terminal and running Conkys."
        )
        self._apply_btn.clicked.connect(self._on_generate)
        apply_row.addWidget(self._apply_btn)
        self._apply_status = QLabel()
        self._apply_status.setObjectName("hint")
        self._apply_status.setWordWrap(True)
        apply_row.addWidget(self._apply_status, 1)
        layout.addLayout(apply_row)

        # ── Also theme ────────────────────────────────────────────────────
        targets_box = QGroupBox("Also theme")
        targets_layout = QVBoxLayout(targets_box)
        self._apply_konsole_scheme = QCheckBox("Theme terminal on apply (Konsole)")
        self._apply_konsole_scheme.setChecked(True)
        self._apply_konsole_scheme.setToolTip(
            "Applies the palette to the terminal chosen on the Terminal tab, using the "
            "font / opacity / colour choices currently shown there."
        )
        self._apply_konsole_scheme.toggled.connect(self._save_app_settings_from_ui)
        targets_layout.addWidget(self._apply_konsole_scheme)

        self._dolphin_follow_system = QCheckBox("Dolphin follows the system colour scheme")
        self._dolphin_follow_system.setChecked(True)
        self._dolphin_follow_system.setToolTip(
            "Removes Dolphin's own colour-scheme setting so it follows the global Plasma "
            "scheme instead of a per-app pin (e.g. MaterialYouDark)."
        )
        self._dolphin_follow_system.toggled.connect(self._save_app_settings_from_ui)
        targets_layout.addWidget(self._dolphin_follow_system)

        layout.addWidget(targets_box)

        # ── Automatic updates ─────────────────────────────────────────────
        auto_box = QGroupBox("Automatic updates")
        auto_layout = QVBoxLayout(auto_box)
        self._auto_mode_combo = QComboBox()
        self._auto_mode_combo.addItem("Off — only when I click Apply", "off")
        self._auto_mode_combo.addItem("While PlasmaColorizer is open", "app")
        self._auto_mode_combo.addItem("Always — background watcher, also after login", "always")
        self._auto_mode_combo.setToolTip(
            "Re-apply automatically when the Plasma wallpaper changes. "
            "Paused while a specific image is chosen."
        )
        self._auto_mode_combo.currentIndexChanged.connect(self._on_auto_mode_changed)
        auto_form = QFormLayout()
        auto_form.addRow("When the wallpaper changes", self._auto_mode_combo)
        auto_layout.addLayout(auto_form)
        # The two checkboxes stay as the underlying state (settings, watcher
        # logic and tests use them); the combo above is the only visible control.
        self._auto_apply_wallpaper = QCheckBox("Automatically re-apply when wallpaper changes")
        self._auto_apply_wallpaper.setChecked(True)
        self._auto_apply_wallpaper.setToolTip(
            "While PlasmaColorizer is open, poll the Plasma wallpaper every 30s and run "
            "re-apply when it changes (paused while a chosen image is set)."
        )
        self._auto_apply_wallpaper.toggled.connect(self._save_app_settings_from_ui)

        self._wallpaper_daemon = QCheckBox("Run wallpaper watcher at login (background daemon)")
        self._wallpaper_daemon.setChecked(False)
        self._wallpaper_daemon.setToolTip(
            "Installs ~/.config/autostart/plasmacolorizer-daemon.desktop and polls the "
            "Plasma wallpaper every few seconds — even when this window is closed."
        )
        self._wallpaper_daemon.toggled.connect(self._on_wallpaper_daemon_toggled)

        daemon_row = QHBoxLayout()
        self._daemon_status = QLabel()
        self._daemon_status.setWordWrap(True)
        restart_daemon = QPushButton("Restart watcher")
        restart_daemon.setObjectName("secondary")
        restart_daemon.clicked.connect(self._on_restart_wallpaper_daemon)
        self._restart_watcher_btn = restart_daemon
        self._daemon_status.setObjectName("hint")
        daemon_row.addWidget(self._daemon_status, 1)
        daemon_row.addWidget(restart_daemon)
        auto_layout.addLayout(daemon_row)

        layout.addWidget(auto_box)

        # ── Advanced (collapsed) ──────────────────────────────────────────
        self._advanced_toggle = QToolButton()
        self._advanced_toggle.setObjectName("sectionToggle")
        self._advanced_toggle.setText("Advanced")
        self._advanced_toggle.setCheckable(True)
        self._advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self._advanced_toggle.setAutoRaise(True)
        layout.addWidget(self._advanced_toggle)
        self._advanced_box = QGroupBox()
        adv_layout = QVBoxLayout(self._advanced_box)
        adv_layout.setSpacing(10)
        map_form = QFormLayout()
        map_form.addRow("Quantizer quality", self._quality)
        self._accent_combo = QComboBox()
        for label, key in (
            ("Primary (default)", "primary"),
            ("Secondary", "secondary"),
            ("Tertiary", "tertiary"),
            ("Primary fixed", "primaryFixed"),
        ):
            self._accent_combo.addItem(label, key)
        self._accent_combo.setToolTip(
            "Which Material color becomes the global Plasma accent and replaces "
            "the usual primary / primaryDim / onPrimary roles in the scheme."
        )

        self._emphasis_combo = QComboBox()
        for label, key in (
            ("Secondary (default)", "secondary"),
            ("Tertiary", "tertiary"),
            ("Primary", "primary"),
        ):
            self._emphasis_combo.addItem(label, key)
        self._emphasis_combo.setToolTip(
            "Replaces neutral / positive foreground tokens that normally use secondary."
        )

        self._links_combo = QComboBox()
        self._links_combo.addItem("Default (link + visited differ)", None)
        for label, key in (
            ("Tertiary", "tertiary"),
            ("Primary", "primary"),
            ("Secondary", "secondary"),
            ("Primary fixed", "primaryFixed"),
        ):
            self._links_combo.addItem(f"Unify links: {label}", key)
        self._links_combo.setToolTip(
            "Default keeps KDE view link colors as in the built-in mapping. "
            "Unify sets both visited and link text to the chosen Material color."
        )

        map_form.addRow("Plasma / KDE accent", self._accent_combo)
        map_form.addRow("Neutral emphasis", self._emphasis_combo)
        map_form.addRow("Application links", self._links_combo)
        adv_layout.addLayout(map_form)

        self._component_colors_toggle = QCheckBox("Show component color overrides (optional)")
        self._component_colors_toggle.setToolTip(
            "Pin specific KDE roles (panel, launcher, selection, etc.) to palette colours or "
            "a custom pick. Automated mapping still applies everywhere you do not override."
        )
        adv_layout.addWidget(self._component_colors_toggle)

        self._component_colors_container = QWidget()
        comp_layout = QVBoxLayout(self._component_colors_container)
        comp_layout.setContentsMargins(0, 0, 0, 0)
        comp_hint = QLabel(
            "Click a swatch to pick from the generated palette or use a custom colour / screen dropper. "
            "Overrides persist across applies; Reset returns that role to automated mapping."
        )
        comp_hint.setWordWrap(True)
        comp_layout.addWidget(comp_hint)

        self._component_buttons: dict[str, QToolButton] = {}
        self._component_reset_buttons: dict[str, QPushButton] = {}
        comp_form = QFormLayout()
        for comp in PLASMA_COMPONENTS:
            row = QHBoxLayout()
            btn = QToolButton()
            btn.setMinimumSize(48, 28)
            btn.setAutoRaise(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, cid=comp.id: self._edit_component_color(cid))
            self._component_buttons[comp.id] = btn
            row.addWidget(btn)
            reset = QPushButton("Reset")
            reset.setObjectName("secondary")
            reset.setMaximumWidth(72)
            reset.setEnabled(False)
            reset.clicked.connect(lambda checked=False, cid=comp.id: self._reset_component_color(cid))
            self._component_reset_buttons[comp.id] = reset
            row.addWidget(reset)
            row.addStretch(1)
            comp_form.addRow(comp.label, row)
        comp_layout.addLayout(comp_form)

        reset_all_comp = QPushButton("Reset all component overrides")
        reset_all_comp.setObjectName("secondary")
        reset_all_comp.clicked.connect(self._reset_all_component_colors)
        comp_layout.addWidget(reset_all_comp)
        self._component_colors_container.setVisible(False)
        self._component_colors_toggle.toggled.connect(self._component_colors_container.setVisible)
        adv_layout.addWidget(self._component_colors_container)

        self._plasma_strong_panel_tint = QCheckBox("Strong panel tint (primaryContainer backgrounds)")
        self._plasma_strong_panel_tint.setToolTip(
            "Tints the KDE taskbar / panel background toward the palette primary container colour "
            "so applied colours are more visible than the default neutral surface tones."
        )
        adv_layout.addWidget(self._plasma_strong_panel_tint)

        self._advanced_box.setVisible(False)
        self._advanced_toggle.toggled.connect(self._advanced_box.setVisible)
        self._advanced_toggle.toggled.connect(
            lambda on: self._advanced_toggle.setArrowType(
                Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow
            )
        )
        layout.addWidget(self._advanced_box)
        layout.addStretch(1)

        # ── Troubleshooting tab (built here: settings load needs its widgets) ─
        self._troubleshoot_page = QWidget()
        trouble_layout = QVBoxLayout(self._troubleshoot_page)
        trouble_layout.setSpacing(14)
        trouble_box = QGroupBox("Panel opacity")
        trouble_box_layout = QVBoxLayout(trouble_box)
        self._plasma_panel_opacity_combo = QComboBox()
        for label, mode in (
            ("Solid (recommended)", "opaque"),
            ("Adaptive (opaque when window touches panel)", "adaptive"),
            ("Translucent (wallpaper shows through)", "translucent"),
        ):
            self._plasma_panel_opacity_combo.addItem(label, mode)
        self._plasma_panel_opacity_combo.setToolTip(
            "Plasma 6 panel opacity mode (not partial alpha like Conky). "
            "Solid keeps scheme colours visible on the taskbar. "
            "Translucent can make a dark panel look like it vanished. "
            "Changes are saved without restarting plasmashell (safe mode)."
        )
        self._plasma_panel_opacity_combo.currentIndexChanged.connect(
            self._on_plasma_panel_opacity_mode_changed,
        )
        opacity_form = QFormLayout()
        opacity_form.addRow("Panel opacity", self._plasma_panel_opacity_combo)
        trouble_box_layout.addLayout(opacity_form)

        opacity_diag_row = QHBoxLayout()
        self._panel_opacity_diagnose_btn = QPushButton("Diagnose panel opacity")
        self._panel_opacity_diagnose_btn.setObjectName("secondary")
        self._panel_opacity_diagnose_btn.setToolTip(
            "Run checks on plasmashellrc, live panel state, Plasma Style plasmarc, "
            "competing tools, and KWin blur."
        )
        self._panel_opacity_diagnose_btn.clicked.connect(self._on_diagnose_panel_opacity)
        self._panel_opacity_repair_btn = QPushButton("Repair theme for panel opacity")
        self._panel_opacity_repair_btn.setObjectName("secondary")
        self._panel_opacity_repair_btn.setToolTip(
            "Remove opacity-breaking sections from the PlasmaColorizer theme plasmarc. "
            "Does not restart plasmashell unless you ask it to."
        )
        self._panel_opacity_repair_btn.clicked.connect(self._on_repair_panel_opacity)
        opacity_diag_row.addWidget(self._panel_opacity_diagnose_btn)
        opacity_diag_row.addWidget(self._panel_opacity_repair_btn)
        opacity_diag_row.addStretch(1)
        trouble_box_layout.addLayout(opacity_diag_row)

        plasma_opacity_hint = QLabel(
            "Prefer <b>Solid</b>. Adaptive/Translucent can make a dark Material You panel "
            "look missing even though plasmashell is still running. "
            "Modes are saved to plasmashellrc without auto-restarting the shell."
        )
        plasma_opacity_hint.setWordWrap(True)
        plasma_opacity_hint.setTextFormat(Qt.TextFormat.RichText)
        trouble_box_layout.addWidget(plasma_opacity_hint)

        trouble_layout.addWidget(trouble_box)
        shell_box = QGroupBox("Plasma shell")
        shell_layout = QVBoxLayout(shell_box)
        shell_hint = QLabel(
            "Colours apply live without restarting Plasma. Only use these if the panel "
            "looks wrong or the desktop stopped responding."
        )
        shell_hint.setObjectName("hint")
        shell_hint.setWordWrap(True)
        shell_layout.addWidget(shell_hint)
        trouble_recover = QPushButton("Recover Plasma desktop")
        trouble_recover.setObjectName("secondary")
        trouble_recover.setToolTip(
            "Emergency: stop all PlasmaColorizer Conky panels, disable Conky login autostart, "
            "stop the wallpaper watcher, and restart plasmashell if it is missing. "
            "Does not change colour schemes."
        )
        trouble_recover.clicked.connect(self._conky_recover_desktop_clicked)
        shell_layout.addWidget(trouble_recover, 0, Qt.AlignmentFlag.AlignLeft)
        trouble_layout.addWidget(shell_box)
        self._restart_plasma = QCheckBox(
            "Restart Plasma shell afterward (optional; brief flicker — can break the desktop)"
        )
        self._restart_plasma.setChecked(False)
        self._restart_plasma.setToolTip(
            "Soft apply (plasma-apply-colorscheme + DBus) is enough for most updates and is safe.\n\n"
            "A full plasmashell restart reloads panel/Kickoff caches, but quitting the shell "
            "via kquitapp has left Plasma dead on this machine when systemd's "
            "plasma-plasmashell.service (--no-respawn) did not recover. "
            "Prefer leaving this unchecked; use Recover Plasma desktop if the shell dies."
        )
        shell_layout.addWidget(self._restart_plasma)

        trouble_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.viewport().setObjectName("scrollViewport")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(content)
        wrap = QWidget()
        wrap_layout = QVBoxLayout(wrap)
        wrap_layout.setContentsMargins(0, 0, 0, 0)
        wrap_layout.addWidget(scroll)

        self._clear_swatches()
        self._load_app_settings_to_ui()
        self._update_component_color_swatches()
        return wrap

    def _build_log_tab(self) -> QWidget:
        wrap = QWidget()
        layout = QVBoxLayout(wrap)
        hint = QLabel(
            f"Session log (also written to <code>{self._log_file}</code>). "
            "Open this tab during long apply runs."
        )
        hint.setWordWrap(True)
        hint.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(hint)
        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(300)
        layout.addWidget(self._log, 1)
        open_btn = QPushButton("Open log file")
        open_btn.setObjectName("secondary")
        open_btn.clicked.connect(self._on_open_log_file)
        layout.addWidget(open_btn)
        return wrap

    def _on_open_log_file(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._log_file)))

    def _update_panel_opacity_repair_btn(self) -> None:
        if hasattr(self, "_panel_opacity_repair_btn"):
            self._panel_opacity_repair_btn.setEnabled(plasma_scheme.theme_plasmarc_needs_repair())

    def _on_diagnose_panel_opacity(self) -> None:
        diagnostics = plasma_scheme.run_panel_opacity_diagnostics(self._app_settings_from_ui())
        self._append_log("Panel opacity diagnostics:")
        for line in plasma_scheme.format_panel_opacity_diagnostics(diagnostics):
            self._append_log(f"  {line}")
        self._update_panel_opacity_repair_btn()
        failures = [
            d for d in diagnostics
            if d.severity == plasma_scheme.DiagnosticSeverity.FAIL
        ]
        if failures:
            QMessageBox.warning(
                self,
                "Panel opacity issue detected",
                "Diagnostics found problems that can block visible panel opacity modes:\n\n- "
                + "\n\n- ".join(d.message for d in failures)
                + "\n\nUse Repair theme for panel opacity if needed, then re-test Solid vs Translucent.",
            )

    def _on_repair_panel_opacity(self) -> None:
        self._append_log("Repairing PlasmaColorizer theme for panel opacity…")
        try:
            ok, msg = plasma_scheme.repair_plasma_theme_for_panel_opacity()
            self._append_log(msg)
            if not ok:
                self._append_log(
                    "Repair completed with errors — check the log. "
                    "If needed: systemctl --user restart plasma-plasmashell.service",
                )
        except OSError as exc:
            self._append_log(f"Repair failed: {exc}")
            return
        self._on_diagnose_panel_opacity()

    def _plasma_panel_opacity_mode_from_ui(self) -> str:
        mode = self._plasma_panel_opacity_combo.currentData()
        return str(mode) if mode else "opaque"

    def _set_plasma_panel_opacity_combo(self, mode: str) -> None:
        target = mode.strip().lower()
        self._plasma_panel_opacity_combo.blockSignals(True)
        for i in range(self._plasma_panel_opacity_combo.count()):
            if self._plasma_panel_opacity_combo.itemData(i) == target:
                self._plasma_panel_opacity_combo.setCurrentIndex(i)
                break
        self._plasma_panel_opacity_combo.blockSignals(False)

    def _on_plasma_panel_opacity_mode_changed(self, _index: int) -> None:
        mode = str_to_panel_opacity_mode(self._plasma_panel_opacity_mode_from_ui())
        mode_name = plasma_scheme.panel_opacity_mode_to_str(mode)
        if mode_name == "translucent":
            reply = QMessageBox.warning(
                self,
                "Translucent panel",
                "Translucent mode can make a dark panel look like it disappeared "
                "(wallpaper shows through), even though Plasma is still running.\n\n"
                "Prefer Solid unless you specifically want see-through panels.\n\n"
                "Continue with Translucent?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                self._set_plasma_panel_opacity_combo("opaque")
                return
        self._save_app_settings_from_ui()
        self._append_log(
            f"Applying panel opacity → {mode_name} ({int(mode)})…",
        )
        try:
            ok, msg = plasma_scheme.apply_plasma_panel_opacity_live(mode)
            self._append_log(msg)
            if not ok:
                self._append_log(
                    "Panel opacity was saved to plasmashellrc. "
                    "If the look did not change, run once: "
                    "systemctl --user restart plasma-plasmashell.service",
                )
        except OSError as exc:
            self._append_log(f"Panel opacity apply failed: {exc}")

        overriders = plasma_scheme.detect_competing_panel_tools()
        if overriders:
            for note in overriders:
                self._append_log(f"Note: {note}")
            QMessageBox.warning(
                self,
                "Panel opacity may be overridden",
                "PlasmaColorizer applied the panel opacity mode, but another tool is painting "
                "your panel background, so the change may not be visible:\n\n- "
                + "\n\n- ".join(overriders)
                + "\n\nDisable or pause that tool, then try the opacity mode again.",
            )
        self._update_panel_opacity_repair_btn()

    def _load_app_settings_to_ui(self) -> None:
        app = load_app_settings()
        sys_mode = plasma_scheme.read_plasma_panel_opacity_mode()
        mode = app.plasma_panel_opacity_mode
        if sys_mode is not None:
            mode = plasma_scheme.panel_opacity_mode_to_str(sys_mode)
        self._plasma_strong_panel_tint.setChecked(app.plasma_strong_panel_tint)
        self._set_plasma_panel_opacity_combo(mode)
        self._component_overrides = overrides_from_settings_dict(app.plasma_component_colors)
        if self._component_overrides:
            self._component_colors_toggle.setChecked(True)
        self._apply_konsole_scheme.setChecked(app.apply_konsole_scheme)
        self._dolphin_follow_system.setChecked(app.dolphin_follow_system_colorscheme)
        self._auto_apply_wallpaper.blockSignals(True)
        self._auto_apply_wallpaper.setChecked(app.auto_apply_on_wallpaper_change)
        self._auto_apply_wallpaper.blockSignals(False)
        self._wallpaper_daemon.blockSignals(True)
        self._wallpaper_daemon.setChecked(app.wallpaper_daemon_enabled)
        self._wallpaper_daemon.blockSignals(False)
        self._monitor.setValue(app.wallpaper_monitor)
        self._quality.setValue(app.quantizer_quality)
        self._set_combo_data(self._style_combo, normalize_palette_style(app.palette_style))
        self._swatch_overrides = swatch_overrides_to_tuples(app.palette_swatch_overrides)
        self._manual_path.setText(app.wallpaper_override_path)
        self._update_override_ui()
        self._contrast_slider.setValue(int(round(app.palette_contrast * 100)))
        self._set_dark_mode_combo(app.dark_mode)
        self._set_combo_data(self._accent_combo, app.scheme_accent)
        self._set_combo_data(self._emphasis_combo, app.scheme_emphasis)
        if app.scheme_links:
            self._set_combo_data(self._links_combo, app.scheme_links)
        else:
            self._links_combo.setCurrentIndex(0)
        self._restart_plasma.setChecked(app.restart_plasma_after_apply)
        self._sync_auto_mode_combo()

    def _set_dark_mode_combo(self, mode: str) -> None:
        key = (mode or "follow").strip().lower()
        idx = {"follow": 0, "dark": 1, "light": 2}.get(key, 0)
        self._dark_combo.setCurrentIndex(idx)

    def _dark_mode_from_ui(self) -> str:
        idx = self._dark_combo.currentIndex()
        if idx == 1:
            return "dark"
        if idx == 2:
            return "light"
        return "follow"

    def _set_combo_data(self, combo: QComboBox, value: str) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i)
                return

    def _palette_style_from_ui(self) -> str:
        return normalize_palette_style(str(self._style_combo.currentData() or ""))

    def _scheme_links_from_ui(self) -> str:
        data = self._links_combo.currentData()
        return data if isinstance(data, str) else ""

    def _app_settings_from_ui(self) -> AppSettings:
        prev = load_app_settings()
        return AppSettings(
            plasma_fallback_theme_id=prev.plasma_fallback_theme_id,
            plasma_panel_opacity_mode=self._plasma_panel_opacity_mode_from_ui(),
            plasma_strong_panel_tint=self._plasma_strong_panel_tint.isChecked(),
            plasma_component_colors=overrides_to_settings_dict(self._component_overrides),
            apply_konsole_scheme=self._apply_konsole_scheme.isChecked(),
            dolphin_follow_system_colorscheme=self._dolphin_follow_system.isChecked(),
            auto_apply_on_wallpaper_change=self._auto_apply_wallpaper.isChecked(),
            wallpaper_daemon_enabled=self._wallpaper_daemon.isChecked(),
            wallpaper_daemon_poll_interval_s=prev.wallpaper_daemon_poll_interval_s,
            wallpaper_monitor=self._monitor.value(),
            quantizer_quality=self._quality.value(),
            palette_style=self._palette_style_from_ui(),
            palette_contrast=self._contrast_slider.value() / 100.0,
            palette_swatch_overrides=swatch_overrides_from_tuples(self._swatch_overrides),
            wallpaper_override_path=self._manual_path.text().strip(),
            dark_mode=self._dark_mode_from_ui(),
            scheme_accent=str(self._accent_combo.currentData() or "primary"),
            scheme_emphasis=str(self._emphasis_combo.currentData() or "secondary"),
            scheme_links=self._scheme_links_from_ui(),
            restart_plasma_after_apply=self._restart_plasma.isChecked(),
            # Owned by the apply pipeline / daemon, never edited in the UI.
            last_applied_wallpaper_fingerprint=prev.last_applied_wallpaper_fingerprint,
        )

    def _save_app_settings_from_ui(self) -> None:
        if getattr(self, "_loading_settings", False):
            return
        save_app_settings(self._app_settings_from_ui())

    def _sync_wallpaper_watchers(self) -> None:
        if not hasattr(self, "_wallpaper_poll_timer"):
            return
        app = load_app_settings()
        if app.wallpaper_daemon_enabled and app.auto_apply_on_wallpaper_change:
            self._wallpaper_poll_timer.stop()
            self._ensure_wallpaper_daemon_running()
        elif app.auto_apply_on_wallpaper_change:
            if not self._wallpaper_poll_timer.isActive():
                self._wallpaper_poll_timer.start()
        else:
            self._wallpaper_poll_timer.stop()

    def _ensure_wallpaper_daemon_running(self) -> None:
        if not self._wallpaper_daemon.isChecked():
            return
        wallpaper_daemon.install_autostart()
        if wallpaper_daemon.is_daemon_running():
            return
        import subprocess
        import sys

        try:
            subprocess.Popen(
                [sys.executable, "-m", "plasmacolorizer.wallpaper_daemon"],
                env=os.environ.copy(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            self._logger.warning("Could not start wallpaper daemon: %s", exc)

    def _update_daemon_status_label(self) -> None:
        mode = self._auto_mode_from_checks()
        paused = bool(self._manual_path.text().strip())
        if mode == "off":
            text = "Colours change only when you click Apply."
        elif mode == "app":
            text = "Checks the wallpaper every 30 s while this window is open."
        else:
            running = wallpaper_daemon.is_daemon_running()
            autostart = wallpaper_daemon.autostart_installed()
            text = (
                ("Background watcher is running" if running else "Background watcher is NOT running")
                + (" and starts at login." if autostart else "; login autostart is missing.")
            )
        if mode != "off" and paused:
            text += " Paused while a chosen image is set."
        self._daemon_status.setText(text)
        if hasattr(self, "_restart_watcher_btn"):
            self._restart_watcher_btn.setVisible(mode == "always")

    def _on_wallpaper_daemon_toggled(self, enabled: bool) -> None:
        self._save_app_settings_from_ui()
        if not hasattr(self, "_wallpaper_poll_timer"):
            self._update_daemon_status_label()
            return
        if enabled:
            wallpaper_daemon.install_autostart()
            self._ensure_wallpaper_daemon_running()
            self._wallpaper_poll_timer.stop()
        else:
            wallpaper_daemon.stop_daemon()
            wallpaper_daemon.uninstall_autostart()
            if self._auto_apply_wallpaper.isChecked():
                self._wallpaper_poll_timer.start()
        self._update_daemon_status_label()

    def _on_restart_wallpaper_daemon(self) -> None:
        self._save_app_settings_from_ui()
        if wallpaper_daemon.stop_daemon() and not wallpaper_daemon.wait_for_daemon_exit():
            self._append_log("WARN: old wallpaper watcher did not exit within 8s.")
        if self._wallpaper_daemon.isChecked():
            self._ensure_wallpaper_daemon_running()
        self._update_daemon_status_label()
        self._append_log("Wallpaper watcher restarted.")

    def _dark_choice(self) -> bool | None:
        idx = self._dark_combo.currentIndex()
        return None if idx == 0 else (True if idx == 1 else False)

    def _scheme_choices(self) -> SchemeApplyChoices:
        ac = self._accent_combo.currentData()
        em = self._emphasis_combo.currentData()
        li = self._links_combo.currentData()
        return SchemeApplyChoices(
            accent=str(ac) if ac is not None else "primary",
            emphasis=str(em) if em is not None else "secondary",
            links=li if isinstance(li, str) else None,
            strong_panel_tint=self._plasma_strong_panel_tint.isChecked(),
        )

    def _apply_app_theme(self) -> None:
        """Restyle the app's own interior from the palette shown in the swatches."""
        app = QApplication.instance()
        if app is None or not self.isVisible():
            return  # showEvent applies it once the window is on screen
        qss = stylesheet_for_palette(self._effective_palette())
        if qss != getattr(self, "_applied_qss", None):
            app.setStyleSheet(qss)
            self._applied_qss = qss

    def _effective_palette(self) -> MaterialPalette | None:
        if self._last_palette is None:
            return None
        return merge_palette_color_overrides(self._last_palette, self._swatch_overrides)

    def _clear_swatches(self) -> None:
        """Blank the swatch buttons (no palette yet). Pinned colours are kept."""
        for lbl in getattr(self, "_swatch_hex_labels", []):
            lbl.setText("—")
        for btn in self._swatch_buttons:
            btn.setToolTip("")
            btn.setStyleSheet(
                "QToolButton { background: #2a2a32; border: 1px solid #444; border-radius: 6px; }"
            )

    def _update_palette_swatches(self, pal: MaterialPalette | None = None) -> None:
        base = pal if pal is not None else self._last_palette
        if base is None:
            self._clear_swatches()
            return
        eff = merge_palette_color_overrides(base, self._swatch_overrides)
        for key, btn in zip(_SWATCH_KEYS, self._swatch_buttons, strict=True):
            rgb = eff.colors.get(key, (40, 40, 48))
            hx = rgb_to_hex(rgb)
            border = "#c9a227" if key in self._swatch_overrides else "#555"
            btn.setToolTip(
                f"{key}  {hx}"
                + ("  (manual)" if key in self._swatch_overrides else "  — click to edit")
            )
            btn.setStyleSheet(
                f"QToolButton {{ background-color: {hx}; border: 2px solid {border}; "
                "border-radius: 6px; }"
            )
        for key, lbl in zip(_SWATCH_KEYS, getattr(self, "_swatch_hex_labels", []), strict=False):
            lbl.setText(rgb_to_hex(eff.colors.get(key, (40, 40, 48))))

    def _refresh_color_previews(self, pal: MaterialPalette | None = None) -> None:
        self._update_palette_swatches(pal)
        self._update_component_color_swatches()
        self._apply_app_theme()
        if hasattr(self, "_term_preview"):
            self._term_update_preview()

    def _effective_scheme_sections(self) -> dict[str, dict[str, str]] | None:
        eff = self._effective_palette()
        if eff is None:
            return None
        sections = plasma_scheme.build_color_sections(eff, self._scheme_choices())
        return apply_component_color_overrides(
            sections,
            self._component_overrides,
            palette=eff,
        )

    def _update_component_color_swatches(self) -> None:
        eff = self._effective_palette()
        sections = None
        if eff is not None:
            sections = plasma_scheme.build_color_sections(eff, self._scheme_choices())
        for comp in PLASMA_COMPONENTS:
            btn = self._component_buttons.get(comp.id)
            reset = self._component_reset_buttons.get(comp.id)
            if btn is None:
                continue
            override = self._component_overrides.get(comp.id)
            if override is not None and eff is not None:
                rgb = resolve_override_rgb(override, eff)
            elif sections is not None and eff is not None:
                rgb = effective_component_rgb(comp.id, sections, eff)
            else:
                rgb = None
            if rgb is None:
                btn.setStyleSheet(
                    "QToolButton { background: #2a2a32; border: 1px solid #444; border-radius: 6px; }"
                )
                btn.setToolTip(component_tooltip(comp.id, sections=sections, palette=eff, override=override))
            else:
                hx = rgb_to_hex(rgb)
                border = "#c9a227" if override is not None else "#555"
                btn.setStyleSheet(
                    f"QToolButton {{ background-color: {hx}; border: 2px solid {border}; "
                    "border-radius: 6px; }"
                )
                btn.setToolTip(component_tooltip(comp.id, sections=sections, palette=eff, override=override))
            if reset is not None:
                reset.setEnabled(override is not None)

    def _edit_component_color(self, comp_id: str) -> None:
        comp = COMPONENT_BY_ID.get(comp_id)
        eff = self._effective_palette()
        if comp is None or eff is None:
            QMessageBox.information(
                self,
                "Component colors",
                "No palette yet — it appears as soon as the wallpaper is detected, or use Choose image….",
            )
            return
        dlg = ComponentColorDialog(
            self,
            component=comp,
            palette=eff,
            current=self._component_overrides.get(comp_id),
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dlg.selected_override()
        if chosen is None:
            return
        self._component_overrides[comp_id] = chosen
        self._save_app_settings_from_ui()
        self._update_component_color_swatches()
        self._append_log(f"Component override: {comp.label} ({chosen.source})")

    def _reset_component_color(self, comp_id: str) -> None:
        if comp_id not in self._component_overrides:
            return
        comp = COMPONENT_BY_ID.get(comp_id)
        del self._component_overrides[comp_id]
        self._save_app_settings_from_ui()
        self._update_component_color_swatches()
        label = comp.label if comp else comp_id
        self._append_log(f"Component {label} reset to automated mapping.")

    def _reset_all_component_colors(self) -> None:
        if not self._component_overrides:
            return
        self._component_overrides.clear()
        self._save_app_settings_from_ui()
        self._update_component_color_swatches()
        self._append_log("All component colour overrides cleared.")

    def _edit_swatch_color(self, key: str) -> None:
        eff = self._effective_palette()
        if eff is None:
            QMessageBox.information(
                self,
                "Swatches",
                "No palette yet — it appears as soon as the wallpaper is detected, or use Choose image….",
            )
            return
        r, g, b = eff.colors.get(key, (128, 128, 128))
        initial = QColor(r, g, b)
        chosen = QColorDialog.getColor(initial, self, f"Choose color — {key}")
        if not chosen.isValid():
            return
        self._swatch_overrides[key] = (chosen.red(), chosen.green(), chosen.blue())
        self._save_app_settings_from_ui()
        self._refresh_color_previews()
        self._append_log(f"Swatch override {key}={rgb_to_hex(self._swatch_overrides[key])}")

    def _on_swatch_context_menu(self, key: str, global_pos: QPoint) -> None:
        menu = QMenu(self)
        reset_one = menu.addAction(f"Reset “{key}” to generated")
        chosen = menu.exec(global_pos)
        if chosen is reset_one and key in self._swatch_overrides:
            del self._swatch_overrides[key]
            self._save_app_settings_from_ui()
            self._refresh_color_previews()
            self._append_log(f"Swatch {key} reset to generated palette.")

    def _on_reset_swatches(self) -> None:
        if not self._swatch_overrides:
            return
        self._swatch_overrides.clear()
        self._save_app_settings_from_ui()
        if self._last_palette is not None:
            self._refresh_color_previews(self._last_palette)
        else:
            self._clear_swatches()
            self._update_component_color_swatches()
        self._append_log("All swatch overrides cleared.")

    def _set_color_tab_busy(self, running: bool) -> None:
        self._apply_btn.setEnabled(not running)
        if running:
            self._set_apply_status("Working…")

    def _append_log(self, msg: str) -> None:
        self._log.append(msg)
        self._logger.info(msg)

    def _resolve_wallpaper_path(self, *, silent: bool = False) -> str | None:
        """Resolve the image path on the main thread (DBus must not run on worker thread)."""
        manual = self._manual_path.text().strip()
        if manual:
            if not Path(manual).is_file():
                msg = f"Override path not found: {manual}"
                if silent:
                    self._append_log(msg)
                else:
                    QMessageBox.warning(self, "Wallpaper", msg)
                return None
            self._last_wallpaper_src = manual
            return manual

        # No override: always ask Plasma, so a wallpaper change since the last
        # Detect / Preview is picked up instead of re-applying a stale path.
        try:
            p = wp.current_wallpaper_image_path(self._monitor.value())
            self._last_wallpaper_src = p
            return p
        except Exception as exc:  # noqa: BLE001
            if silent:
                self._append_log(
                    f"Could not autodetect wallpaper via Plasma DBus ({exc}). "
                    "Use Choose image… to pick one."
                )
            else:
                QMessageBox.warning(
                    self,
                    "Wallpaper",
                    f"Could not detect wallpaper via Plasma DBus.\n\n{exc}\n\n"
                    "Set the Override field to an explicit image path and try again.",
                )
            return None

    def _startup_autodetect_preview(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        src = self._resolve_wallpaper_path(silent=True)
        if src is None:
            return
        self._path_display.setText(src)
        self._append_log(f"Startup: autodetected wallpaper ({src}).")
        self._last_wallpaper_fingerprint = wallpaper_fingerprint_for_path(src)
        self._start_preview_palette(src)

    def _on_wallpaper_poll_tick(self) -> None:
        if wallpaper_watch_skipped(self._manual_path.text()):
            return
        if self._thread is not None and self._thread.isRunning():
            return
        fp = wallpaper_fingerprint(self._monitor.value())
        if fp is None:
            return
        if self._last_wallpaper_fingerprint is None:
            self._last_wallpaper_fingerprint = fp
            return
        if fp == self._last_wallpaper_fingerprint:
            return
        try:
            path = wp.current_wallpaper_image_path(self._monitor.value())
        except (FileNotFoundError, OSError):
            return
        self._pending_wallpaper_path = path
        self._wallpaper_debounce_timer.start()

    def _on_wallpaper_change_debounced(self) -> None:
        path = self._pending_wallpaper_path
        self._pending_wallpaper_path = None
        if not path:
            return
        fp = wallpaper_fingerprint_for_path(path)
        if fp == self._last_wallpaper_fingerprint:
            return
        self._last_wallpaper_fingerprint = fp
        self._path_display.setText(path)
        self._last_wallpaper_src = path
        self._append_log(f"[auto] Wallpaper changed: {path}")
        if not self._auto_apply_wallpaper.isChecked():
            self._append_log("[auto] Automatic updates are off — click Apply to use it.")
            return
        if self._thread is not None and self._thread.isRunning():
            self._append_log("[auto] Worker busy — will not queue another apply.")
            return
        self._append_log("[auto] Re-applying palette for new wallpaper…")
        self._suppress_apply_dialogs = True
        self._on_generate()
        if self._thread is None or not self._thread.isRunning():
            self._suppress_apply_dialogs = False  # didn't start; don't hide the next manual result

    def _start_preview_palette(self, src: str) -> None:
        if self._thread is not None and self._thread.isRunning():
            self._append_log("Already running.")
            return
        self._path_display.setText(src)
        self._last_wallpaper_src = src
        self._set_color_tab_busy(True)
        self._append_log("Preview: quantizing and building Material You palette…")

        thread = QThread(self)
        worker = PreviewPaletteWorker(
            src_path=src,
            style=self._palette_style_from_ui(),
            contrast=self._contrast_slider.value() / 100.0,
            dark=self._dark_choice(),
            quality=self._quality.value(),
        )
        self._thread = thread
        self._worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._append_log, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._on_preview_worker_finished, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._on_worker_failed, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)
        thread.start()

    def _on_override_path_changed(self) -> None:
        if getattr(self, "_loading_settings", False):
            return
        self._update_override_ui()
        self._save_app_settings_from_ui()
        self._update_daemon_status_label()
        path = self._manual_path.text().strip()
        if path:
            self._append_log(
                f"Override set: {path} — automatic wallpaper re-apply is paused until you clear it."
            )

    def _on_clear_override(self) -> None:
        had = bool(self._manual_path.text().strip())
        self._manual_path.clear()
        self._save_app_settings_from_ui()
        self._update_daemon_status_label()
        if had:
            self._append_log("Override cleared — following the Plasma wallpaper again.")
            # The in-app watcher compares against this; force a fresh look.
            self._last_wallpaper_fingerprint = None

    def _on_last_apply_tick(self) -> None:
        mtime = last_apply_mtime_ns()
        if mtime is None or mtime == self._last_apply_seen_ns:
            return
        if self._thread is not None and self._thread.isRunning():
            return  # look again after our own work finishes
        self._last_apply_seen_ns = mtime
        rec = read_last_apply()
        if rec is None or rec.pid == os.getpid():
            return
        self._last_palette = rec.base_palette
        self._last_wallpaper_src = rec.src
        self._path_display.setText(rec.src)
        self._last_wallpaper_fingerprint = wallpaper_fingerprint_for_path(rec.src)
        self._refresh_color_previews(rec.base_palette)
        self._append_log(f"[watcher] Background watcher applied {rec.src}; swatches updated.")
        self._set_apply_status(
            f"Applied by the background watcher at {time.strftime('%H:%M', time.localtime(rec.timestamp))}."
        )

    def _on_palette_option_changed(self, *_args: object) -> None:
        """Any input to the palette changed: save, then re-preview shortly after."""
        if getattr(self, "_loading_settings", False):
            return
        self._save_app_settings_from_ui()
        if not hasattr(self, "_preview_debounce"):
            self._preview_debounce = QTimer(self)
            self._preview_debounce.setSingleShot(True)
            self._preview_debounce.setInterval(300)
            self._preview_debounce.timeout.connect(self._run_debounced_preview)
        self._preview_debounce.start()

    def _run_debounced_preview(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            self._preview_debounce.start()  # try again once the worker is done
            return
        src = self._resolve_wallpaper_path(silent=True)
        if src:
            self._start_preview_palette(src)

    # --- wallpaper card / apply status / automatic updates -------------------

    def _set_apply_status(self, text: str) -> None:
        if hasattr(self, "_apply_status"):
            self._apply_status.setText(text)

    def _update_wallpaper_thumbnail(self, path: str) -> None:
        pix = QPixmap(path) if path and Path(path).is_file() else QPixmap()
        if pix.isNull():
            self._wall_thumb.setPixmap(QPixmap())
            self._wall_thumb.setText("No image")
            return
        size = self._wall_thumb.size()
        scaled = pix.scaled(
            size,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - size.width()) // 2)
        y = max(0, (scaled.height() - size.height()) // 2)
        self._wall_thumb.setPixmap(scaled.copy(x, y, size.width(), size.height()))

    def _update_override_ui(self) -> None:
        override = self._manual_path.text().strip()
        self._use_plasma_btn.setEnabled(bool(override))
        if override:
            self._override_note.setText(
                f"Using a chosen image ({Path(override).name}). "
                "Automatic updates are paused until you switch back to the Plasma wallpaper."
            )
        else:
            self._override_note.setText("Following the Plasma wallpaper.")

    def _on_choose_override_image(self) -> None:
        start = self._manual_path.text().strip() or self._path_display.text().strip()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose an image",
            str(Path(start).parent) if start else str(Path.home() / "Pictures"),
            "Images (*.png *.jpg *.jpeg *.webp *.avif *.bmp *.jxl)",
        )
        if not path:
            return
        self._manual_path.setText(path)
        self._on_override_path_changed()
        self._update_override_ui()
        self._on_palette_option_changed()

    def _on_use_plasma_wallpaper(self) -> None:
        self._on_clear_override()
        self._update_override_ui()
        self._on_palette_option_changed()

    def _auto_mode_from_checks(self) -> str:
        if not self._auto_apply_wallpaper.isChecked():
            return "off"
        return "always" if self._wallpaper_daemon.isChecked() else "app"

    def _sync_auto_mode_combo(self) -> None:
        mode = self._auto_mode_from_checks()
        self._auto_mode_combo.blockSignals(True)
        self._set_combo_data(self._auto_mode_combo, mode)
        self._auto_mode_combo.blockSignals(False)

    def _on_auto_mode_changed(self, *_args: object) -> None:
        if getattr(self, "_loading_settings", False):
            return
        mode = str(self._auto_mode_combo.currentData() or "off")
        # Drive the underlying checkboxes; their own handlers save settings and
        # start / stop the background watcher.
        self._auto_apply_wallpaper.setChecked(mode != "off")
        self._wallpaper_daemon.setChecked(mode == "always")
        self._sync_wallpaper_watchers()
        self._update_daemon_status_label()

    def _on_preview_worker_finished(self, mpl_obj: object) -> None:
        pal = mpl_obj
        if not isinstance(pal, MaterialPalette):
            self._append_log("Preview finished with unexpected payload.")
            return
        self._last_palette = pal
        self._refresh_color_previews(pal)
        pri = pal.colors.get("primary", (0, 0, 0))
        self._append_log(
            f"Preview ready: primary={rgb_to_hex(pri)}, dark={pal.is_dark}. "
            "Click Apply to use it."
        )
        self._set_apply_status("Preview ready — click Apply to use these colours.")
        if self._swatch_overrides:
            self._append_log(
                f"{len(self._swatch_overrides)} pinned swatch colour(s) stay on top "
                "(gold border) — right-click a swatch or Reset swatches to unpin."
            )

    def _close_busy(self) -> None:
        if self._busy is not None:
            self._busy.close()
            self._busy.deleteLater()
            self._busy = None

    def _on_generate(self) -> None:
        if self._thread and self._thread.isRunning():
            self._append_log("Already running.")
            return

        src = self._resolve_wallpaper_path()
        if src is None:
            return
        self._path_display.setText(src)
        self._last_wallpaper_src = src

        self._set_color_tab_busy(True)
        self._save_app_settings_from_ui()
        self._save_terminal_settings_for_apply()
        self._append_log("Generating: quantize, build palette, write .colors, update kdeglobals.")
        self._set_apply_status("Applying…")

        thread = QThread(self)  # parented -> stays alive with MainWindow
        worker = GenerateSchemeWorker(
            src_path=src,
            style=self._palette_style_from_ui(),
            contrast=self._contrast_slider.value() / 100.0,
            dark=self._dark_choice(),
            quality=self._quality.value(),
            choices=self._scheme_choices(),
            swatch_overrides=dict(self._swatch_overrides),
            app_settings=self._app_settings_from_ui(),
            restart_plasma=self._restart_plasma.isChecked(),
        )
        # CRITICAL: keep strong references to BOTH thread and worker. Without
        # self._worker, the local `worker` is garbage-collected the moment
        # _on_generate returns and thread.started fires a slot on a dead
        # PyObject -> the worker never runs and the QThread stays alive
        # forever, blocking app shutdown.
        self._thread = thread
        self._worker = worker

        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._append_log, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._on_worker_failed, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)

        thread.start()

    def _on_thread_finished(self) -> None:
        self._set_color_tab_busy(False)
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None
        if self._thread is not None:
            self._thread.deleteLater()
            self._thread = None

    def _on_worker_finished(self, payload: object) -> None:
        self._close_busy()
        result: WorkerResult = payload  # type: ignore[assignment]
        base = result.base_palette or result.palette
        self._last_palette = base
        self._path_display.setText(str(result.src))
        self._refresh_color_previews(base)
        self._update_component_color_swatches()
        pri = result.palette.colors.get("primary", (0, 0, 0))
        self._append_log(f"Palette ready: primary={rgb_to_hex(pri)}, dark={result.palette.is_dark}")

        if not result.apply_ok:
            self._append_log(f"Apply error: {result.apply_error}")
            self._set_apply_status("Apply failed — see the Log tab.")
            if not self._suppress_apply_dialogs:
                QMessageBox.warning(
                    self,
                    "PlasmaColorizer",
                    f"Scheme file was written to:\n{result.scheme_path}\n\n"
                    f"But colors could not be written to ~/.config/kdeglobals:\n{result.apply_error}\n\n"
                    "Open System Settings -> Appearance -> Colors and pick "
                    f"\"{plasma_scheme.SCHEME_FILE_STEM}\" manually.",
                )
            self._suppress_apply_dialogs = False
            return

        if result.konsole_error:
            self._append_log(f"Konsole theming: {result.konsole_error}")
        if result.dolphin_error:
            self._append_log(f"Dolphin theming: {result.dolphin_error}")
        elif getattr(result, "dolphin_note", ""):
            self._append_log(f"Dolphin: {result.dolphin_note}")

        # The live refresh (plasma-apply-colorscheme, KWin, optional plasmashell
        # restart, Conky) already ran on the worker thread; its lines are in the log.
        app = self._app_settings_from_ui()
        for note in plasma_scheme.collect_apply_diagnostics(app):
            self._append_log(f"Note: {note}")
        if result.restart_requested and not result.restarted:
            self._append_log(
                "WARN: plasmashell restart failed — run: "
                "systemctl --user start plasma-plasmashell.service"
                "  or: plasmacolorizer-recover"
            )
        self._refresh_conky_status_labels()

        self._save_app_settings_from_ui()
        try:
            self._last_wallpaper_fingerprint = wallpaper_fingerprint_for_path(str(result.src))
            record_applied_wallpaper_fingerprint(str(result.src))
        except OSError:
            pass
        self._ensure_wallpaper_daemon_running()
        self._sync_wallpaper_watchers()
        self._update_daemon_status_label()

        when = time.strftime("%H:%M")
        if self._suppress_apply_dialogs:
            self._suppress_apply_dialogs = False
            if result.notify_ok:
                self._append_log("[auto] Palette re-applied for new wallpaper.")
                self._set_apply_status(f"Re-applied automatically for a new wallpaper at {when}.")
            return

        if result.notify_ok:
            msg = f"Applied at {when}."
            if result.restarted:
                msg += " Plasma shell was restarted."
            self._set_apply_status(msg)
            self.statusBar().showMessage("Colours applied.", 6000)
        else:
            self._set_apply_status("Saved, but the live refresh failed — see the Log tab.")
            QMessageBox.warning(
                self,
                "PlasmaColorizer",
                f"Colors were saved to:\n{result.kdeglobals_path}\n\n"
                "But the live refresh did not succeed — see the Log tab.\n"
                "Logging out and back in will load the new colours.",
            )

    def _on_worker_failed(self, message: str) -> None:
        self._close_busy()
        self._append_log(f"Error: {message}")
        self._set_apply_status("Something went wrong — see the Log tab.")
        if self._suppress_apply_dialogs:
            self._suppress_apply_dialogs = False  # automatic re-apply: log only
            return
        QMessageBox.critical(self, "PlasmaColorizer", message)

    # ----------------------------------------------------------- shutdown

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt API)
        super().showEvent(event)
        self._apply_app_theme()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt API)
        """Make sure background threads do not keep the process alive."""
        if hasattr(self, "_wallpaper_poll_timer"):
            self._wallpaper_poll_timer.stop()
        if hasattr(self, "_wallpaper_debounce_timer"):
            self._wallpaper_debounce_timer.stop()
        if hasattr(self, "_last_apply_timer"):
            self._last_apply_timer.stop()
        thread = self._thread
        if thread is not None and thread.isRunning():
            # Never kill a worker mid-apply (it may be writing kdeglobals or
            # restarting plasmashell). Hide now; close once it finishes.
            self._logger.info("closeEvent: apply still running; closing when it finishes")
            if not getattr(self, "_close_when_idle", False):
                self._close_when_idle = True
                thread.finished.connect(self.close)
            self.hide()
            event.ignore()
            return
        self._logger.info("closeEvent: accepting close")
        super().closeEvent(event)

    # --- Terminal tab --------------------------------------------------
    def _build_terminal_tab(self) -> QWidget:
        self._term_overrides: dict[str, str] = {
            "background": "",
            "foreground": "",
            "accent": "",
        }

        wrap = QWidget()
        root = QVBoxLayout(wrap)

        intro = QLabel(
            "Theme your terminal from the current wallpaper palette. Colors follow "
            "the Colorizer tab automatically; the controls below let you tweak the "
            "font, transparency, and pin specific colors. <b>Konsole</b> is the KDE "
            "default; other terminals appear here when they're installed."
        )
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.TextFormat.RichText)
        root.addWidget(intro)

        term_box = QGroupBox("Terminal")
        term_form = QFormLayout()
        self._term_combo = QComboBox()
        installed = set(terminal_backends.installed_terminals())
        for tid, backend in terminal_backends.TERMINALS.items():
            is_here = tid in installed
            label = backend.label if is_here else f"{backend.label}  (not installed)"
            self._term_combo.addItem(label, tid)
            if not is_here and tid != "konsole":
                idx = self._term_combo.count() - 1
                model = self._term_combo.model()
                model.item(idx).setEnabled(False)
        self._term_combo.currentIndexChanged.connect(self._term_update_preview)
        self._term_combo.currentIndexChanged.connect(self._update_terminal_apply_label)
        term_form.addRow("Terminal", self._term_combo)
        term_box.setLayout(term_form)
        root.addWidget(term_box)

        appearance = QGroupBox("Font && transparency")
        appearance_form = QFormLayout()

        self._term_font_enabled = QCheckBox("Use a custom font")
        self._term_font_enabled.toggled.connect(self._on_term_font_toggled)
        appearance_form.addRow("", self._term_font_enabled)

        self._term_font_combo = QFontComboBox()
        self._term_font_combo.setFontFilters(QFontComboBox.FontFilter.MonospacedFonts)
        self._term_font_combo.currentFontChanged.connect(self._term_update_preview)
        appearance_form.addRow("Font family", self._term_font_combo)

        self._term_font_size = QDoubleSpinBox()
        self._term_font_size.setRange(5.0, 72.0)
        self._term_font_size.setDecimals(1)
        self._term_font_size.setSingleStep(0.5)
        self._term_font_size.setValue(11.0)
        self._term_font_size.valueChanged.connect(self._term_update_preview)
        appearance_form.addRow("Font size", self._term_font_size)

        self._term_bold_intense = QCheckBox(
            "Use bright colors for bold text (BoldIntenseColors)"
        )
        self._term_bold_intense.setChecked(True)
        self._term_bold_intense.toggled.connect(self._term_update_preview)
        appearance_form.addRow("", self._term_bold_intense)

        self._term_opacity = QSlider(Qt.Orientation.Horizontal)
        self._term_opacity.setRange(0, 100)
        self._term_opacity.setValue(100)
        self._term_opacity.setToolTip(
            "Terminal background opacity. 100% is solid; lower values let the "
            "wallpaper show through (needs a compositor)."
        )
        self._term_opacity_label = QLabel("100%")
        self._term_opacity_label.setMinimumWidth(44)
        self._term_opacity.valueChanged.connect(self._on_term_opacity_changed)
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(self._term_opacity, 1)
        opacity_row.addWidget(self._term_opacity_label)
        appearance_form.addRow("Background opacity", opacity_row)
        appearance.setLayout(appearance_form)
        root.addWidget(appearance)

        colors = QGroupBox("Color overrides")
        colors_layout = QVBoxLayout()
        ch = QLabel(
            "Leave these off to derive every color from the wallpaper. Turn one on "
            "to pin a specific background, text, or accent (cursor) color."
        )
        ch.setWordWrap(True)
        colors_layout.addWidget(ch)

        self._term_color_checks: dict[str, QCheckBox] = {}
        self._term_color_buttons: dict[str, QToolButton] = {}
        for key, label in (
            ("background", "Background"),
            ("foreground", "Text"),
            ("accent", "Accent / cursor"),
        ):
            row = QHBoxLayout()
            check = QCheckBox(f"Custom {label.lower()}")
            check.toggled.connect(lambda _c, k=key: self._on_term_override_toggled(k))
            btn = QToolButton()
            btn.setFixedSize(QSize(48, 24))
            btn.setToolTip(f"Click to choose the {label.lower()} color")
            btn.clicked.connect(lambda _c=False, k=key: self._term_pick_color(k))
            self._term_color_checks[key] = check
            self._term_color_buttons[key] = btn
            row.addWidget(check)
            row.addWidget(btn)
            row.addStretch(1)
            colors_layout.addLayout(row)
        colors.setLayout(colors_layout)
        root.addWidget(colors)

        preview_box = QGroupBox("Preview")
        preview_layout = QVBoxLayout()
        self._term_preview = QTextEdit()
        self._term_preview.setReadOnly(True)
        self._term_preview.setMinimumHeight(150)
        preview_layout.addWidget(self._term_preview)
        preview_box.setLayout(preview_layout)
        root.addWidget(preview_box)

        btn_row = QHBoxLayout()
        apply_btn = QPushButton("Apply to terminal")
        apply_btn.setToolTip("Write the scheme and reload the selected terminal now.")
        apply_btn.clicked.connect(self._term_apply_clicked)
        reset_btn = QPushButton("Reset to defaults")
        reset_btn.setObjectName("secondary")
        reset_btn.clicked.connect(self._term_reset_clicked)
        btn_row.addWidget(apply_btn)
        btn_row.addWidget(reset_btn)
        # Settings save automatically on change (see _schedule_term_autosave).
        btn_row.addStretch(1)
        root.addLayout(btn_row)
        root.addStretch(1)

        self._term_load_into_fields(load_terminal_settings())
        return wrap

    def _combo_select_data(self, combo: QComboBox, value: str) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i)
                return

    def _term_load_into_fields(self, s: TerminalSettings) -> None:
        widgets = (
            self._term_combo,
            self._term_font_enabled,
            self._term_font_combo,
            self._term_font_size,
            self._term_bold_intense,
            self._term_opacity,
        )
        for w in widgets:
            w.blockSignals(True)
        try:
            self._combo_select_data(self._term_combo, s.terminal_id)
            has_font = bool(s.font_family)
            self._term_font_enabled.setChecked(has_font)
            if has_font:
                self._term_font_combo.setCurrentFont(QFont(s.font_family))
            self._term_font_combo.setEnabled(has_font)
            self._term_font_size.setValue(float(s.font_size))
            self._term_bold_intense.setChecked(bool(s.bold_intense))
            pct = max(0, min(100, round(float(s.opacity) * 100)))
            self._term_opacity.setValue(pct)
            self._term_opacity_label.setText(f"{pct}%")
            self._term_overrides = {
                "background": s.background_override,
                "foreground": s.foreground_override,
                "accent": s.accent_override,
            }
        finally:
            for w in widgets:
                w.blockSignals(False)
        for key, value in self._term_overrides.items():
            check = self._term_color_checks[key]
            check.blockSignals(True)
            check.setChecked(bool(value))
            check.blockSignals(False)
            self._term_color_buttons[key].setEnabled(bool(value))
        self._refresh_term_color_buttons()
        self._term_update_preview()

    def _on_term_font_toggled(self, checked: bool) -> None:
        self._term_font_combo.setEnabled(checked)
        self._term_update_preview()

    def _on_term_opacity_changed(self, value: int) -> None:
        self._term_opacity_label.setText(f"{value}%")
        self._term_update_preview()

    def _on_term_override_toggled(self, key: str) -> None:
        checked = self._term_color_checks[key].isChecked()
        self._term_color_buttons[key].setEnabled(checked)
        if not checked:
            self._term_overrides[key] = ""
        elif not self._term_overrides.get(key):
            # Seed the override from the current effective color so the picker starts there.
            self._term_overrides[key] = self._term_effective_hex(key) or "#1e1e28"
        self._refresh_term_color_buttons()
        self._term_update_preview()

    def _term_effective_hex(self, key: str) -> str:
        pal = self._effective_palette()
        if pal is None:
            return ""
        colors = terminal_backends.resolve_terminal_colors(
            pal, self._term_settings_from_fields()
        )
        rgb = {
            "background": colors.background,
            "foreground": colors.foreground,
            "accent": colors.cursor,
        }[key]
        return rgb_to_hex(rgb)

    def _term_pick_color(self, key: str) -> None:
        current = self._term_overrides.get(key) or self._term_effective_hex(key) or "#1e1e28"
        rgb = parse_hex_rgb(current) or (30, 30, 40)
        chosen = QColorDialog.getColor(
            QColor(*rgb), self, f"Choose {key} color"
        )
        if not chosen.isValid():
            return
        self._term_overrides[key] = chosen.name()
        self._term_color_checks[key].setChecked(True)
        self._term_color_buttons[key].setEnabled(True)
        self._refresh_term_color_buttons()
        self._term_update_preview()

    def _refresh_term_color_buttons(self) -> None:
        for key, btn in self._term_color_buttons.items():
            hexv = self._term_overrides.get(key) or self._term_effective_hex(key)
            if hexv:
                btn.setStyleSheet(
                    f"QToolButton {{ background-color: {hexv}; "
                    "border: 1px solid #555; border-radius: 4px; }"
                )
                btn.setToolTip(f"{key}: {hexv}")
            else:
                btn.setStyleSheet(
                    "QToolButton { background: #2a2a32; border: 1px solid #444; "
                    "border-radius: 4px; }"
                )

    def _save_terminal_settings_for_apply(self) -> None:
        """Applies theme the terminal from saved settings; make them match the tab."""
        if self._apply_konsole_scheme.isChecked() and hasattr(self, "_term_combo"):
            save_terminal_settings(self._term_settings_from_fields())

    def _update_terminal_apply_label(self, *_args: object) -> None:
        if not hasattr(self, "_term_combo"):
            return
        label = self._term_combo.currentText().split(" (")[0] or "Konsole"
        self._apply_konsole_scheme.setText(f"Theme terminal on apply ({label})")

    def _term_settings_from_fields(self) -> TerminalSettings:
        font_family = ""
        if self._term_font_enabled.isChecked():
            font_family = self._term_font_combo.currentFont().family()
        return TerminalSettings(
            terminal_id=str(self._term_combo.currentData() or "konsole"),
            font_family=font_family,
            font_size=float(self._term_font_size.value()),
            bold_intense=bool(self._term_bold_intense.isChecked()),
            background_override=self._term_overrides.get("background", ""),
            foreground_override=self._term_overrides.get("foreground", ""),
            accent_override=self._term_overrides.get("accent", ""),
            opacity=self._term_opacity.value() / 100.0,
        )

    def _schedule_term_autosave(self) -> None:
        if getattr(self, "_loading_settings", False):
            return
        if not hasattr(self, "_term_autosave_timer"):
            self._term_autosave_timer = QTimer(self)
            self._term_autosave_timer.setSingleShot(True)
            self._term_autosave_timer.setInterval(500)
            self._term_autosave_timer.timeout.connect(
                lambda: save_terminal_settings(self._term_settings_from_fields())
            )
        self._term_autosave_timer.start()

    def _term_update_preview(self, *_args) -> None:
        if not hasattr(self, "_term_preview"):
            return
        self._schedule_term_autosave()
        self._refresh_term_color_buttons()
        pal = self._effective_palette()
        if pal is None:
            self._term_preview.setHtml(
                "<i>Generate a palette on the Colorizer tab to preview the terminal.</i>"
            )
            return
        settings = self._term_settings_from_fields()
        colors = terminal_backends.resolve_terminal_colors(pal, settings)
        bg = rgb_to_hex(colors.background)
        fg = rgb_to_hex(colors.foreground)
        cursor = rgb_to_hex(colors.cursor)
        family = colors.font_family or "monospace"
        size = colors.font_size

        def swatches(row: list) -> str:
            return "".join(
                f'<span style="color:{rgb_to_hex(c)}">&#9608;&#9608; </span>' for c in row
            )

        green = rgb_to_hex(colors.normal[2])
        blue = rgb_to_hex(colors.normal[4])
        bright_blue = rgb_to_hex(colors.bright[4])
        html = (
            f'<div style="background-color:{bg}; color:{fg}; padding:10px; '
            f'font-family:\'{family}\'; font-size:{size:g}pt; border-radius:6px;">'
            f'<div><span style="color:{green}">user@host</span>'
            f'<span style="color:{fg}">:</span>'
            f'<span style="color:{blue}">~/projects</span>'
            f'<span style="color:{cursor}">$</span> ls --color<br>'
            f'{swatches(colors.normal)}<br>{swatches(colors.bright)}</div>'
            f'<div style="color:{fg}">The quick brown fox — normal text</div>'
            f'<div style="color:{bright_blue}"><b>Bold / bright accent line</b></div>'
            f'</div>'
        )
        self._term_preview.setHtml(html)

    def _term_apply_clicked(self) -> None:
        pal = self._require_palette()
        if pal is None:
            return
        settings = self._term_settings_from_fields()
        save_terminal_settings(settings)
        backend = terminal_backends.TERMINALS.get(settings.terminal_id)
        if backend is not None and settings.terminal_id != "konsole" and not backend.is_installed():
            QMessageBox.warning(
                self,
                "Terminal",
                f"{backend.label} is not installed.",
            )
            return
        ok, msg = terminal_backends.apply_terminal_theme(pal, settings)
        self._append_log(f"Terminal apply: {msg}")
        if ok:
            self.statusBar().showMessage("Terminal colours applied.", 6000)
        else:
            QMessageBox.warning(self, "Terminal", f"Apply reported a problem:\n{msg}")

    def _term_save_clicked(self) -> None:
        settings = self._term_settings_from_fields()
        path = save_terminal_settings(settings)
        self._append_log(f"Terminal settings saved to {path}")
        self.statusBar().showMessage(f"Terminal settings saved to {path}", 6000)

    def _term_reset_clicked(self) -> None:
        self._term_load_into_fields(TerminalSettings())

    # --- Conky tab -----------------------------------------------------
    def _build_conky_tab(self) -> QWidget:
        content = QWidget()
        content.setObjectName("scrollContent")
        root = QVBoxLayout(content)
        root.setSpacing(14)

        bin_path = conky_presets.conky_binary()
        if not bin_path:
            miss = QLabel(
                "<b>conky</b> was not found in <code>PATH</code>. Install the <code>conky</code> package "
                "to use bundled presets; custom template preview still works."
            )
            miss.setWordWrap(True)
            miss.setTextFormat(Qt.TextFormat.RichText)
            root.addWidget(miss)

        # ── Panels ────────────────────────────────────────────────────────
        panels = QGroupBox("Panels")
        panels_layout = QVBoxLayout(panels)
        panels_hint = QLabel(
            "Start the panels you want; each picks its colours from the Colorizer tab. "
            "Panels sit below your windows, so they show on an uncovered desktop."
        )
        panels_hint.setObjectName("hint")
        panels_hint.setWordWrap(True)
        panels_layout.addWidget(panels_hint)
        self._conky_esv_key = QLineEdit()
        self._conky_esv_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._conky_esv_key.setPlaceholderText("Crossway API token (api.esv.org)")
        self._conky_weather_preset = QComboBox()
        self._conky_weather_preset.addItem("Custom — edit city or coordinates below", None)
        for hit in WEATHER_PRESETS:
            self._conky_weather_preset.addItem(hit.label, hit)
        self._conky_weather_preset.setMinimumWidth(320)
        self._conky_weather_preset.currentIndexChanged.connect(self._on_weather_preset_changed)

        self._conky_weather_search_btn = QPushButton("Search Open-Meteo…")
        self._conky_weather_search_btn.setObjectName("secondary")
        self._conky_weather_search_btn.setToolTip(
            "Search the same geocoding database Open-Meteo uses on their site."
        )
        self._conky_weather_search_btn.clicked.connect(self._on_weather_open_meteo_search_clicked)

        quick_row = QHBoxLayout()
        quick_row.addWidget(self._conky_weather_preset, 1)
        quick_row.addWidget(self._conky_weather_search_btn)

        self._conky_weather_city = QLineEdit()
        self._conky_weather_city.setPlaceholderText("City text for geocoding, or set coordinates")
        self._conky_weather_city.textChanged.connect(self._on_weather_location_manual_edit)
        self._conky_weather_latlon = QLineEdit()
        self._conky_weather_latlon.setPlaceholderText("Optional: lat, lon (used with city if both set)")
        self._conky_weather_latlon.textChanged.connect(self._on_weather_location_manual_edit)

        self._conky_weather_temp_unit = QComboBox()
        self._conky_weather_temp_unit.addItem("Celsius (°C)", False)
        self._conky_weather_temp_unit.addItem("Fahrenheit (°F)", True)
        self._conky_weather_temp_unit.setToolTip("Open-Meteo forecast temperature unit for the Weather preset.")

        self._conky_system_stats_style = QComboBox()
        self._conky_system_stats_style.addItem("Text — percentages only", "text")
        self._conky_system_stats_style.addItem("Bar — CPU & RAM bars", "bar")
        self._conky_system_stats_style.addItem("Graph — CPU & RAM history", "graph")
        self._conky_system_stats_style.setToolTip(
            'How the bundled "System" preset draws CPU and RAM. '
            "Running panels update automatically."
        )

        self._conky_theme_combo = QComboBox()
        for theme in conky_themes.theme_choices():
            self._conky_theme_combo.addItem(theme.label, theme.theme_id)
        self._conky_theme_combo.setToolTip(
            "Bundled visual style for all Conky presets. Themes change fonts, section "
            "headings, dividers, and (for the System preset) whether CPU/RAM are drawn "
            "as text, bars, or graphs. Palette colors are unchanged."
        )
        self._conky_theme_combo.currentIndexChanged.connect(self._on_conky_theme_changed)

        self._conky_window_mode = QComboBox()
        self._conky_window_mode.addItem(
            "Normal + below (visible on Plasma — recommended)", "normal_below"
        )
        self._conky_window_mode.addItem(
            "Desktop layer (often invisible under Plasma wallpaper)", "desktop"
        )
        self._conky_window_mode.setToolTip(
            "How bundled Conky windows attach to Plasma.\n\n"
            "Normal + below: visible above the wallpaper, under other windows. "
            "Recommended on Plasma Wayland.\n\n"
            "Desktop layer: sits under plasmashell's wallpaper surface — Conky "
            "keeps running but the panel looks like it died. Avoid on Plasma."
        )

        self._conky_panel_transparency = QSlider(Qt.Orientation.Horizontal)
        self._conky_panel_transparency.setRange(0, 100)
        self._conky_panel_transparency.setValue(25)
        self._conky_panel_transparency.setTickPosition(QSlider.TickPosition.TicksBelow)
        self._conky_panel_transparency.setTickInterval(25)
        self._conky_panel_transparency.setToolTip(
            "Real ARGB transparency for bundled Conky panels. "
            "0% = solid surface, 100% = fully see-through (only the text/widgets remain). "
            "Panels run as ``normal`` windows pinned below everything so KWin tracks "
            "damage events properly (no ghosting under window overlap) while still "
            "keeping every real application window above them."
        )
        self._conky_panel_transparency_label = QLabel("25%")
        self._conky_panel_transparency_label.setMinimumWidth(40)
        self._conky_panel_transparency.valueChanged.connect(
            self._on_panel_transparency_changed,
        )
        transparency_row = QHBoxLayout()
        transparency_row.addWidget(self._conky_panel_transparency, 1)
        transparency_row.addWidget(self._conky_panel_transparency_label)

        self._conky_status_labels = {}
        self._conky_position_combos: dict[str, QComboBox] = {}
        for pid, meta in conky_presets.PRESETS.items():
            row = QHBoxLayout()
            row.addWidget(QLabel(meta.title), 1)
            pos_combo = QComboBox()
            pos_combo.setMinimumWidth(132)
            pos_combo.setToolTip(
                "Screen corner / edge for this panel (3×3 grid). A running panel moves right away."
            )
            for align_key, grid_label in conky_presets.CONKY_GRID_ALIGNMENTS:
                pos_combo.addItem(grid_label, userData=align_key)
            self._conky_position_combos[pid] = pos_combo
            row.addWidget(pos_combo)
            st = QLabel("—")
            st.setMinimumWidth(72)
            self._conky_status_labels[pid] = st
            row.addWidget(st)
            b_start = QPushButton("Start")
            b_start.setObjectName("secondary")
            b_start.clicked.connect(lambda _c=False, p=pid: self._conky_start_preset(p))
            b_stop = QPushButton("Stop")
            b_stop.setObjectName("secondary")
            b_stop.clicked.connect(lambda _c=False, p=pid: self._conky_stop_preset(p))
            row.addWidget(b_start)
            row.addWidget(b_stop)
            panels_layout.addLayout(row)

        apply_row = QHBoxLayout()
        apply_colors = QPushButton("Refresh running panels")
        apply_colors.setObjectName("secondary")
        apply_colors.setToolTip(
            "Re-render every panel from the current palette and restart the running ones."
        )
        apply_colors.clicked.connect(self._conky_apply_colors_clicked)
        stop_all = QPushButton("Stop all")
        stop_all.setObjectName("secondary")
        stop_all.clicked.connect(self._conky_stop_all_clicked)
        apply_row.addWidget(apply_colors)
        apply_row.addWidget(stop_all)
        apply_row.addStretch(1)
        panels_layout.addLayout(apply_row)
        self._conky_autostart_check = QCheckBox(
            "Auto-start running Conkys at login (remember last state)"
        )
        self._conky_autostart_check.setToolTip(
            "Installs ~/.config/autostart/plasmacolorizer-conky.desktop. "
            "On login it spawns whichever bundled presets were running in your last session, "
            "using the last rendered configs in ~/.local/share/plasmacolorizer/conky/rendered/."
        )
        self._conky_autostart_check.toggled.connect(self._on_conky_autostart_toggled)
        panels_layout.addWidget(self._conky_autostart_check)

        root.addWidget(panels)

        # ── Appearance ────────────────────────────────────────────────────
        look = QGroupBox("Appearance")
        look_form = QFormLayout(look)
        look_form.addRow("Theme", self._conky_theme_combo)
        look_form.addRow("System panel: CPU / RAM", self._conky_system_stats_style)
        look_form.addRow("Background transparency", transparency_row)
        look_form.addRow("Window placement", self._conky_window_mode)
        root.addWidget(look)

        # ── Data sources ──────────────────────────────────────────────────
        data = QGroupBox("Data sources")
        data_layout = QVBoxLayout(data)
        data_form = QFormLayout()
        data_form.addRow("ESV API key (Verse)", self._conky_esv_key)
        data_form.addRow("Weather place", quick_row)
        data_form.addRow("Weather city", self._conky_weather_city)
        data_form.addRow("Weather lat, lon", self._conky_weather_latlon)
        data_form.addRow("Temperature", self._conky_weather_temp_unit)
        data_layout.addLayout(data_form)
        data_hint = QLabel(
            "Verse text comes from the ESV API (api.esv.org — Crossway terms apply). "
            "Weather comes from Open-Meteo (open-meteo.com), no key needed."
        )
        data_hint.setObjectName("hint")
        data_hint.setWordWrap(True)
        data_layout.addWidget(data_hint)
        root.addWidget(data)

        # ── Shortcuts widget ──────────────────────────────────────────────
        root.addWidget(self._build_conky_shortcuts_group())

        # ── Custom template (advanced, collapsed) ─────────────────────────
        self._conky_adv_toggle = QToolButton()
        self._conky_adv_toggle.setObjectName("sectionToggle")
        self._conky_adv_toggle.setText("Custom template (advanced)")
        self._conky_adv_toggle.setCheckable(True)
        self._conky_adv_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._conky_adv_toggle.setArrowType(Qt.ArrowType.RightArrow)
        root.addWidget(self._conky_adv_toggle)
        self._conky_adv_box = QWidget()
        adv_layout = QVBoxLayout(self._conky_adv_box)
        adv_layout.setContentsMargins(0, 0, 0, 0)
        custom = QGroupBox("Custom template")
        custom_layout = QVBoxLayout()
        ch = QLabel(
            "Use <code>{{token}}</code> (e.g. <code>{{primary}}</code>, "
            "<code>{{on_surface}}</code>). Filled from the current effective palette."
        )
        ch.setWordWrap(True)
        ch.setTextFormat(Qt.TextFormat.RichText)
        custom_layout.addWidget(ch)

        grid = QFormLayout()
        self._conky_in = QLineEdit()
        self._conky_out = QLineEdit()
        browse_in = QPushButton("Browse…")
        browse_in.setObjectName("secondary")
        browse_in.clicked.connect(self._pick_conky_in)
        browse_out = QPushButton("Browse…")
        browse_out.setObjectName("secondary")
        browse_out.clicked.connect(self._pick_conky_out)

        in_row = QHBoxLayout()
        in_row.addWidget(self._conky_in, 1)
        in_row.addWidget(browse_in)
        out_row = QHBoxLayout()
        out_row.addWidget(self._conky_out, 1)
        out_row.addWidget(browse_out)

        grid.addRow("Template file", in_row)
        grid.addRow("Output file", out_row)
        custom_layout.addLayout(grid)

        btn_row = QHBoxLayout()
        preview_btn = QPushButton("Preview render")
        preview_btn.clicked.connect(self._conky_preview)
        save_btn = QPushButton("Save rendered")
        save_btn.clicked.connect(self._conky_save)
        btn_row.addWidget(preview_btn)
        btn_row.addWidget(save_btn)
        btn_row.addStretch(1)
        custom_layout.addLayout(btn_row)

        custom.setLayout(custom_layout)
        adv_layout.addWidget(custom)

        preview_box = QGroupBox("Preview")
        pv_layout = QVBoxLayout()
        scroll = QScrollArea()
        scroll.viewport().setObjectName("scrollViewport")
        scroll.setWidgetResizable(True)
        self._conky_preview = QTextEdit()
        self._conky_preview.setReadOnly(True)
        self._conky_preview.setMinimumHeight(200)
        scroll.setWidget(self._conky_preview)
        pv_layout.addWidget(scroll)
        preview_box.setLayout(pv_layout)
        adv_layout.addWidget(preview_box)

        self._conky_adv_box.setVisible(False)
        self._conky_adv_toggle.toggled.connect(self._conky_adv_box.setVisible)
        self._conky_adv_toggle.toggled.connect(
            lambda on: self._conky_adv_toggle.setArrowType(
                Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow
            )
        )
        root.addWidget(self._conky_adv_box)
        root.addStretch(1)

        scroll = QScrollArea()
        scroll.viewport().setObjectName("scrollViewport")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(content)
        wrap = QWidget()
        wrap_layout = QVBoxLayout(wrap)
        wrap_layout.setContentsMargins(0, 0, 0, 0)
        wrap_layout.addWidget(scroll)

        self._conky_loading = True
        self._load_conky_settings_into_fields()
        self._conky_loading = False
        self._connect_conky_autosave()
        self._refresh_conky_status_labels()
        self._conky_status_timer = QTimer(self)
        self._conky_status_timer.setInterval(2500)
        self._conky_status_timer.timeout.connect(self._refresh_conky_status_labels)
        self._conky_status_timer.start()
        return wrap

    def _build_conky_shortcuts_group(self) -> QGroupBox:
        box = QGroupBox("Shortcuts widget")
        layout = QVBoxLayout()

        set_form = QFormLayout()
        self._conky_shortcut_set_combo = QComboBox()
        for set_id, (label, _field, _defaults) in SHORTCUT_SETS.items():
            self._conky_shortcut_set_combo.addItem(label, set_id)
        self._conky_shortcut_set_combo.setToolTip(
            "Which shortcut list the Shortcuts panel shows. Each list keeps its own "
            "rows; switching updates a running Shortcuts panel right away."
        )
        self._conky_shortcut_set_combo.currentIndexChanged.connect(self._on_conky_shortcut_set_changed)
        set_form.addRow("Show on panel", self._conky_shortcut_set_combo)
        layout.addLayout(set_form)
        # Which set the table currently holds, and unsaved table edits per set.
        self._conky_shortcut_editing_set = "plasma"
        self._conky_shortcut_drafts: dict[str, list[ConkyShortcut]] = {}

        hint = QLabel(
            "Edit the rows of the list selected above, then <b>Save shortcuts</b>. "
            "A running Shortcuts panel refreshes automatically."
        )
        hint.setWordWrap(True)
        hint.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(hint)

        table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(["Action", "Shortcut"])
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(320)
        self._conky_shortcuts_table = table
        layout.addWidget(table)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("Add shortcut")
        add_btn.setObjectName("secondary")
        add_btn.clicked.connect(self._conky_shortcut_add_row)
        remove_btn = QPushButton("Remove selected")
        remove_btn.setObjectName("secondary")
        remove_btn.clicked.connect(self._conky_shortcut_remove_selected)
        up_btn = QPushButton("Move up")
        up_btn.setObjectName("secondary")
        up_btn.clicked.connect(lambda: self._conky_shortcut_move(-1))
        down_btn = QPushButton("Move down")
        down_btn.setObjectName("secondary")
        down_btn.clicked.connect(lambda: self._conky_shortcut_move(1))
        reset_btn = QPushButton("Reset to defaults")
        reset_btn.setObjectName("secondary")
        reset_btn.clicked.connect(self._conky_shortcut_reset_defaults)
        for b in (add_btn, remove_btn, up_btn, down_btn, reset_btn):
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        save_btn = QPushButton("Save shortcuts")
        save_btn.clicked.connect(self._conky_shortcuts_save_clicked)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

        box.setLayout(layout)
        return box

    def _shortcuts_into_table(self, shortcuts: list[ConkyShortcut]) -> None:
        table = self._conky_shortcuts_table
        table.setRowCount(0)
        for sc in shortcuts:
            self._conky_shortcut_append(sc.label, sc.keys)

    def _conky_shortcut_append(self, label: str, keys: str) -> None:
        table = self._conky_shortcuts_table
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(label))
        table.setItem(row, 1, QTableWidgetItem(keys))

    def _conky_shortcut_add_row(self) -> None:
        self._conky_shortcut_append("", "")
        table = self._conky_shortcuts_table
        last = table.rowCount() - 1
        table.setCurrentCell(last, 0)
        table.editItem(table.item(last, 0))

    def _conky_shortcut_remove_selected(self) -> None:
        table = self._conky_shortcuts_table
        row = table.currentRow()
        if row >= 0:
            table.removeRow(row)

    def _conky_shortcut_move(self, delta: int) -> None:
        table = self._conky_shortcuts_table
        row = table.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= table.rowCount():
            return
        rows = self._shortcuts_from_table()
        rows[row], rows[target] = rows[target], rows[row]
        self._shortcuts_into_table(rows)
        table.setCurrentCell(target, 0)

    def _conky_shortcut_reset_defaults(self) -> None:
        set_id = self._conky_shortcut_editing_set
        self._shortcuts_into_table(SHORTCUT_SETS[set_id][2]())

    def _shortcuts_from_table(self) -> list[ConkyShortcut]:
        table = self._conky_shortcuts_table
        out: list[ConkyShortcut] = []
        for row in range(table.rowCount()):
            label_item = table.item(row, 0)
            keys_item = table.item(row, 1)
            label = (label_item.text() if label_item else "").strip()
            keys = (keys_item.text() if keys_item else "").strip()
            if not label and not keys:
                continue
            out.append(ConkyShortcut(label=label, keys=keys))
        return out

    def _conky_shortcuts_save_clicked(self) -> None:
        set_id = self._conky_shortcut_editing_set
        settings = load_conky_settings()
        settings.set_shortcuts_for(set_id, self._shortcuts_from_table())
        settings.conky_shortcut_set = set_id
        path = save_conky_settings(settings)
        self._conky_shortcut_drafts.pop(set_id, None)
        rows = settings.shortcuts_for(set_id)
        self._shortcuts_into_table(rows)
        self._append_log(
            f"Conky shortcuts ({SHORTCUT_SETS[set_id][0]}) saved: {len(rows)} entries to {path}"
        )
        self._refresh_shortcuts_panel()
        self.statusBar().showMessage(f"{SHORTCUT_SETS[set_id][0]} shortcuts saved.", 6000)

    def _on_conky_shortcut_set_changed(self, *_args: object) -> None:
        """Quick switch: remember table edits, load the other list, show it on the panel."""
        new_set = normalize_shortcut_set(self._conky_shortcut_set_combo.currentData())
        old_set = self._conky_shortcut_editing_set
        if new_set == old_set:
            return
        self._conky_shortcut_drafts[old_set] = self._shortcuts_from_table()
        settings = load_conky_settings()
        self._conky_shortcut_editing_set = new_set
        self._shortcuts_into_table(
            self._conky_shortcut_drafts.get(new_set, settings.shortcuts_for(new_set))
        )
        settings.conky_shortcut_set = new_set
        save_conky_settings(settings)
        self._append_log(f"Shortcuts panel now shows: {SHORTCUT_SETS[new_set][0]}")
        self._refresh_shortcuts_panel()

    def _refresh_shortcuts_panel(self) -> None:
        """Re-render + restart the Shortcuts Conky if it is running (background thread)."""
        if not conky_presets.is_preset_running("shortcuts"):
            return
        pal = self._effective_palette()
        if pal is None:
            return
        import threading

        def _work() -> None:
            ok, msg = conky_presets.start_preset("shortcuts", pal)
            self._logger.info("Conky [shortcuts] refresh: %s", msg)

        threading.Thread(target=_work, daemon=True).start()

    def _parse_lat_lon_field(self, text: str) -> tuple[float | None, float | None]:
        t = text.strip()
        if not t:
            return None, None
        parts = [x.strip() for x in t.replace(",", " ").split() if x.strip()]
        if len(parts) != 2:
            return None, None
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            return None, None

    def _set_weather_hit_fields(self, hit: GeocodeHit) -> None:
        self._conky_weather_city.blockSignals(True)
        self._conky_weather_latlon.blockSignals(True)
        try:
            self._conky_weather_city.setText(hit.label)
            self._conky_weather_latlon.setText(f"{hit.latitude}, {hit.longitude}")
        finally:
            self._conky_weather_city.blockSignals(False)
            self._conky_weather_latlon.blockSignals(False)

    def _on_weather_preset_changed(self, idx: int) -> None:
        if idx <= 0:
            return
        hit = self._conky_weather_preset.itemData(idx)
        if not isinstance(hit, GeocodeHit):
            return
        self._set_weather_hit_fields(hit)

    def _on_weather_location_manual_edit(self) -> None:
        self._conky_weather_preset.blockSignals(True)
        try:
            self._conky_weather_preset.setCurrentIndex(0)
        finally:
            self._conky_weather_preset.blockSignals(False)

    def _sync_weather_preset_combo(self) -> None:
        lat, lon = self._parse_lat_lon_field(self._conky_weather_latlon.text())
        idx = 0
        if lat is not None and lon is not None:
            tol = 0.025
            for i, hit in enumerate(WEATHER_PRESETS, start=1):
                if abs(hit.latitude - lat) < tol and abs(hit.longitude - lon) < tol:
                    idx = i
                    break
        self._conky_weather_preset.blockSignals(True)
        try:
            self._conky_weather_preset.setCurrentIndex(idx)
        finally:
            self._conky_weather_preset.blockSignals(False)

    def _on_weather_open_meteo_search_clicked(self) -> None:
        dlg = QDialog(self)
        dlg.setMinimumWidth(460)
        dlg.setWindowTitle("Search location — Open-Meteo")
        lay = QVBoxLayout(dlg)

        hint = QLabel(
            "Uses the public "
            '<a href="https://open-meteo.com/en/docs/geocoding-api">Open-Meteo geocoding API</a> '
            "(same place index as the website). Choose a row, then <b>Use selection</b>."
        )
        hint.setWordWrap(True)
        hint.setOpenExternalLinks(True)
        hint.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(hint)

        entry = QLineEdit()
        entry.setPlaceholderText("e.g. Mannheim, 大阪, Cape Town…")
        btn_search = QPushButton("Search")
        btn_search.setObjectName("secondary")
        row = QHBoxLayout()
        row.addWidget(entry, 1)
        row.addWidget(btn_search)
        lay.addLayout(row)

        list_w = QListWidget()
        list_w.setMinimumHeight(240)
        lay.addWidget(list_w)

        def start_search() -> None:
            q = entry.text().strip()
            if not q:
                QMessageBox.information(dlg, "Search", "Enter a place name first.")
                return
            prev = getattr(dlg, "_geo_thread", None)
            if isinstance(prev, QThread) and prev.isRunning():
                return
            btn_search.setEnabled(False)
            list_w.clear()
            thread = QThread(dlg)
            worker = GeocodeSearchWorker(q)
            dlg._geo_thread = thread  # noqa: SLF001
            dlg._geo_worker = worker  # noqa: SLF001
            worker.moveToThread(thread)

            def on_fin(hits: object) -> None:
                btn_search.setEnabled(True)
                if not isinstance(hits, list):
                    hits = []
                for h in hits:
                    if not isinstance(h, GeocodeHit):
                        continue
                    it = QListWidgetItem(h.label)
                    it.setData(Qt.ItemDataRole.UserRole, h)
                    list_w.addItem(it)
                if not hits:
                    tip = QListWidgetItem("No results — try different words or enter lat/lon manually.")
                    tip.setFlags(tip.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                    list_w.addItem(tip)
                thread.quit()

            def on_fail(msg: str) -> None:
                btn_search.setEnabled(True)
                QMessageBox.warning(dlg, "Geocoding", msg)
                thread.quit()

            thread.started.connect(worker.run)
            worker.finished.connect(on_fin)
            worker.failed.connect(on_fail)
            thread.finished.connect(worker.deleteLater)
            thread.start()

        def apply_selection() -> None:
            it = list_w.currentItem()
            if it is None:
                QMessageBox.information(dlg, "Use selection", "Choose a row in the list first.")
                return
            hit = it.data(Qt.ItemDataRole.UserRole)
            if not isinstance(hit, GeocodeHit):
                return
            self._set_weather_hit_fields(hit)
            self._conky_weather_preset.blockSignals(True)
            try:
                self._conky_weather_preset.setCurrentIndex(0)
            finally:
                self._conky_weather_preset.blockSignals(False)
            dlg.accept()

        btn_search.clicked.connect(start_search)
        entry.returnPressed.connect(start_search)
        list_w.itemDoubleClicked.connect(lambda _it: apply_selection())

        bb = QDialogButtonBox()
        bb.addButton("Use selection", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton(QDialogButtonBox.StandardButton.Close)
        bb.accepted.connect(apply_selection)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)

        dlg.exec()

    def _load_conky_settings_into_fields(self) -> None:
        s = load_conky_settings()
        self._conky_esv_key.setText(s.esv_api_key)
        self._conky_weather_city.blockSignals(True)
        self._conky_weather_latlon.blockSignals(True)
        try:
            self._conky_weather_city.setText(s.weather_city)
            if s.weather_lat is not None and s.weather_lon is not None:
                self._conky_weather_latlon.setText(f"{s.weather_lat}, {s.weather_lon}")
            else:
                self._conky_weather_latlon.clear()
        finally:
            self._conky_weather_city.blockSignals(False)
            self._conky_weather_latlon.blockSignals(False)
        self._sync_weather_preset_combo()
        self._conky_weather_temp_unit.setCurrentIndex(1 if s.weather_fahrenheit else 0)
        for i in range(self._conky_system_stats_style.count()):
            if self._conky_system_stats_style.itemData(i) == s.system_stats_style:
                self._conky_system_stats_style.setCurrentIndex(i)
                break
        transparency_pct = max(0, min(100, 100 - round(float(s.conky_panel_opacity) * 100)))
        self._conky_panel_transparency.blockSignals(True)
        self._conky_panel_transparency.setValue(transparency_pct)
        self._conky_panel_transparency.blockSignals(False)
        self._conky_panel_transparency_label.setText(f"{transparency_pct}%")
        self._sync_conky_position_combos_from_settings()
        active = normalize_shortcut_set(s.conky_shortcut_set)
        self._conky_shortcut_editing_set = active
        self._conky_shortcut_set_combo.blockSignals(True)
        self._set_combo_data(self._conky_shortcut_set_combo, active)
        self._conky_shortcut_set_combo.blockSignals(False)
        self._shortcuts_into_table(s.shortcuts_for(active))
        self._conky_theme_combo.blockSignals(True)
        try:
            for i in range(self._conky_theme_combo.count()):
                if self._conky_theme_combo.itemData(i) == s.conky_theme_id:
                    self._conky_theme_combo.setCurrentIndex(i)
                    break
        finally:
            self._conky_theme_combo.blockSignals(False)
        for i in range(self._conky_window_mode.count()):
            if self._conky_window_mode.itemData(i) == s.conky_window_mode:
                self._conky_window_mode.setCurrentIndex(i)
                break
        self._refresh_system_style_lock()
        self._conky_autostart_check.blockSignals(True)
        self._conky_autostart_check.setChecked(bool(s.autostart_enabled))
        self._conky_autostart_check.blockSignals(False)
        # Reconcile the .desktop entry with the saved preference so toggling matches reality.
        if s.autostart_enabled and not conky_presets.autostart_entry_installed():
            try:
                conky_presets.install_autostart_entry()
            except OSError as exc:
                self._append_log(f"Autostart: could not install entry: {exc}")
        elif not s.autostart_enabled and conky_presets.autostart_entry_installed():
            conky_presets.uninstall_autostart_entry()

    def _on_conky_theme_changed(self, _idx: int) -> None:
        self._refresh_system_style_lock()

    def _on_panel_transparency_changed(self, value: int) -> None:
        """Live preview: as the slider moves, push the new opacity to running Conkys.

        ``_NET_WM_WINDOW_OPACITY`` is the universal compositor opacity hint
        (Conky's own ``own_window_argb_value`` is ignored by KWin/XWayland on
        most setups), so re-applying it gives immediate visible feedback
        without re-rendering / restarting the Conky processes.
        """
        self._conky_panel_transparency_label.setText(f"{value}%")
        opacity = max(0.0, min(1.0, 1.0 - value / 100.0))
        try:
            conky_presets.apply_panel_opacity_to_running(opacity)
        except (OSError, RuntimeError) as exc:  # best-effort live preview
            self._append_log(f"Panel transparency: live update failed: {exc}")
        # Persist (debounced) so restarts and login autostart keep the value.
        if not hasattr(self, "_conky_opacity_save_timer"):
            self._conky_opacity_save_timer = QTimer(self)
            self._conky_opacity_save_timer.setSingleShot(True)
            self._conky_opacity_save_timer.setInterval(600)
            self._conky_opacity_save_timer.timeout.connect(self._save_conky_panel_opacity)
        self._conky_opacity_save_timer.start()

    def _save_conky_panel_opacity(self) -> None:
        value = self._conky_panel_transparency.value()
        s = load_conky_settings()
        s.conky_panel_opacity = max(0.0, min(1.0, 1.0 - value / 100.0))
        save_conky_settings(s)
        if conky_presets.uses_alpha_window_colour():
            # Modern Conky: opacity is part of the rendered config → re-render.
            self._refresh_conky_panels(set(conky_presets.PRESETS))
    def _refresh_system_style_lock(self) -> None:
        """When the chosen theme forces a system widget style, lock the user combo to it."""
        theme_id = self._conky_theme_combo.currentData() if self._conky_theme_combo else None
        forced = conky_themes.get_theme(theme_id).system_widget_style
        base_tip = (
            'How the bundled "System" preset draws CPU and RAM. Save, then '
            '"Apply colors to running Conkys" or restart that preset.'
        )
        if forced:
            self._conky_system_stats_style.setEnabled(False)
            for i in range(self._conky_system_stats_style.count()):
                if self._conky_system_stats_style.itemData(i) == forced:
                    self._conky_system_stats_style.blockSignals(True)
                    self._conky_system_stats_style.setCurrentIndex(i)
                    self._conky_system_stats_style.blockSignals(False)
                    break
            self._conky_system_stats_style.setToolTip(
                base_tip + f"\n\nThe current theme forces “{forced}” — change the theme to edit this."
            )
        else:
            self._conky_system_stats_style.setEnabled(True)
            self._conky_system_stats_style.setToolTip(base_tip)

    def _sync_conky_position_combos_from_settings(self) -> None:
        s = load_conky_settings()
        valid = frozenset(a for a, _ in conky_presets.CONKY_GRID_ALIGNMENTS)
        for pid, combo in self._conky_position_combos.items():
            want = (s.conky_preset_positions.get(pid) or "").strip()
            if want not in valid:
                want = conky_presets.default_alignment_for_preset(pid)
            for i in range(combo.count()):
                if combo.itemData(i) == want:
                    combo.setCurrentIndex(i)
                    break

    def _conky_save_settings(self) -> Path:
        # Mutate the loaded settings so newer fields (autostart, etc.) survive saves.
        settings = load_conky_settings()
        lat, lon = self._parse_lat_lon_field(self._conky_weather_latlon.text())
        settings.esv_api_key = self._conky_esv_key.text().strip()
        settings.weather_city = self._conky_weather_city.text().strip()
        settings.weather_lat = lat
        settings.weather_lon = lon
        settings.weather_fahrenheit = bool(self._conky_weather_temp_unit.currentData())
        settings.system_stats_style = str(self._conky_system_stats_style.currentData() or "text")
        settings.conky_panel_opacity = max(
            0.0, min(1.0, 1.0 - self._conky_panel_transparency.value() / 100.0)
        )
        settings.conky_theme_id = str(
            self._conky_theme_combo.currentData() or conky_themes.DEFAULT_THEME_ID
        )
        settings.conky_window_mode = str(
            self._conky_window_mode.currentData() or "normal_below"
        )
        settings.conky_preset_positions = {
            pid: str(
                self._conky_position_combos[pid].currentData()
                or conky_presets.default_alignment_for_preset(pid)
            )
            for pid in self._conky_position_combos
        }
        settings.autostart_enabled = bool(self._conky_autostart_check.isChecked())
        path = save_conky_settings(settings)
        self._logger.info("Conky settings saved to %s", path)
        return path

    # --- Conky autosave ------------------------------------------------------

    def _connect_conky_autosave(self) -> None:
        """Save Conky settings on change and refresh only the panels affected."""
        everything = tuple(conky_presets.PRESETS)
        for combo in (self._conky_theme_combo, self._conky_system_stats_style, self._conky_window_mode):
            combo.currentIndexChanged.connect(lambda *_a: self._schedule_conky_autosave(everything))
        for pid, combo in self._conky_position_combos.items():
            combo.currentIndexChanged.connect(lambda *_a, p=pid: self._schedule_conky_autosave((p,)))
        self._conky_weather_temp_unit.currentIndexChanged.connect(
            lambda *_a: self._schedule_conky_autosave(("weather",))
        )
        self._conky_weather_preset.currentIndexChanged.connect(
            lambda *_a: self._schedule_conky_autosave(("weather",))
        )
        for edit in (self._conky_weather_city, self._conky_weather_latlon):
            edit.editingFinished.connect(lambda: self._schedule_conky_autosave(("weather",)))
        self._conky_esv_key.editingFinished.connect(lambda: self._schedule_conky_autosave(("verse",)))

    def _schedule_conky_autosave(self, refresh: tuple[str, ...] = ()) -> None:
        if getattr(self, "_conky_loading", False) or getattr(self, "_loading_settings", False):
            return
        if not hasattr(self, "_conky_autosave_timer"):
            self._conky_autosave_timer = QTimer(self)
            self._conky_autosave_timer.setSingleShot(True)
            self._conky_autosave_timer.setInterval(600)
            self._conky_autosave_timer.timeout.connect(self._run_conky_autosave)
            self._conky_pending_refresh: set[str] = set()
        self._conky_pending_refresh.update(refresh)
        self._conky_autosave_timer.start()

    def _run_conky_autosave(self) -> None:
        self._conky_save_settings()
        targets = set(self._conky_pending_refresh)
        self._conky_pending_refresh.clear()
        self.statusBar().showMessage("Conky settings saved.", 4000)
        self._refresh_conky_panels(targets)

    def _refresh_conky_panels(self, preset_ids: set[str]) -> None:
        """Re-render + restart the given panels if running (background thread)."""
        running = [p for p in preset_ids if conky_presets.is_preset_running(p)]
        pal = self._effective_palette()
        if not running or pal is None:
            return
        import threading

        def _work() -> None:
            for pid in running:
                ok, msg = conky_presets.start_preset(pid, pal)
                self._logger.info("Conky [%s] refresh: %s", pid, msg)

        threading.Thread(target=_work, daemon=True).start()

    def _refresh_conky_status_labels(self) -> None:
        for pid, lab in self._conky_status_labels.items():
            lab.setText("running" if conky_presets.is_preset_running(pid) else "stopped")

    def _conky_start_preset(self, preset_id: str) -> None:
        pal = self._require_palette()
        if pal is None:
            return
        ok, msg = conky_presets.start_preset(preset_id, pal)
        self._append_log(f"Conky [{preset_id}]: {msg}")
        if not ok:
            QMessageBox.warning(self, "Conky", msg)
        self._refresh_conky_status_labels()
        self._persist_autostart_running()

    def _conky_stop_preset(self, preset_id: str) -> None:
        ok, msg = conky_presets.stop_preset(preset_id)
        self._append_log(f"Conky [{preset_id}]: {msg}")
        if not ok:
            QMessageBox.warning(self, "Conky", msg)
        self._refresh_conky_status_labels()
        self._persist_autostart_running()

    def _conky_stop_all_clicked(self) -> None:
        conky_presets.stop_all_presets()
        self._append_log("Conky: stopped all bundled presets.")
        self._refresh_conky_status_labels()
        self._persist_autostart_running()

    def _conky_recover_desktop_clicked(self) -> None:
        from plasmacolorizer.conky.recover import recover_desktop

        reply = QMessageBox.question(
            self,
            "Recover Plasma desktop",
            "Stop all Conky panels, disable Conky login autostart, stop the "
            "wallpaper daemon, and restart plasmashell if it is missing?\n\n"
            "Colour schemes are not changed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        notes = recover_desktop()
        for line in notes:
            self._append_log(f"Recover: {line}")
        self._refresh_conky_status_labels()
        self._conky_autostart_check.blockSignals(True)
        self._conky_autostart_check.setChecked(False)
        self._conky_autostart_check.blockSignals(False)
        QMessageBox.information(
            self,
            "Recover Plasma desktop",
            "Recovery finished:\n\n" + "\n".join(notes),
        )

    def _conky_apply_colors_clicked(self) -> None:
        pal = self._require_palette()
        if pal is None:
            return
        running = [p for p in conky_presets.PRESETS if conky_presets.is_preset_running(p)]
        if not running:
            self.statusBar().showMessage("No panels are running — start one above.", 6000)
            return
        for p in running:
            conky_presets.stop_preset(p)
        conky_presets.render_all_presets(pal)
        for p in running:
            ok, msg = conky_presets.start_preset(p, pal)
            self._append_log(f"Conky [{p}] refresh: {msg}")
            if not ok:
                QMessageBox.warning(self, "Conky", f"{p}: {msg}")
        self._refresh_conky_status_labels()
        self._persist_autostart_running()

    def _persist_autostart_running(self) -> None:
        """Snapshot which bundled presets are running and update settings + autostart entry."""
        try:
            settings = load_conky_settings()
        except OSError as exc:
            self._append_log(f"Autostart: could not load settings: {exc}")
            return
        running = [pid for pid in conky_presets.PRESETS if conky_presets.is_preset_running(pid)]
        if list(settings.autostart_preset_ids) != running:
            settings.autostart_preset_ids = running
            try:
                save_conky_settings(settings)
            except OSError as exc:
                self._append_log(f"Autostart: could not save running set: {exc}")
                return
        if settings.autostart_enabled and not conky_presets.autostart_entry_installed():
            try:
                conky_presets.install_autostart_entry()
            except OSError as exc:
                self._append_log(f"Autostart: could not install entry: {exc}")

    def _on_conky_autostart_toggled(self, checked: bool) -> None:
        try:
            settings = load_conky_settings()
            settings.autostart_enabled = bool(checked)
            save_conky_settings(settings)
        except OSError as exc:
            self._append_log(f"Autostart: could not save settings: {exc}")
            return
        if checked:
            try:
                path = conky_presets.install_autostart_entry()
                self._append_log(f"Autostart enabled: wrote {path}")
            except OSError as exc:
                self._append_log(f"Autostart: could not install entry: {exc}")
        else:
            removed = conky_presets.uninstall_autostart_entry()
            self._append_log(
                "Autostart disabled" + (" (removed entry)" if removed else "")
            )

    def _refresh_running_conkys(self) -> None:
        pal = self._effective_palette()
        if pal is None:
            return
        for msg in conky_presets.refresh_running_presets(pal):
            self._append_log(msg)
        self._refresh_conky_status_labels()

    def _require_palette(self) -> MaterialPalette | None:
        pal = self._effective_palette()
        if pal is None:
            QMessageBox.information(
                self,
                "Conky",
                "No palette yet — it appears as soon as the wallpaper is detected, or use Choose image….",
            )
            return None
        return pal

    def _pick_conky_in(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Conky template", str(Path.home()))
        if path:
            self._conky_in.setText(path)

    def _pick_conky_out(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Rendered Conky config", str(Path.home() / "conky.conf"))
        if path:
            self._conky_out.setText(path)

    def _read_template_file(self) -> str:
        p = Path(self._conky_in.text().strip())
        if not p.is_file():
            raise FileNotFoundError(f"Template not found: {p}")
        return p.read_text(encoding="utf-8", errors="replace")

    def _conky_preview(self) -> None:
        pal = self._require_palette()
        if pal is None:
            return
        try:
            text = self._read_template_file()
        except OSError as exc:
            QMessageBox.warning(self, "Conky", str(exc))
            return
        ctx = conky_presets.build_render_context(pal)
        self._conky_preview.setPlainText(render_template(text, ctx))

    def _conky_save(self) -> None:
        pal = self._require_palette()
        if pal is None:
            return
        out = Path(self._conky_out.text().strip())
        if not out.parent.is_dir():
            QMessageBox.warning(self, "Conky", f"Output directory missing: {out.parent}")
            return
        try:
            text = self._read_template_file()
        except OSError as exc:
            QMessageBox.warning(self, "Conky", str(exc))
            return
        ctx = conky_presets.build_render_context(pal)
        rendered = render_template(text, ctx)
        out.write_text(rendered, encoding="utf-8")
        QMessageBox.information(self, "Conky", f"Wrote {out}")
