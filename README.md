<p align="center">
  <img src="assets/boringcapture.svg" alt="BoringCapture" width="112" />
</p>

<h1 align="center">BoringCapture</h1>

<p align="center">
  <strong>Standalone native Linux HDMI capture viewer &amp; zero-sudo PipeWire Virtual Camera / Mic Hub.</strong><br/>
  Built with GTK4, Libadwaita, and hardware-accelerated GStreamer VA-API — zero OBS, zero <code>pip</code> packages, zero <code>sudo</code>.
</p>

<p align="center">
  <a href="https://github.com/getboring/BoringCapture/actions/workflows/ci.yml"><img src="https://github.com/getboring/BoringCapture/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/getboring/BoringCapture/releases/latest"><img src="https://img.shields.io/github/v/release/getboring/BoringCapture?color=22c55e" alt="Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/platform-Linux%20(Wayland%20%7C%20X11)-blue.svg" alt="Linux" />
  <img src="https://img.shields.io/badge/stack-GTK4%20%7C%20Libadwaita%20%7C%20GStreamer%20%7C%20PipeWire-06b6d4.svg" alt="GTK4 GStreamer PipeWire" />
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="BoringCapture live window with Telemetry HUD" width="860" />
</p>

---

## Why BoringCapture?

Plug in any USB HDMI capture card (MacroSilicon MS2109 / MS2130, Elgato, Genki ShadowCast, UVC camera/console adapters) and view your source in a crisp, low-latency native window — **without locking out every other app on your PC**.

With one click on **Share (`V`)**, BoringCapture publishes your color-calibrated HDMI video and stereo audio directly into PipeWire as **`BoringCapture Camera`** and **`BoringCapture Mic`** — no `sudo`, no `v4l2loopback` kernel module required — so Chrome, Google Meet, Zoom, Discord, OBS, or local AI tools can use the feed at the exact same time you watch it.

## Key Features

- **Zero-Sudo Live HDMI Hub (`V`):** Exposes `BoringCapture Camera` (`Video/Source`, role `Camera`) and `BoringCapture Mic` (`Audio/Source`) natively in PipeWire (+ automatic `v4l2loopback` mirroring if loaded). Muting local speakers (`M`) keeps the Virtual Mic live.
- **Hardware VA-API Decode + Stride-Safe CPU Fallback:** AMD/Intel `vajpegdec ! vapostproc` hardware MJPEG decode with automatic CPU fallback for raw `YUYV`/`NV12` and non-64px-aligned resolutions (`720×480`, `1360×768`).
- **24/7 Always-On Stability:**
  - **Smart Idle Eco-Mode:** Drops ~98% of pre-decode frames on `No Signal` (MacroSilicon cards) and wakes back to full framerate on the very first live frame (`<33 ms`).
  - **Automatic Screen-Sleep Inhibitor:** Prevents display dimming/locking while live video is playing, and releases automatically on `No Signal` or disconnect.
  - **Zero-Leak Hotplug, Multi-Card Auto-Fallback & `EBUSY` Recovery:** Bounded `RecoveryBackoff` (`3s → 6s → 12s`), automatic fallback to a card's top advertised V4L2 mode, zero DRM FD leaks across reconnects, clean `SIGTERM` MP4 finalization, direct MS2109 `/dev/hidraw` chip probe, and `boringcapture --doctor`.
- **30-Second Instant Replay (`C`) & Single-Decode Recording (`R`):** Rolling compressed MJPEG RAM ring buffer (`≤ 120 MB`) + 100% GPL-free / `libgstlibav`-free encoder ladder (**VA-API/NVENC H.264** → **Cisco OpenH264** → **VP8** → **Zero-CPU Lossless MJPEG**) + royalty-free **Opus** audio (`--codec-policy royalty-free` available for strictly patent-free `VP8`/`MJPEG` + `Opus` `.mkv`).
- **Universal Source & Viewing Toolkit:**
  - Pure-kernel `VIDIOC_ENUM_*` V4L2 discovery & multi-card switcher (no `v4l2-ctl` needed).
  - Live hardware V4L2 ProcAmp sliders + `Neutral` / `Pro` / `Stock` presets.
  - Native `Gst.DeviceMonitor` Audio Output Sink Picker, `300%` boost, `60/120 Hz` Anti-Hum notch filter, and A/V Sync delay.
  - **Borderless PiP (`Alt+B`)**, Aspect (`Fit` / `Fill` / `4:3` / `16:9`), Rotation (`0°–270°`), Deinterlace (`480i`/`1080i`), **Telemetry HUD (`I`)**, and in-app **Shortcuts & About (`?`)**.
  - **Native PNG Screenshots (`S`)** + clipboard copy and **1-Click On-Screen QR Code Scanner (`X`)** via GStreamer `zbar` — works in every capture mode (`MJPG`, `YUYV`, `NV12`).
  - **Hardware-Free `--test-pattern` Mode:** Try the full UI, Virtual Camera, HUD, and shortcuts with built-in SMPTE color bars before plugging in hardware.
  - Optional **ADB Remote Mode (`T`)** when an Android TV / Portal TV device is connected over USB.

## Standalone & OSPO-Ready MIT Architecture

BoringCapture is a modular Python package (`boringcapture/`) that builds into a **single standalone executable** (`dist/boringcapture` via Python stdlib `zipapp`) relying only on standard permissive/LGPL Linux desktop system libraries (`GTK4`, `Libadwaita`, `GStreamer`, `PipeWire`):

- **Zero `pip` packages** (`dependencies = []` in `pyproject.toml` — no Pillow, OpenCV, pyzbar, or pyserial)
- **Zero required external CLI tools** (no `ffmpeg`, `ffplay`, `v4l2-ctl`, `wl-copy`, `xdg-open`, `pw-dump`, `pactl`, or `gst-inspect-1.0`)
- **Zero `GPL` plugins or `libgstlibav` linkage** — audited in [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), and [SECURITY.md](SECURITY.md)
- Works natively on both **Wayland** and **X11**

## Quick Install

```bash
git clone https://github.com/getboring/BoringCapture.git
cd BoringCapture
./install.sh
```

`install.sh` checks your system libraries, then copies a completely standalone executable to `~/.local/bin/boringcapture` along with the desktop launcher (`~/.local/share/applications/boringcapture.desktop`) and SVG icon.

To uninstall cleanly:
```bash
./uninstall.sh
```

### Native `.deb` Package (Ubuntu / Debian & Enterprise Fleets)

Build a turnkey `.deb` package bundling `/usr/bin/boringcapture`, AppStream metadata, MS2109/MS2130 `udev` stability rules, and an optional `boringcapture-hub.service` systemd user unit:

```bash
bash packaging/deb/build_deb.sh
sudo apt install ./dist/boringcapture_1.3.0_all.deb
```

## System Requirements

Most modern Linux desktops (Ubuntu GNOME, Fedora Workstation, Arch GNOME/KDE) already ship with GTK4, PipeWire, and GStreamer. If anything is missing:

- **Ubuntu / Debian:**
  ```bash
  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gst-plugins-base-1.0 \
    gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-gtk4 gstreamer1.0-pipewire
  ```
- **Fedora:**
  ```bash
  sudo dnf install python3-gobject gtk4 libadwaita gstreamer1-plugins-good \
    gstreamer1-plugins-bad-free gstreamer1-plugin-gtk4 pipewire-gstreamer
  ```
- **Arch Linux:**
  ```bash
  sudo pacman -S python-gobject gtk4 libadwaita gst-plugins-good gst-plugins-bad \
    gst-plugin-gtk4 gst-plugin-pipewire gst-plugin-va
  ```

### Optional: MS2109 USB Audio Stability Udev Rule

MacroSilicon MS2109 (`534d:2109`) capture sticks can stall their USB audio endpoint if Linux USB autosuspend kicks in. Install the included udev rule once to keep `power/control=on` across reboots and grant desktop-session `/dev/hidraw` access:

```bash
sudo cp udev/70-ms2109.rules /etc/udev/rules.d/70-ms2109.rules && \
  sudo udevadm control --reload-rules && \
  sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=534d --attr-match=idProduct=2109 && \
  sudo udevadm trigger --subsystem-match=hidraw
```

## Keyboard Shortcuts

Press **`?`** (or **`F1`**) anytime inside the app to view the built-in shortcuts dialog.

| Key | Action |
| :--- | :--- |
| `V` | Toggle **Live HDMI Hub** (PipeWire Virtual Camera + Virtual Mic) |
| `C` | **Instant Replay** — save the last 30 seconds to MP4/MKV |
| `R` | Start / stop GPL-free **H.264/VP8 + Opus recording** |
| `S` | **Screenshot** full-res PNG + copy to clipboard |
| `X` | **Scan QR code** on the live HDMI screen (+ copy / open link) |
| `F` / `F11` | Toggle fullscreen (double-click video also works) |
| `Alt+B` | Toggle **Borderless Picture-in-Picture** mode |
| `I` | Toggle **Live Telemetry HUD** |
| `1` / `2` | Switch `1080p30` / `720p60` |
| `M` | Mute / unmute local speakers (keeps Virtual Mic live when Hub is ON) |
| `T` | Toggle optional ADB keyboard remote (when an ADB device is connected) |
| `?` / `F1` | Open in-app **Shortcuts & About** dialog |
| `Q` | Quit cleanly (finalizes any active recording) |

## Headless CLI Automation & MIT Python SDK

Because BoringCapture's hardware (`hal/`) and media (`media/`) layers have zero GTK/display dependencies, companies, QA racks, and scripts can run it over SSH, in systemd services, or embedded directly in Python with `DISPLAY=` and `WAYLAND_DISPLAY=` empty:

```bash
boringcapture --headless --virtual-cam                           # 24/7 display-free PipeWire Virtual Camera Hub
boringcapture --snapshot frame.png --scan-qr --json              # Capture calibrated PNG + decode QR codes headlessly
boringcapture --record clip.mkv --duration 10 --codec-policy royalty-free
boringcapture --doctor --json                                    # Machine-readable fleet health JSON
```

```python
import boringcapture

with boringcapture.CaptureSession(mode="1080p30", codec_policy="royalty-free") as cam:
    png_bytes, w, h = cam.snapshot_png("frame.png")
    codes = cam.scan_qr()
    cam.record("clip.mkv", duration_s=5.0)
```

## CLI & Diagnostics

```bash
boringcapture --doctor [--json]                # Full in-process hardware, USB, HID, ALSA, PipeWire & GStreamer report
boringcapture --test-pattern --hud             # Try BoringCapture with built-in SMPTE color bars (no card required)
boringcapture --mode 720p60 --virtual-cam      # Launch straight into 720p60 Live HDMI Hub
boringcapture --codec-policy royalty-free      # Lock recordings to strictly royalty-free VP8/MJPEG + Opus (.mkv)
boringcapture --no-config --output-dir /tmp/bc # Ephemeral session without reading/writing settings.json
boringcapture --borderless --hud               # Launch as borderless PiP with Telemetry HUD
boringcapture --calibrate-only --profile neutral
boringcapture --stop                           # Gracefully stop any running instance
```

## Running Tests

```bash
python3 tests/test_ci.py             # Headless CI checks (AST independence, CLI, RecoveryBackoff)
python3 tests/test_hardware_e2e.py   # Full 11-point live hardware E2E suite (requires connected capture card)
```

## Acknowledgments

BoringCapture is licensed under the [MIT License](LICENSE). Design patterns and Linux hardware insights were adapted from these MIT-licensed open-source projects:

- [D35P4C1T0/capture-view](https://github.com/D35P4C1T0/capture-view) (V4L2 mode discovery, virtual camera/mic workflow, `--doctor`, `--test-pattern`, borderless PiP & telemetry HUD)
- [SaltedByte/TackleCast](https://github.com/SaltedByte/TackleCast) (bounded `RecoveryBackoff`, audio sink picker, USB telemetry)
- [TyRaS-SW/MPV-SW-Capture](https://github.com/TyRaS-SW/MPV-SW-Capture) (instant clips, audio boost & clipping warning, aspect presets)
- [Diclo-fenac/ps2-linux-capture](https://github.com/Diclo-fenac/ps2-linux-capture) (MS2109 Linux 60/120 Hz anti-hum DSP, 4:3 + deinterlace)
- [canwdev/web-mediadevices-player](https://github.com/canwdev/web-mediadevices-player) (live video-frame QR code scanning)
- [loicyhuel/ms210x-tools](https://github.com/loicyhuel/ms210x-tools) (MS2109 `/dev/hidraw` XDATA chip probe)
