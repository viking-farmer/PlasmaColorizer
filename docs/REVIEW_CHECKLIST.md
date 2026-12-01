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

## Step 3 — UI ↔ daemon consistency

- [ ] Persist manual swatch overrides so the daemon applies them too; keep base palette separate from overrides (Reset can't undo after apply today)
- [ ] Persist the Override image path; daemon must pause while it is set (today it reverts Override applies)
- [ ] UI should notice daemon applies (e.g. daemon writes `last_palette.json`, UI watches it) so "Apply scheme" can't write a stale palette back
- [ ] UI workers write to disk without `apply_lock()` — wrap them like the daemon
- [ ] Two daemons can run at once (pid-file check is racy) — use an flock on the pid file
- [ ] Daemon applies never refresh Conky; Preview *does* restart Conkys (should not write anything)

## Step 4 — Live panel updates without restarting plasmashell

- [ ] Test dropping the `colors` file from the PlasmaColorizer desktop theme so the panel follows the live system scheme (no `plasma-apply-desktoptheme` / restart needed)
- [ ] Check whether `AccentColor` in kdeglobals makes `plasma-apply-colorscheme` re-tint selection and clobber component overrides
- [ ] Move `notify_kde_palette_change`, `restart_plasmashell`, Conky refresh off the UI thread

## Step 5 — Terminals / Dolphin / Conky

- [ ] Konsole live reload: session regex never matches introspection output; fallback reports OK falsely and can switch sessions to the wrong profile
- [ ] Konsole: set `DefaultProfile=` in konsolerc when missing
- [ ] Konsole ignores the cursor/accent override
- [ ] Alacritty `import` appended at end of file lands in the last TOML table; use `[general] import`
- [ ] Apply uses *saved* terminal settings, not the Terminal tab's current values; picking kitty silently stops Konsole theming
- [ ] Dolphin: verify `ColorScheme=*` vs deleting the key
- [ ] `recover.py` `pkill -x conky` kills non-PlasmaColorizer Conkys
- [ ] Conky transparency slider isn't persisted
- [ ] Minor: `_suppress_apply_dialogs` can stick; modal errors on auto re-apply; `terminate()` on close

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
