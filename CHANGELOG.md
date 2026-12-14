# Changelog

All notable changes to **BoringCapture** are documented here.

## [1.3.0] - 2026-12-13
### Added
- **Software USB Bus Reset (`boringcapture/hal/usb_reset.py`, `--reset-usb`):** 1-click **Reset USB Capture Card** (`USBDEVFS_RESET` `0x5514`) performs a soft USB bus re-enumeration from the UI or CLI (note: cold-locked MS2109 `hw_ptr=0` audio states still require a physical `5V` USB replug); updated `udev/70-ms2109.rules` grants zero-sudo `uaccess` for both MS2109 (`534d:2109`) and MS2130 (`345f:2130` / `534d:2130`) with safe `pkexec` fallback.
- **Live Stereo dB Audio Meter:** Real-time `-60 dB → 0 dB` L/R `Gtk.LevelBar` driven by GStreamer `level` (`LGPL`) inside the Audio popover with clipping alert above `-3 dB`.
- **Virtual Cam Readiness Panel & Background Hub Mode (`--background-hub`):** Shows live status for zero-sudo PipeWire `Video/Source` and legacy `/dev/video*` (`v4l2loopback`) with 1-click `pkexec modprobe v4l2loopback` activation and Chrome PipeWire flag copy helper.
- **Turnkey `.deb`, AppStream & Systemd Packaging:** Added `packaging/deb/build_deb.sh` (`dpkg-deb` + `SHA256SUMS`), AppStream `io.github.getboring.BoringCapture.metainfo.xml`, `boringcapture-hub.service` user unit, and full `Xvfb` + GStreamer media CI workflow.

## [1.2.0] - 2026-12-13
### Added
- **Headless CLI Automation & Zero-`pip` MIT Python SDK (`boringcapture/headless.py`):** Display-free `--snapshot FILE.png`, `--scan-qr`, `--record FILE.{mp4,mkv} --duration SEC`, and `--headless --virtual-cam` daemon modes (run with `DISPLAY=` and `WAYLAND_DISPLAY=` unset), plus importable `CaptureSession`, `list_cards`, `grab_frame_png`, and `scan_qr` Python API.
- **Universal Enterprise V4L2 HAL (`boringcapture/hal/v4l2.py`):** Expanded format support to 9 FourCCs (`MJPG`, `YUYV`, `UYVY`, `NV12`, `YU12`, `YV12`, `RGB3`, `BGR3`, `XR24`), `STEPWISE`/`CONTINUOUS` V4L2 frame-size and interval enumeration, SuperSpeed USB 2.0 port bottleneck warnings, and per-device (`VID:PID:serial`) saved profiles.
- **Universal `1 Hz` Pixel-Variance No-Signal Detection & Idle Cursor Auto-Hide:** Works across all capture cards/resolutions and auto-hides the mouse cursor during fullscreen/borderless viewing.

### Fixed
- **Pre-Tee Deinterlace & Rotation:** Moved `deinterlace` and `videoflip` upstream of `tee name=vt` so Preview, Screenshots, PipeWire Virtual Camera, and Recordings all receive identical rotated/deinterlaced frames.
- **Unified Single-Clock Audio-Tee Recording & Zero-Copy Virtual Cam:** Recordings now tap the live DSP-filtered audio `tee` (zero second `pulsesrc` drift, includes `60/120 Hz` Anti-Hum, with a 20 ms silence primer guard preventing `matroskamux` zero-audio EOS deadlocks), and Virtual Cam forwards C-level `Gst.Buffer.copy()` frames with zero Python byte-copying.
- **Generic Android ADB Camera Intent:** Replaced hardcoded OpenCamera activity with standard `android.media.action.STILL_IMAGE_CAMERA` (plus configurable `adb_quick_app`).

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
