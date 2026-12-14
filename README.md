<p align="center">
  <img src="assets/boringcapture.svg" alt="BoringCapture" width="112" />
</p>

<h1 align="center">BoringCapture</h1>

<p align="center">
  <strong>Lightweight native Linux HDMI capture viewer, zero-sudo PipeWire Virtual Camera/Mic Hub, headless CLI &amp; MIT Python SDK.</strong><br/>
  Built on GTK4, Libadwaita, GStreamer, and PipeWire — zero <code>pip</code> packages, zero required external CLIs, zero GPL plugins.
</p>

<p align="center">
  <a href="https://github.com/getboring/BoringCapture/releases/latest"><img src="https://img.shields.io/github/v/release/getboring/BoringCapture?color=22c55e" alt="Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/python-3.10%2B%20(zero%20pip)-3b82f6.svg" alt="Python 3.10+ zero pip" />
  <img src="https://img.shields.io/badge/platform-Linux%20(Wayland%20%7C%20X11%20%7C%20Headless)-blue.svg" alt="Linux" />
  <img src="https://img.shields.io/badge/stack-GTK4%20%7C%20Libadwaita%20%7C%20GStreamer%20%7C%20PipeWire-06b6d4.svg" alt="GTK4 GStreamer PipeWire" />
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="BoringCapture live window with Telemetry HUD" width="860" />
</p>

---

## What BoringCapture Is (and Isn't)

**What it is:** A focused, standalone Linux tool for viewing, calibrating, recording, and sharing standard USB V4L2/UVC HDMI capture cards—plus a display-free CLI and embeddable Python SDK for automated Linux QA benches, kiosks, and scripts.

With **Share (`V`)**, BoringCapture publishes your live HDMI video and stereo audio natively into PipeWire as **`BoringCapture Camera`** (`Video/Source`) and **`BoringCapture Mic`** (`Audio/Source`) with **zero `sudo`**. PipeWire-native apps (OBS PipeWire source, GStreamer, and PipeWire-enabled Chrome/Firefox) can consume the feed while you watch it. For legacy V4L2-only desktop apps (such as older Zoom, Slack, or Electron builds that only scan `/dev/video*`), BoringCapture automatically mirrors to `v4l2loopback` when loaded and includes an optional 1-click `pkexec modprobe v4l2loopback` helper in the UI.

**What it isn't:**
- **Not an OBS Studio replacement** — there is no multi-scene compositor, RTMP/Twitch live streaming, or multi-track editor.
- **Linux only** — targets modern Linux desktops (Wayland & X11) and headless Linux servers using PipeWire + GStreamer.
- **No HDCP bypass** — standard V4L2 capture cards only receive unencrypted HDMI signals (consoles with HDCP off, cameras, PCs, BIOS/UEFI screens, SBCs, and unencrypted media boxes).

## Key Features

- **Zero-Sudo PipeWire Hub (`V`) & Legacy V4L2 Readiness:** Publishes `BoringCapture Camera` (`mode=provide`, isolated clock group) and `BoringCapture Mic` in PipeWire, with automatic `v4l2loopback` mirroring if loaded, an in-app Compatibility panel, and optional **Background Hub** mode (`--background-hub`). Muting local speakers (`M`) keeps Virtual Mic live.
- **Hardware VA-API Decode + Stride-Safe CPU Fallback:** Uses AMD/Intel `vajpegdec ! vapostproc` hardware MJPEG decode on 64px-aligned resolutions with automatic CPU fallback for uncompressed formats and non-64px widths (`720×480`, `1360×768`).
- **Pre-Tee Transforms & Unified Single-Clock Audio Recording (`R`):**
  - Rotation (`0°`–`270°`) and Deinterlace (`480i`/`1080i`) run upstream of the video `tee`, so Preview, Screenshots, Virtual Camera, and Recordings all match.
  - Recording taps the live DSP-filtered audio `tee` (single monotonic clock, includes `60/120 Hz` Anti-Hum filter) using a **100% GPL-free / `libgstlibav`-free codec ladder**:
    1. Hardware H.264 (`vah264enc` / `nvh264enc` / `v4l2h264enc`, `LGPL`) → `.mp4`
    2. Cisco OpenH264 (`openh264enc`, `BSD-2-Clause`) → `.mp4`
    3. VP8 Realtime (`vp8enc`, `LGPL`/`BSD-3-Clause`) → `.mkv`
    4. MJPEG (`jpegenc` for live raw frames, or zero-transcode `jpegparse` passthrough for MJPEG Instant Replay) → `.mkv`
  - Audio encodes via universal royalty-free **Opus** (`opusenc`, `gstreamer1.0-plugins-base`, `BSD-3-Clause` `libopus`). Pass `--codec-policy royalty-free` to restrict recording strictly to `VP8`/`MJPEG` + `Opus` (`.mkv`).
- **30-Second Instant Replay (`C`):** Rolling RAM ring buffer (`≤ 120 MB` video + `≤ 12 MB` PCM audio) working on both MJPEG and raw capture modes.
- **24/7 Stability & Self-Healing Hardware Controls:**
  - **Smart Idle Eco-Mode & Universal No-Signal Detection:** Drops `~97%` of pre-decode frames on MacroSilicon MS2109 `No Signal` frames, and runs a `1 Hz` pixel-variance flatness check for other cards/raw modes.
  - **Automatic Screen-Sleep Inhibitor:** Inhibits display dimming/sleep while live video is playing and releases on `No Signal` or disconnect.
  - **Software USB Bus Reset (`--reset-usb`):** 1-click **Reset USB Capture Card** (`USBDEVFS_RESET`) performs a soft USB bus re-enumeration without unplugging cables (zero-sudo with the included udev rule, or `pkexec` fallback). *Note: if an MS2109 MCU cold-locks its internal audio endpoint at `hw_ptr=0`, a physical USB unplug/replug is still required to cycle `5V VBUS` power.*
  - **Live Stereo dB Meter & Audio Controls:** Real-time `-60 dB → 0 dB` L/R level meter (`level`, `LGPL`), native `Gst.DeviceMonitor` Output Sink Picker, `300%` boost, `60/120 Hz` Anti-Hum notch filter, and A/V Sync delay.
  - **Zero-Leak Hotplug & `EBUSY` Auto-Recovery:** Bounded `RecoveryBackoff` (`3s → 6s → 12s`), per-device (`VID:PID:serial`) saved profiles, USB 2.0 port bottleneck warnings for SuperSpeed cards, clean `SIGTERM` recording finalization, and `boringcapture --doctor [--json]`.
- **Viewing & Productivity Toolkit:** Pure-kernel V4L2 discovery (9 FourCCs: `MJPG`, `YUYV`, `UYVY`, `NV12`, `YU12`, `YV12`, `RGB3`, `BGR3`, `XR24` + `STEPWISE`/`CONTINUOUS` intervals), live V4L2 ProcAmp color sliders, **Borderless PiP (`Alt+B`)** with idle cursor auto-hide, **Telemetry HUD (`I`)**, native PNG Screenshots + Clipboard (`S`), on-screen **QR/Barcode Scanner (`X`)** via GStreamer `zbar`, hardware-free `--test-pattern` mode, and optional **ADB Remote (`T`)**.

## Tested Hardware & Compatibility

- **Hardware-Verified (Live E2E Suite):** MacroSilicon **MS2109** (`534d:2109`, chip `0xA7`) on Ubuntu Linux (`7.0.0` kernel, Wayland + X11, PipeWire `1.6.2`, GTK `4.22`, AMD Radeon VA-API), including multi-day continuous uptime and USB hotplug recovery.
- **Standard V4L2/UVC Support (Implemented via Kernel `ioctl`s):** Any standard Linux V4L2/UVC HDMI capture card exposing `MJPG`, `YUYV`, `UYVY`, `NV12`, `YU12`, `YV12`, `RGB3`, `BGR3`, or `XR24` (such as MacroSilicon MS2130, Elgato Cam Link, Magewell USB Capture, Genki ShadowCast, and generic UVC dongles). Community hardware reports via `boringcapture --doctor --json` are welcome!

## Standalone & OSPO-Ready MIT Architecture

BoringCapture is a modular Python package (`boringcapture/`) that also builds into a **single standalone executable** (`dist/boringcapture` via Python stdlib `zipapp`), binding only to standard permissive/LGPL Linux system libraries:

- **Zero `pip` packages** (`dependencies = []` in [pyproject.toml](pyproject.toml))
- **Zero required external CLI tools** (no `ffmpeg`, `ffplay`, `v4l2-ctl`, `wl-copy`, `xdg-open`, `pw-dump`, `pactl`, or `gst-inspect-1.0`)
- **Zero `GPL` GStreamer plugins and zero `libgstlibav` linkage** — enforced in `tests/test_ci.py` and documented in [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), and [SECURITY.md](SECURITY.md)

## Quick Install

### Option 1: Native `.deb` Package (Ubuntu / Debian & IT Fleets)

Download `boringcapture_1.3.0_all.deb` from [GitHub Releases](https://github.com/getboring/BoringCapture/releases/latest) (or build locally), verify `SHA256SUMS`, and install:

```bash
bash packaging/deb/build_deb.sh
sudo apt install ./dist/boringcapture_1.3.0_all.deb
```

The `.deb` installs `/usr/bin/boringcapture`, desktop & AppStream metadata, MS2109/MS2130 `udev` stability rules, and an optional `boringcapture-hub.service` systemd user unit (`systemctl --user enable --now boringcapture-hub.service`).

### Option 2: User-Local Standalone Install (Any Linux Distro, Zero `sudo`)

```bash
git clone https://github.com/getboring/BoringCapture.git
cd BoringCapture
./install.sh
```

`install.sh` builds a standalone `zipapp` executable and installs it to `~/.local/bin/boringcapture` along with the desktop launcher and SVG icon. To uninstall cleanly: `./uninstall.sh`.

## System Requirements

Most modern Linux desktops already ship GTK4, PipeWire, and GStreamer. If anything is missing:

- **Ubuntu / Debian:**
  ```bash
  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-gtk4 gstreamer1.0-pipewire
  ```
- **Fedora:**
  ```bash
  sudo dnf install python3-gobject gtk4 libadwaita gstreamer1-plugins-good gstreamer1-plugins-bad-free gstreamer1-plugin-gtk4 pipewire-gstreamer
  ```
- **Arch Linux:**
  ```bash
  sudo pacman -S python-gobject gtk4 libadwaita gst-plugins-good gst-plugins-bad gst-plugin-gtk4 gst-plugin-pipewire gst-plugin-va
  ```

### Optional: MS2109 / MS2130 USB Stability & Zero-Sudo USB Reset Udev Rule

MacroSilicon MS2109 (`534d:2109`) and MS2130 (`345f:2130`) sticks can stall their USB audio endpoint if Linux USB autosuspend kicks in. The `.deb` installs this rule automatically; for manual installs:

```bash
sudo cp udev/70-ms2109.rules /etc/udev/rules.d/70-ms2109.rules && sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=534d && sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=345f && sudo udevadm trigger --subsystem-match=hidraw
```

## Keyboard Shortcuts

Press **`?`** (or **`F1`**) anytime inside the app to view the built-in shortcuts dialog.

| Key | Action |
| :--- | :--- |
| `V` | Toggle **Live HDMI Hub** (PipeWire Virtual Camera + Virtual Mic) |
| `C` | **Instant Replay** — save the last 30 seconds to MP4/MKV |
| `R` | Start / stop GPL-free **H.264/VP8/MJPEG + Opus recording** |
| `S` | **Screenshot** full-res PNG + copy to clipboard |
| `X` | **Scan QR / barcode** on the live HDMI screen (+ copy / open link) |
| `F` / `F11` | Toggle fullscreen (double-click video also works) |
| `Alt+B` | Toggle **Borderless Picture-in-Picture** mode |
| `I` | Toggle **Live Telemetry HUD** |
| `1` / `2` | Switch `1080p30` / `720p60` |
| `M` | Mute / unmute local speakers (keeps Virtual Mic live when Hub is ON) |
| `T` | Toggle optional ADB keyboard remote (when an ADB device is connected) |
| `?` / `F1` | Open in-app **Shortcuts & About** dialog |
| `Q` | Quit cleanly (finalizes any active recording) |

## Headless CLI Automation & MIT Python SDK

Because `boringcapture/hal/` and `boringcapture/media/` have zero GTK/display dependencies, BoringCapture runs over SSH, in systemd services, or embedded in Python scripts with `DISPLAY=` and `WAYLAND_DISPLAY=` empty:

```bash
boringcapture --headless --virtual-cam                           # 24/7 display-free PipeWire Virtual Camera Hub
boringcapture --snapshot frame.png --scan-qr --json              # Capture calibrated PNG + decode QR codes headlessly
boringcapture --record clip.mkv --duration 10 --codec-policy royalty-free
boringcapture --doctor --json                                    # Machine-readable hardware/PipeWire/GStreamer JSON
boringcapture --reset-usb /dev/video0                            # Software USBDEVFS_RESET recovery
```

```python
import boringcapture

with boringcapture.CaptureSession(mode="1080p30", codec_policy="royalty-free") as cam:
    png_bytes, w, h = cam.snapshot_png("frame.png")
    codes = cam.scan_qr()
    cam.record("clip.mkv", duration_s=5.0)
```

## Running Tests

```bash
python3 tests/test_ci.py             # 11-point headless CI suite (zero-GPL SPDX, CLI/SDK, zipapp, packaging)
python3 tests/test_hardware_e2e.py   # 11-point live hardware E2E suite (requires connected capture card)
```

## Acknowledgments

BoringCapture is licensed under the [MIT License](LICENSE). Design patterns and Linux hardware insights were adapted from these MIT-licensed open-source projects (full notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)):

- [D35P4C1T0/capture-view](https://github.com/D35P4C1T0/capture-view) (V4L2 mode discovery, virtual camera/mic workflow, `--doctor`, `--test-pattern`, `--no-config`, borderless PiP & telemetry HUD)
- [SaltedByte/TackleCast](https://github.com/SaltedByte/TackleCast) (bounded `RecoveryBackoff`, audio sink picker, idle cursor polish & USB telemetry)
- [TyRaS-SW/MPV-SW-Capture](https://github.com/TyRaS-SW/MPV-SW-Capture) (instant clips, audio boost & clipping warning, aspect presets)
- [Diclo-fenac/ps2-linux-capture](https://github.com/Diclo-fenac/ps2-linux-capture) (MS2109 Linux `60/120 Hz` anti-hum DSP, 4:3 + deinterlace)
- [canwdev/web-mediadevices-player](https://github.com/canwdev/web-mediadevices-player) (live video-frame QR code scanning)
- [yume-chan/ms2109-player](https://github.com/yume-chan/ms2109-player) (MS2109 USB descriptor & capture mode research)
- [loicyhuel/ms210x-tools](https://github.com/loicyhuel/ms210x-tools) (MS2109 `/dev/hidraw` XDATA chip probe)
