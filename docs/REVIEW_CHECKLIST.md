# Code review checklist

Full-codebase review, 2026-11-30. Tick items as they land; note the branch/commit.

## Step 1 — Settings sync & detection (branch `fix/settings-sync-and-detection`)

- [x] UI saves wiped `last_applied_wallpaper_fingerprint` → daemon re-applied ~5 s later and overwrote UI applies (`_app_settings_from_ui` now carries it over)
- [x] Opening the window saved a half-loaded UI over `settings.json` (signals fired during load; added `_loading_settings` guard)
- [x] Wallpaper-watcher checkbox defaulted to checked before settings load (now unchecked; outdated startup test fixed)
- [x] "Follow KDE" dark/light was always dark after the first apply (now ignores our own scheme name and uses the Global Theme)
- [x] Generate / Preview reused a stale on-screen path instead of asking Plasma for the current wallpaper

## Step 2 — Palette quality (branch `fix/settings-sync-and-detection`)

- [x] Add a palette-style option — all 9 Material variants (Tonal spot default, Vibrant, Content, Fidelity, Expressive, Rainbow, Fruit salad, Neutral, Monochrome); used by UI and daemon
- [x] Removed the "Primary color bias" slider (had no effect on output); replaced with a real Material **Contrast** slider
- [x] Bias hue wrap-around — moot, `apply_primary_bias` removed
- [x] Grey / low-chroma wallpapers no longer become Google blue — fall back to the image's dominant tone and log a hint
- [x] Dead code: `as_flat_hex` restored as a real `MaterialPalette` method
- [x] Changing style / contrast re-previews automatically (no disk writes)

## Step 3 — UI ↔ daemon consistency (branch `fix/settings-sync-and-detection`)

- [x] Manual swatch colours are saved (`palette_swatch_overrides`) and applied by UI *and* daemon; base palette kept separate so Reset works after apply
- [x] Override image path is saved (`wallpaper_override_path`); daemon pauses while it is set, status line says so
- [x] UI follows daemon applies via `~/.cache/plasmacolorizer/last_apply.json` (swatches/path update; "Apply" can't push a stale palette back)
- [x] UI workers now take the shared `apply_lock()` (moved to `core/locks.py`)
- [x] Single watcher: flock-held `daemon.lock`, plus refusal beside a legacy (pid-file) daemon; "Restart watcher" waits for the old one to exit
- [x] Daemon applies refresh running Conkys and re-render configs; Preview no longer restarts Conky
- [x] `_clear_swatches()` no longer wipes pinned colours when no palette is loaded

## Step 4 — Live panel updates without restarting plasmashell (branch `fix/settings-sync-and-detection`)

- [x] PlasmaColorizer Plasma Style no longer ships a `colors` file (stale one deleted) so the shell follows the system scheme live, like stock Breeze — confirmed live on Plasma 6.7.5 (panel repaints without a restart)
- [x] Confirmed in a sandbox: `AccentColor` in kdeglobals makes `plasma-apply-colorscheme` overwrite selection / focus / link colours in every group → no longer written (and removed); `setAccentColor` DBus call dropped
- [x] Post-apply refresh (`plasma-apply-colorscheme`, KWin, optional plasmashell restart, Conky) runs on the worker thread; DBus calls there use `gdbus` instead of dbus-python
- [x] Success / failure dialogs no longer recommend `kquitapp6 plasmashell` (the code itself warns it can leave Plasma dead)
- [x] "Restart Plasma shell afterward" is no longer needed for colours (default already off; uncheck it in the UI if it is on)
- [ ] Later (step 6): remove or move the restart option to a Troubleshooting tab

## Step 5 — Terminals / Dolphin / Conky (branch `fix/settings-sync-and-detection`)

- [x] Konsole live reload rewritten (`gdbus`): finds sessions via `/Sessions` child nodes, toggles only sessions on the themed profile (mirror → back), restores sessions stuck on the mirror, reports honestly; old `konsoleprofile` fallback (no-op outside a Konsole tty) removed. Live test (2026-11-30): Konsole 26.08 refuses `setProfile` with AccessDenied unless Configure Konsole → General → "Enable the security sensitive parts of the DBus API" is on; the app now says so instead of "failed". We do **not** flip that setting automatically (it also allows `runCommand` into terminals). Not needed anyway: Konsole repaints open windows when the `.colorscheme` file changes — confirmed live
- [x] Konsole: writes `[Desktop Entry] DefaultProfile=` in konsolerc when missing
- [x] Konsole cursor uses the palette / accent override (`[Cursor Options] UseCustomCursorColor`, `CustomCursorColor`) like the other terminals
- [x] Alacritty import goes into `[general] import` (or an existing import array) instead of the last TOML table
- [x] Applies use the Terminal tab's current values; checkbox renamed "Theme terminal on apply (<terminal>)"
- [x] Dolphin: removes `[UiSettings] ColorScheme` (= follow system) instead of writing `*`
- [x] Recover only stops PlasmaColorizer's own Conkys (matched by rendered-config path), not every `conky`
- [x] Conky transparency slider is saved (debounced)
- [x] **New find:** saving any Conky setting overwrote the shared `settings.json` and reset all Colorizer settings + the applied-wallpaper marker → now merges
- [x] Minor: auto re-apply flag can't stick; auto re-apply errors log instead of a modal; closing during an apply waits instead of `terminate()`

## Step 6 — Interface (branch `feat/ui-cleanup`)

- [x] One primary **Apply** button; preview updates automatically (300 ms debounce) when image, screen, light/dark, style, contrast or quality change — Preview / Apply scheme / Generate and apply / Clear override / Detect removed
- [x] Wallpaper card with thumbnail; swatches show hex code + role name
- [x] Colorizer tab split: Wallpaper → Palette → Apply → Also theme → Automatic updates → **Advanced** (collapsed: quality, accent / emphasis / links, component overrides, strong tint)
- [x] New **Troubleshooting** tab: panel opacity + diagnose / repair, Recover Plasma desktop, Restart Plasma shell afterward
- [x] Single automatic-update choice: Off / While open / Always (background); status line explains the current mode and pauses
- [x] Override is now "Choose image…" (file picker) + "Use Plasma wallpaper"; note shows when updates are paused
- [x] Clearer labels ("Light / dark: Follow KDE / Dark / Light", "Dolphin follows the system colour scheme", "Theme terminal on apply (<name>)")
- [x] Inline status + status bar instead of success pop-ups (Apply, terminal apply, Conky / terminal / shortcut saves); floating progress dialog removed
- [x] Terminal tab saves automatically (Save button removed)
- [x] Component colour dialog chips readable (black / white label by luminance)
- [x] **Bug fixes found along the way:** swatch / component / terminal colour buttons had invalid stylesheets (`}}` in non-f-strings); `&` in group titles rendered as "_" ("Font & transparency", "Generated palette & scheme mapping"); `QDoubleSpinBox` unstyled; Terminal preview didn't refresh after a palette preview
- [x] App stylesheet now built from Material roles of the palette shown in the swatches (light palette → light app); restyles on preview / apply / watcher apply / pinned swatch; contrast ≥ 4.5:1 tested for text, buttons and selection; original dark skin until the first palette loads
- [x] Conky tab reorganized: Panels → Appearance → Data sources → Shortcuts widget → Custom template (collapsed); now scrollable (was squeezed); settings autosave and refresh only the affected running panels; duplicate Recover button removed (Troubleshooting tab); themed scrollbars; unreadable link colours replaced by plain text
- [~] ~~Screen index → list of monitor names~~ — skipped by user decision (2026-12-01); single-monitor setup

## Conky pass (branch `feat/ui-cleanup`)

- [x] Conky ≥ 1.22 (installed: 1.24.2): background alpha now in `own_window_colour = '#AARRGGBB'`; removed `own_window_argb_visual` and deprecated `own_window_argb_value` / `own_window_transparent` no longer written (legacy keys kept for older Conky)
- [x] Transparency no longer uses whole-window `_NET_WM_WINDOW_OPACITY` on modern Conky — it faded the text and stacked with the ARGB alpha (≈0.67 background); slider change re-renders + restarts running panels in the background
- [x] System preset "Net" section was always empty unless the NIC was `wlo1` / `wlan0` / `eth0` → built from `/sys/class/net` (Wi-Fi first; skips lo / docker / veth / bridges / VPN)
- [x] ESV verse: verse numbers and footnote markers turned off ("[1]" clutter)
- [x] Template header comments were stale ("Uses desktop window type") and one had `{{token}}` eaten by the renderer; unknown template tokens now logged
- [x] Conky tab Save fell back to the "desktop" window mode (invisible under Plasma Wayland) → `normal_below`
- [x] **Test isolation bug:** pipeline tests (since step 3) restarted the user's *real* running Conkys and re-rendered them with a one-colour test palette (near-black / empty colours). Every test now gets an isolated HOME (autouse fixture); real panels restored with the actual palette
- [x] Panels claimed `sticky` but KWin kept them on Desktop 1 only → a one-shot KWin script pins `PlasmaColorizerConky` windows to all desktops after each start
- [x] Net line "↓/↑" arrows rendered as empty boxes in Xft "sans" → plain "in … · out …"
- [x] "Invisible panels" diagnosed: Konveyor (scrolling tiler) keeps the focused column at ~full screen, so keep-below panels are always covered; they show on an empty desktop. User chose to keep panels below windows (2026-11-30)
- [x] Shortcuts widget: two sets — **Plasma (KDE)** (`conky_shortcuts`) and **Konveyor** (`conky_shortcuts_konveyor`, 18 everyday binds) — with a "Show on panel" quick switch on the Conky tab; switching saves and refreshes a running Shortcuts panel; Reset only resets the selected set; unsaved edits survive switching. Shortcuts panel widened 260 → 300 px
- [x] Tables (shortcut editor) were unstyled — light text on white; now dark like the rest of the app
- [x] Weather emoji didn't render in Conky (confirmed by user) → plain text, e.g. "37°F  Overcast"
