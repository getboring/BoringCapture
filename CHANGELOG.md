# Changelog

All notable changes to **BoringCapture** are documented here.

## [1.1.0] - 2026-12-13
### Added
- **100% GPL-Free & `libgstlibav`-Free Codec Ladder:** Removed `x264enc` (`GPL`) and `avenc_aac` (`libgstlibav.so` → GPL `libavcodec`/`libx264`). Recording and 30s Instant Replay now use a runtime-verified 4-tier permissive ladder (**VA-API/NVENC/V4L2 H.264** → **Cisco OpenH264 (`BSD`)** → **VP8 Realtime (`LGPL`/`BSD`)** → **Zero-CPU Lossless MJPEG Passthrough (`LGPL`)**) paired with direct **`opusenc`** (`gstreamer1.0-plugins-base`, `BSD-3-Clause` `libopus`).
- **Commercial Royalty-Free Codec Policy (`--codec-policy royalty-free`):** Locks recordings strictly to royalty-free `VP8`/`MJPEG` + `Opus` (`.mkv`) for commercial/enterprise deployments.
- **Modular `boringcapture/` Package + Single-File `zipapp` Builder:** Split the monolith into clean, GTK-decoupled subpackages (`hal/`, `media/`, `ui/`, `config`, `recovery`, `gi_env`, `cli`) with PEP 621 `pyproject.toml` and `scripts/build_single_file.py` producing standalone `dist/boringcapture`.
- **Enterprise Config & Diagnostics:** XDG-compliant config/state paths (`$XDG_CONFIG_HOME`, `$XDG_STATE_HOME` rotating ring log), `schema_version: 2` settings migration with unknown-key preservation, `--no-config`, `--output-dir`, `--log-file`, and `--doctor --json`.
- **Corporate OSPO Legal & Governance Docs:** Added `SPDX-License-Identifier: MIT` headers across all source files, `THIRD_PARTY_NOTICES.md`, `docs/DEPENDENCIES.md`, `SECURITY.md`, and automated zero-GPL/lazy-GI enforcement in `tests/test_ci.py`.

## [1.0.1] - 2026-12-13
### Added
- **Automatic Screen-Sleep / Dimming Inhibitor:** Prevents desktop idle/screen lock while live HDMI video is actively playing via GTK4 `app.inhibit()` (with `org.freedesktop.ScreenSaver` D-Bus fallback), automatically releasing on `No Signal`, disconnect, or exit.
- **In-App Keyboard Shortcuts & About Dialog (`?` / `F1`):** Built-in Libadwaita dialog displaying all hotkeys, app version, and repository link.
- **Hardware-Free `--test-pattern` Mode:** Built-in SMPTE color bars source so users can test UI, Virtual Cam, HUD, PiP, and shortcuts without a capture card connected.
- **Multi-Distro Dependency Preflight & Hints:** Friendly `apt` (Ubuntu/Debian), `dnf` (Fedora), and `pacman` (Arch) instructions in `boringcapture.py`, `install.sh`, and `README.md`.
- **GitHub Docs Polish:** Live GTK4 UI screenshot (`docs/screenshot.png`), `CHANGELOG.md`, and `bug_report.md` issue template with `--doctor` prompt.

### Fixed
- **Production-Grade PipeWire Virtual Camera (`mode=provide` + Decoupled `vcam_pipe`):** Isolated `BoringCapture Camera` into its own `mode=provide` PipeWire provider pipeline with an independent `node.driver=true` clock group — toggling **Share (`V`)** is now glitch-free, external apps (Meet, Zoom, Discord, Chrome, OBS) can connect and disconnect repeatedly without disrupting live preview, and a stalled USB audio endpoint can no longer starve the Virtual Camera.
- **X11 Desktop Compatibility:** Only default `WAYLAND_DISPLAY=wayland-0` when `$XDG_RUNTIME_DIR/wayland-0` actually exists on disk, preventing startup failures on X11-only sessions.
- **Multi-Card Auto-Fallback & MacroSilicon Scoping:** Automatically falls back to a card's highest-ranked advertised V4L2 mode if the saved preset is unsupported, and restricts MS2109 fixed-size `NO_SIGNAL_SIZES` detection strictly to MacroSilicon cards.
- **Header Bar Contrast Over Bright Video:** Upgraded `.overlay-header` dark scrim and enforced `FORCE_DARK` in `BoringCaptureWindow.__init__()` for crisp WCAG-compliant legibility over pure-white or neon video frames.
- **Missing `pipewiresink` Guard:** Shows a clear toast message if the user clicks Share (`V`) without `gstreamer1.0-pipewire` installed.

## [1.0.0] - 2026-12-10
### Added
- Initial public standalone release of **BoringCapture** (MIT License).
- Zero-sudo Live HDMI Hub (`V`): PipeWire Virtual Camera (`BoringCapture Camera`) + Virtual Mic (`BoringCapture Mic`) + optional `v4l2loopback` mirror.
- Hardware VA-API MJPEG decode (`vajpegdec` + `vapostproc`) with stride-safe CPU fallback for raw `YUYV`/`NV12` and non-64px-aligned widths.
- 30-second Instant Replay RAM buffer (`C`), single-decode VA-API H.264 + AAC recording (`R`), native PNG screenshots + clipboard (`S`), and live on-screen QR scanner (`X`).
- Pure-kernel V4L2 discovery (`VIDIOC_ENUM_*`), live ProcAmp calibration, Audio Output Sink Picker, `60/120 Hz` Anti-Hum filter, Borderless PiP (`Alt+B`), Telemetry HUD (`I`), Smart Idle Eco-Mode, bounded `RecoveryBackoff`, `--doctor`, and optional ADB Remote (`T`).
