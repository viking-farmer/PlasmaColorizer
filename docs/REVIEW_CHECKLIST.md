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

## Step 6 — Interface

- [ ] One primary "Apply" action with auto-preview (replace Preview / Apply scheme / Generate and apply)
- [ ] Wallpaper thumbnail + hex labels under swatches
- [ ] Split Colorizer tab: Basic vs Advanced; move panel opacity / diagnostics / restart to a Troubleshooting tab
- [ ] Single auto-apply setting: Off / While app open / Always (background); show last daemon apply
- [ ] Override as a file picker + "Use Plasma wallpaper"; show "auto-apply paused"
- [ ] Clearer labels ("Light/Dark", monitor names, "Theme terminal (<name>)")
- [ ] Status-bar feedback instead of success pop-ups
- [ ] Consistent saving (autosave or one Save + unsaved-changes warning)
- [ ] App stylesheet follows Plasma / generated palette instead of hard-coded dark
- [ ] Readable chip labels in the component colour dialog
