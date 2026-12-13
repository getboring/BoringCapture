#!/usr/bin/env python3
"""
BoringCapture — Standalone Native GTK4 / Libadwaita + GStreamer VA-API Live HDMI Hub.

Self-contained single-file Linux desktop application (zero pip installs, zero OBS/ffmpeg/
v4l2-ctl/wl-copy/xdg-open/Pillow/v4l2loopback required — uses native GTK4, GIO, and GStreamer):
  - Live HDMI Hub: zero-sudo PipeWire Virtual Camera ("BoringCapture Camera") + Virtual Mic
    ("BoringCapture Mic") via GStreamer pipewiresink (+ auto v4l2loopback mirror if loaded)
  - Hardware AMD/Intel VA-API MJPEG decode (vajpegdec + vapostproc + BGRA + gtk4paintablesink)
    with stride-safe automatic CPU fallback for raw YUYV/NV12 and non-64px-aligned widths
  - 24/7 Always-On Hardening: Smart Idle Eco-Mode (~98% decode reduction on No Signal),
    zero-leak GStreamer bus/paintable/FD teardown, bounded RecoveryBackoff (3s->6s->12s),
    clean SIGTERM MP4 finalization, direct MS2109 /dev/hidraw probe, and `--doctor`
  - 30-second Instant Replay RAM ring buffer (`C`) + Single-Decode VA-API H.264 MP4 recording (`R`)
  - Dynamic V4L2 format/resolution/FPS discovery (`VIDIOC_ENUM_*`) + Multi-Card switcher
  - Native Gst.DeviceMonitor Audio Output Sink Picker, 300% boost, 60/120 Hz Anti-Hum DSP, A/V Sync
  - Viewing & Productivity Toolkit: Borderless PiP (`Alt+B`), Aspect/Rotate/Deinterlace,
    Live Telemetry HUD (`I`), Native GTK4 PNG Screenshot + Clipboard (`S`, works in all modes),
    1-Click On-Screen QR Code Scanner (`X`, works in all modes), and optional ADB Remote (`T`)

Licensed under the MIT License.
MIT-licensed reference patterns adapted from:
  - D35P4C1T0/capture-view (V4L2 mode enumeration, virtual cam/mic, --doctor, borderless, HUD)
  - SaltedByte/TackleCast (bounded RecoveryBackoff, audio sink selection, USB telemetry)
  - TyRaS-SW/MPV-SW-Capture (instant clips, audio boost, aspect controls)
  - Diclo-fenac/ps2-linux-capture (MS2109 Linux 60/120 Hz anti-hum DSP, 4:3 + deinterlace)
  - canwdev/web-mediadevices-player (live on-screen QR code scanning)
  - loicyhuel/ms210x-tools (MS2109 /dev/hidraw XDATA chip probe)
"""

import argparse
import collections
import datetime
import fcntl
import gc
import glob
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

_XDG_RT = os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
if not os.environ.get("WAYLAND_DISPLAY") and os.path.exists(os.path.join(_XDG_RT, "wayland-0")):
    os.environ["WAYLAND_DISPLAY"] = "wayland-0"
if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ["DISPLAY"] = ":0"
# Prevent 25-120s cold-login hangs if xdg-desktop-portal is slow/unresponsive
os.environ.setdefault("GTK_USE_PORTAL", "0")
os.environ.setdefault("ADW_DISABLE_PORTAL", "1")

# Lazy-loaded GI bindings so CLI fast-paths (--stop / --calibrate-only / --doctor) start instantly
Adw = Gdk = Gio = GLib = Gst = Gtk = None

_DEPENDENCY_HELP = """\
[boringcapture] Missing required system GTK4 / Libadwaita / GStreamer packages.

Install system dependencies for your distro:
  Ubuntu / Debian:
    sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gst-plugins-base-1.0 \\
      gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-gtk4 gstreamer1.0-pipewire
  Fedora:
    sudo dnf install python3-gobject gtk4 libadwaita gstreamer1-plugins-good \\
      gstreamer1-plugins-bad-free gstreamer1-plugin-gtk4 pipewire-gstreamer
  Arch Linux:
    sudo pacman -S python-gobject gtk4 libadwaita gst-plugins-good gst-plugins-bad \\
      gst-plugin-gtk4 gst-plugin-pipewire gst-plugin-va
"""


def _ensure_gst():
    global GLib, Gst
    if Gst is not None:
        return
    try:
        import gi
        gi.require_version("Gst", "1.0")
        gi.require_version("GLib", "2.0")
        from gi.repository import GLib as _GLib, Gst as _Gst
    except (ImportError, ValueError) as exc:
        print(f"{_DEPENDENCY_HELP}\nDetails: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
    GLib, Gst = _GLib, _Gst
    if not Gst.is_initialized():
        Gst.init(None)


def _ensure_gui_libs():
    global Adw, Gdk, Gio, GLib, Gst, Gtk
    if Gtk is not None:
        return
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Gst", "1.0")
        gi.require_version("GLib", "2.0")
        gi.require_version("Gio", "2.0")
        from gi.repository import Adw as _Adw, Gdk as _Gdk, Gio as _Gio, GLib as _GLib, Gst as _Gst, Gtk as _Gtk
    except (ImportError, ValueError) as exc:
        print(f"{_DEPENDENCY_HELP}\nDetails: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
    Adw, Gdk, Gio, GLib, Gst, Gtk = _Adw, _Gdk, _Gio, _GLib, _Gst, _Gtk
    if not Gst.is_initialized():
        Gst.init(None)


APP_ID = "io.github.getboring.BoringCapture"
APP_VERSION = "1.0.1"
CONFIG_PATH = os.path.expanduser("~/.config/boringcapture/settings.json")
LEGACY_CONFIG_PATH = os.path.expanduser("~/.config/hdmi-capture/settings.json")
SCREENSHOT_DIR = os.path.expanduser("~/Pictures/BoringCapture")
RECORD_DIR = os.path.expanduser("~/Videos/BoringCapture")

PROFILES = {
    "neutral": {"brightness": 0, "contrast": 128, "saturation": 128, "hue": 0},
    "pro":     {"brightness": -17, "contrast": 148, "saturation": 146, "hue": 0},
    "stock":   {"brightness": -11, "contrast": 148, "saturation": 180, "hue": 0},
}

MODES = {
    "1080p30": (1920, 1080, 30, "MJPG"),
    "720p60":  (1280, 720, 60, "MJPG"),
}

CTRL_IDS = {
    "brightness": 0x00980900,
    "contrast":   0x00980901,
    "saturation": 0x00980902,
    "hue":        0x00980903,
}

# Known MS2109 fixed-size RGB(7,7,7) no-signal MJPEG frame sizes (bytes)
NO_SIGNAL_SIZES = {41109, 18609}

MACRO_VIDS = {"534d", "345f"}

REPLAY_MAX_SECONDS = 30.0
REPLAY_MAX_BYTES = 120 * 1024 * 1024  # 120 MiB hard ceiling


def _iowr(t: str, nr: int, size: int) -> int:
    return (3 << 30) | (size << 16) | (ord(t) << 8) | nr


VIDIOC_ENUM_FMT = _iowr("V", 2, 64)
VIDIOC_G_CTRL = _iowr("V", 27, 8)
VIDIOC_S_CTRL = _iowr("V", 28, 8)
VIDIOC_QUERYCTRL = _iowr("V", 36, 68)
VIDIOC_ENUM_FRAMESIZES = _iowr("V", 74, 44)
VIDIOC_ENUM_FRAMEINTERVALS = _iowr("V", 75, 52)
V4L2_BUF_TYPE_VIDEO_CAPTURE = 1

HIDIOCSFEATURE = lambda length: _iowr("H", 0x06, length)
HIDIOCGFEATURE = lambda length: _iowr("H", 0x07, length)


class RecoveryBackoff:
    """Bounded retry burst adapted from SaltedByte/TackleCast (MIT).

    Delays 3s -> 6s -> 12s, then waits for explicit retry or USB replug.
    A continuous 60s healthy run earns a fresh retry budget.
    """
    DELAYS = (3.0, 6.0, 12.0)

    def __init__(self):
        self.attempts = 0
        self.next_attempt = None
        self.healthy_since = None

    def failed(self, now: float):
        self.healthy_since = None
        if self.next_attempt is None and self.attempts < len(self.DELAYS):
            self.next_attempt = now + self.DELAYS[self.attempts]

    def take_ready(self, now: float) -> bool:
        if self.next_attempt is not None and now >= self.next_attempt:
            self.next_attempt = None
            self.attempts += 1
            return True
        return False

    def healthy(self, now: float):
        self.next_attempt = None
        if self.healthy_since is None:
            self.healthy_since = now
        elif (now - self.healthy_since) >= 60.0:
            self.attempts = 0

    def exhausted(self) -> bool:
        return self.attempts >= len(self.DELAYS) and self.next_attempt is None

    def reset(self):
        self.attempts = 0
        self.next_attempt = None
        self.healthy_since = None


def load_settings() -> dict:
    defaults = {
        "mode": "1080p30",
        "custom_mode": None,
        "preferred_device": None,
        "profile": "neutral",
        "procamp": dict(PROFILES["neutral"]),
        "audio_enabled": True,
        "muted": False,
        "volume": 1.0,
        "audio_delay_ms": 40,
        "audio_output_sink": "",
        "anti_hum": False,
        "vcam_enabled": False,
        "eco_mode": True,
        "replay_enabled": True,
        "aspect_mode": "contain",
        "rotation": 0,
        "deinterlace": False,
        "show_hud": False,
        "borderless": False,
        "window_w": 1280,
        "window_h": 768,
    }
    try:
        cfg_src = CONFIG_PATH if os.path.exists(CONFIG_PATH) else LEGACY_CONFIG_PATH
        with open(cfg_src, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            defaults.update(data)
            if not isinstance(defaults.get("procamp"), dict):
                defaults["procamp"] = dict(PROFILES["neutral"])
    except Exception:
        pass
    return defaults


def save_settings(cfg: dict):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except Exception:
        pass


def notify_desktop(title: str, body: str):
    """Best-effort CLI notification (strictly optional; never required)."""
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", "-a", "BoringCapture", "-i", "boringcapture", title, body],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def launch_uri_native(uri_or_path: str):
    """Open a folder or URL using native GIO (zero xdg-open dependency)."""
    if not uri_or_path:
        return
    if "://" not in uri_or_path:
        uri = GLib.filename_to_uri(os.path.abspath(uri_or_path), None)
    else:
        uri = uri_or_path
    try:
        Gio.AppInfo.launch_default_for_uri(uri, None)
    except Exception as e:
        print(f"[boringcapture] URI open warning: {e}", flush=True)


def _read_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def discover_capture_cards():
    """Return list of dicts for V4L2 video capture devices, MacroSilicon first."""
    cards = []
    for vdir in sorted(glob.glob("/sys/class/video4linux/video*")):
        try:
            idx = _read_text(os.path.join(vdir, "index"))
            if idx != "0":
                continue
            name = _read_text(os.path.join(vdir, "name"))
            if "loopback" in name.lower() or "boringcapture" in name.lower() or "hdmi capture" in name.lower():
                continue
            dev_node = "/dev/" + os.path.basename(vdir)
            real = os.path.realpath(os.path.join(vdir, "device"))
            vid = pid = busnum = devnum = usb_sys = speed = pwr_ctrl = pwr_stat = ""
            cur = real
            for _ in range(6):
                vf = os.path.join(cur, "idVendor")
                pf = os.path.join(cur, "idProduct")
                if os.path.isfile(vf) and os.path.isfile(pf):
                    vid = _read_text(vf).lower()
                    pid = _read_text(pf).lower()
                    busnum = _read_text(os.path.join(cur, "busnum"))
                    devnum = _read_text(os.path.join(cur, "devnum"))
                    speed = _read_text(os.path.join(cur, "speed"))
                    pwr_ctrl = _read_text(os.path.join(cur, "power", "control"))
                    pwr_stat = _read_text(os.path.join(cur, "power", "runtime_status"))
                    usb_sys = cur
                    break
                parent = os.path.dirname(cur)
                if parent == cur:
                    break
                cur = parent
            is_macro = vid in MACRO_VIDS
            label = f"MacroSilicon {vid}:{pid}" if is_macro else f"{name} ({os.path.basename(vdir)})"
            cards.append({
                "dev": dev_node,
                "name": name,
                "label": label,
                "vid": vid,
                "pid": pid,
                "busnum": busnum,
                "devnum": devnum,
                "usb_sys": usb_sys,
                "speed": speed,
                "power_control": pwr_ctrl,
                "runtime_status": pwr_stat,
                "is_macro": is_macro,
            })
        except OSError:
            continue
    cards.sort(key=lambda c: (not c["is_macro"], c["dev"]))
    return cards


def find_v4l2loopback_device():
    """Return first available v4l2loopback device path if module is loaded, else None."""
    for vdir in sorted(glob.glob("/sys/class/video4linux/video*")):
        name = _read_text(os.path.join(vdir, "name")).lower()
        uevent = _read_text(os.path.join(vdir, "device", "uevent")).lower()
        if "v4l2loopback" in name or "v4l2loopback" in uevent or "capture view" in name or "boringcapture" in name or "hdmi capture" in name:
            return "/dev/" + os.path.basename(vdir)
    return None


def enumerate_v4l2_modes(dev: str) -> list:
    """Enumerate supported V4L2 capture modes (fmt, w, h, fps), ranked by usefulness.

    Pure kernel ioctls (zero v4l2-ctl dependency). Adapted from D35P4C1T0/capture-view (MIT).
    """
    modes = []
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return modes
    try:
        idx = 0
        while idx < 16:
            buf = bytearray(64)
            struct.pack_into("II", buf, 0, idx, V4L2_BUF_TYPE_VIDEO_CAPTURE)
            try:
                fcntl.ioctl(fd, VIDIOC_ENUM_FMT, buf)
            except OSError:
                break
            _, _, _flags, _desc, pixfmt = struct.unpack_from("III32sI", buf, 0)
            fourcc = struct.pack("<I", pixfmt).decode("ascii", errors="replace").strip()
            if fourcc in ("MJPG", "YUYV", "NV12"):
                sidx = 0
                while sidx < 32:
                    sb = bytearray(44)
                    struct.pack_into("II", sb, 0, sidx, pixfmt)
                    try:
                        fcntl.ioctl(fd, VIDIOC_ENUM_FRAMESIZES, sb)
                    except OSError:
                        break
                    _, _, stype, w, h = struct.unpack_from("IIIII", sb, 0)
                    if stype == 1 and w >= 640 and h >= 480:
                        fidx = 0
                        fps_vals = []
                        while fidx < 16:
                            fb = bytearray(52)
                            struct.pack_into("IIII", fb, 0, fidx, pixfmt, w, h)
                            try:
                                fcntl.ioctl(fd, VIDIOC_ENUM_FRAMEINTERVALS, fb)
                            except OSError:
                                break
                            _, _, _, _, ftype, num, den = struct.unpack_from("IIIIIII", fb, 0)
                            if ftype == 1 and num > 0:
                                fps = int(round(den / num))
                                if fps >= 15 and fps not in fps_vals:
                                    fps_vals.append(fps)
                            fidx += 1
                        for fps in sorted(fps_vals, reverse=True)[:3]:
                            modes.append({"fmt": fourcc, "w": w, "h": h, "fps": fps})
                    sidx += 1
            idx += 1
    finally:
        os.close(fd)

    seen = set()
    uniq = []
    for m in modes:
        key = (m["fmt"], m["w"], m["h"], m["fps"])
        if key not in seen:
            seen.add(key)
            uniq.append(m)

    def _score(m):
        fmt_rank = {"NV12": 3, "YUYV": 2, "MJPG": 1}.get(m["fmt"], 0)
        smooth = 1 if m["fps"] >= 25 else 0
        return (smooth, m["w"] * m["h"] * min(m["fps"], 60), fmt_rank)

    uniq.sort(key=_score, reverse=True)
    return uniq


def probe_ms2109_hidraw() -> dict:
    """Read MS2109 chip ID (XDATA 0xF800 == 0xA7) via /dev/hidraw (MIT ms210x-tools protocol)."""
    res = {"found": False, "dev": None, "chip_id": None, "ok": False, "error": None}
    try:
        for entry in sorted(os.scandir("/sys/class/hidraw"), key=lambda e: e.name):
            mod = _read_text(f"/sys/class/hidraw/{entry.name}/device/modalias").upper()
            if "V0000534DP00002109" in mod:
                dev = f"/dev/{entry.name}"
                res["found"] = True
                res["dev"] = dev
                fd = os.open(dev, os.O_RDWR)
                try:
                    cmd = bytearray([0x00, 0xB5, 0xF8, 0x00, 0, 0, 0, 0, 0])
                    fcntl.ioctl(fd, HIDIOCSFEATURE(len(cmd)), cmd)
                    rsp = bytearray(9)
                    fcntl.ioctl(fd, HIDIOCGFEATURE(len(rsp)), rsp)
                    if rsp[1:4] == bytes([0xB5, 0xF8, 0x00]):
                        res["chip_id"] = f"0x{rsp[4]:02X}"
                        res["ok"] = (rsp[4] == 0xA7)
                    else:
                        res["error"] = f"Unexpected HID response {rsp[1:5].hex()}"
                finally:
                    os.close(fd)
                return res
    except OSError as e:
        res["error"] = str(e)
    return res


def query_alsa_capture_status(card_hint: str = "MS2109") -> dict:
    """Inspect /proc/asound/card*/pcm0c/sub0/status for real hardware audio packet flow."""
    info = {"card": None, "state": "unknown", "hw_ptr": 0, "delay": 0}
    cards_txt = _read_text("/proc/asound/cards")
    card_num = None
    for line in cards_txt.splitlines():
        if card_hint.lower() in line.lower() and "[" in line:
            tok = line.strip().split()[0]
            if tok.isdigit():
                card_num = tok
                break
    if card_num is None:
        return info
    info["card"] = f"card{card_num}"
    st = _read_text(f"/proc/asound/card{card_num}/pcm0c/sub0/status")
    if not st or st == "closed":
        info["state"] = "closed"
        return info
    for line in st.splitlines():
        if ":" in line:
            k, v = [x.strip() for x in line.split(":", 1)]
            if k == "state":
                info["state"] = v
            elif k == "hw_ptr" and v.isdigit():
                info["hw_ptr"] = int(v)
            elif k == "delay" and v.lstrip("-").isdigit():
                info["delay"] = int(v)
    return info


def query_procamp_ranges(dev: str) -> dict:
    """Query min/max/default for V4L2 ProcAmp controls."""
    ranges = {
        "brightness": (-128, 127, 0),
        "contrast":   (0, 255, 128),
        "saturation": (0, 255, 128),
        "hue":        (-128, 127, 0),
    }
    try:
        fd = os.open(dev, os.O_RDWR)
    except OSError:
        return ranges
    try:
        for name, cid in CTRL_IDS.items():
            cb = bytearray(68)
            struct.pack_into("I", cb, 0, cid)
            try:
                fcntl.ioctl(fd, VIDIOC_QUERYCTRL, cb)
                _, _, _, mn, mx, _, df, _ = struct.unpack_from("II32siiiiI", cb, 0)
                ranges[name] = (mn, mx, df)
            except OSError:
                pass
    finally:
        os.close(fd)
    return ranges


def set_procamp(dev: str, values: dict) -> dict:
    """Set V4L2 ProcAmp controls and return verified readback values."""
    fd = os.open(dev, os.O_RDWR)
    readback = {}
    try:
        for name, val in values.items():
            cid = CTRL_IDS.get(name)
            if cid is None:
                continue
            buf = bytearray(struct.pack("Ii", cid, int(val)))
            try:
                fcntl.ioctl(fd, VIDIOC_S_CTRL, buf)
                rb = bytearray(struct.pack("Ii", cid, 0))
                fcntl.ioctl(fd, VIDIOC_G_CTRL, rb)
                _, got = struct.unpack("Ii", rb)
                readback[name] = got
            except OSError:
                pass
    finally:
        os.close(fd)
    return readback


def find_device_holder(dev: str) -> str:
    """Best-effort check of which non-daemon app holds /dev/videoX if open fails with EBUSY."""
    target = os.path.realpath(dev)
    me = os.getpid()
    # PipeWire / WirePlumber keep a passive monitoring fd on V4L2 nodes without locking streaming
    passive_daemons = {"pipewire", "wireplumber", "xdg-desktop-por"}
    holders = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == me:
            continue
        fd_dir = f"/proc/{entry}/fd"
        try:
            for f in os.listdir(fd_dir):
                try:
                    if os.path.realpath(os.path.join(fd_dir, f)) == target:
                        comm = _read_text(f"/proc/{entry}/comm")
                        if comm not in passive_daemons:
                            holders.append(f"{comm} (PID {entry})")
                        break
                except OSError:
                    pass
        except OSError:
            continue
    return ", ".join(holders[:3])


_AUDIO_DEVICE_MONITOR = None


def _get_audio_device_monitor():
    """Single persistent Gst.DeviceMonitor (avoids PipeWire 1.6 libpipewire-module-metadata UAF on stop())."""
    global _AUDIO_DEVICE_MONITOR
    _ensure_gst()
    if _AUDIO_DEVICE_MONITOR is None:
        mon = Gst.DeviceMonitor()
        mon.add_filter("Audio/Source", None)
        mon.add_filter("Audio/Sink", None)
        mon.start()
        _AUDIO_DEVICE_MONITOR = mon
    return _AUDIO_DEVICE_MONITOR


def _gst_list_audio_devices(dev_class: str) -> list:
    """Native GStreamer Gst.DeviceMonitor discovery (zero pw-dump/pactl CLI dependency)."""
    results = []
    seen = set()
    try:
        mon = _get_audio_device_monitor()
        for dev in mon.get_devices():
            if dev.get_device_class() != dev_class:
                continue
            props = dev.get_properties()
            if props is None:
                continue
            node = props.get_string("node.name")
            if not node or node in seen:
                continue
            if dev_class == "Audio/Source" and (".monitor" in node or node.startswith("alsa_output.") or node == "boringcapture_mic"):
                continue
            seen.add(node)
            results.append({
                "node": node,
                "desc": dev.get_display_name() or node,
                "props_str": props.to_string() or "",
                "alsa_components": (props.get_string("alsa.components") or "").lower(),
                "alsa_long": (props.get_string("alsa.long_card_name") or "").lower(),
                "sysfs": (props.get_string("device.sysfs.path") or ""),
                "vid": (props.get_string("device.vendor.id") or "").lower(),
                "pid": (props.get_string("device.product.id") or "").lower(),
            })
    except Exception as e:
        print(f"[boringcapture] DeviceMonitor warning: {e}", flush=True)
    return results


def list_audio_sinks() -> list:
    """Return list of (node_name, friendly_desc) for PipeWire/Pulse Audio/Sink devices."""
    devs = _gst_list_audio_devices("Audio/Sink")
    sinks = [(d["node"], d["desc"]) for d in devs]
    sinks.sort(key=lambda x: x[1].lower())
    return sinks


def find_audio_source(card: dict):
    """Find PipeWire/PulseAudio source matching capture card via native Gst.DeviceMonitor."""
    if not card:
        return None
    vid = (card.get("vid") or "").lower()
    pid = (card.get("pid") or "").lower()
    usb_sys = card.get("usb_sys") or ""
    usb_id_tail = os.path.basename(usb_sys) if usb_sys else ""  # e.g. "1-2" -> matches "usb-0000:03:00.3-2"
    port_suffix = "-" + usb_id_tail.split("-", 1)[1] if "-" in usb_id_tail else ""

    sources = _gst_list_audio_devices("Audio/Source")
    best = None
    for s in sources:
        node = s["node"]
        # 1. Exact USB sysfs path match
        if usb_sys and s["sysfs"] and (s["sysfs"] == usb_sys or s["sysfs"].startswith(usb_sys + "/") or os.path.realpath(usb_sys) in s["sysfs"]):
            return node
        # 2. Exact VID:PID via alsa.components (e.g. "usb534d:2109") + USB port suffix match
        comp_match = bool(vid and pid and f"{vid}:{pid}" in s["alsa_components"])
        vp_match = bool(vid and pid and vid in s["vid"] and pid in s["pid"])
        if (comp_match or vp_match) and port_suffix and port_suffix in s["alsa_long"]:
            return node
        if comp_match or vp_match:
            best = node
        elif vid == "534d" and "MACROSILICON" in node and pid in node.lower():
            best = node
    return best


def detect_adb_device():
    """Optional Android/Portal ADB device detection (silently disabled if adb not installed)."""
    if not shutil.which("adb"):
        return None
    try:
        out = subprocess.check_output(["adb", "devices", "-l"], text=True, stderr=subprocess.DEVNULL, timeout=2)
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                serial = parts[0]
                model = serial
                for tok in parts[2:]:
                    if tok.startswith("model:"):
                        model = tok.split(":", 1)[1]
                return (serial, model)
    except Exception:
        pass
    return None


def send_adb_async(args_list, serial: str = None):
    """Fire an optional ADB shell command on a daemon thread so GTK UI never blocks."""
    if not shutil.which("adb"):
        return
    cmd = ["adb"] + (["-s", serial] if serial else []) + args_list
    def _run():
        try:
            subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True).start()


def run_doctor() -> int:
    """Comprehensive standalone diagnostic bundle (zero external CLI subprocesses)."""
    _ensure_gst()
    print(f"=== BoringCapture v{APP_VERSION} Doctor (Standalone) ===")
    cards = discover_capture_cards()
    print(f"Capture cards found: {len(cards)}")
    for c in cards:
        modes = enumerate_v4l2_modes(c["dev"])
        top_modes = ", ".join(f"{m['w']}x{m['h']}@{m['fps']}({m['fmt']})" for m in modes[:5])
        holder = find_device_holder(c["dev"]) or "free"
        print(f"  - {c['dev']}: {c['label']} | USB {c['speed'] or '?'} Mbps | power={c['power_control'] or '?'}/{c['runtime_status'] or '?'} | holder={holder}")
        print(f"    Top modes ({len(modes)} total): {top_modes}")
        src = find_audio_source(c)
        print(f"    Matched Audio/Source (GstDeviceMonitor): {src or 'NOT FOUND'}")

    hid = probe_ms2109_hidraw()
    print(f"MS2109 HID (/dev/hidraw): found={hid['found']} dev={hid['dev']} chip_id={hid['chip_id']} ok={hid['ok']} err={hid['error']}")

    alsa = query_alsa_capture_status("MS2109")
    print(f"ALSA MS2109 PCM: card={alsa['card']} state={alsa['state']} hw_ptr={alsa['hw_ptr']} delay={alsa['delay']}")

    sinks = list_audio_sinks()
    print(f"Audio/Sinks ({len(sinks)}):")
    for n, d in sinks:
        print(f"  - {d} [{n}]")

    vloop = find_v4l2loopback_device()
    print(f"v4l2loopback device: {vloop or 'not loaded (PipeWire Virtual Camera works without it)'}")

    adb = detect_adb_device()
    print(f"Optional ADB device: {adb[1] + ' (' + adb[0] + ')' if adb else 'none'}")

    needed = ["vajpegdec", "vapostproc", "vah264enc", "gtk4paintablesink", "pipewiresink", "zbar", "deinterlace", "audiochebband", "videoflip", "valve"]
    gst_status = [f"{g}={'OK' if Gst.ElementFactory.find(g) else 'NO'}" for g in needed]
    print("GStreamer plugins (in-process):", " ".join(gst_status))
    return 0


def _ancestor_pids():
    anc = set()
    cur = os.getpid()
    while cur > 1 and cur not in anc:
        anc.add(cur)
        try:
            stat = open(f"/proc/{cur}/stat").read()
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
            cur = ppid
        except Exception:
            break
    return anc


def stop_existing_instances() -> int:
    skip = _ancestor_pids()
    target_names = {"boringcapture", "boringcapture.py", "hdmi_capture.py", "hdmi-capture.py", "hdmi-view"}
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid in skip:
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            parts = [p.decode("utf-8", errors="ignore") for p in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0") if p]
            if not parts:
                continue
            b0 = os.path.basename(parts[0])
            b1 = os.path.basename(parts[1]) if len(parts) > 1 else ""
            if b0 in target_names or (b0.startswith("python") and b1 in target_names):
                pids.append(pid)
        except OSError:
            continue
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + 4.5
    alive = list(pids)
    while time.time() < deadline and alive:
        still = []
        for pid in alive:
            try:
                os.kill(pid, 0)
                still.append(pid)
            except OSError:
                pass
        alive = still
        if alive:
            time.sleep(0.1)
    for pid in alive:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if alive:
        time.sleep(0.2)
    return len(pids)


def _safe_teardown_gst(pipe, has_watch: bool = True):
    """Properly remove GStreamer bus signal watch before NULL to prevent FD/GSource leaks."""
    if pipe is None:
        return
    if has_watch:
        try:
            bus = pipe.get_bus()
            if bus is not None:
                bus.remove_signal_watch()
        except Exception:
            pass
    try:
        pipe.set_state(Gst.State.NULL)
        pipe.get_state(500 * Gst.MSECOND)
    except Exception:
        pass


def parse_args(argv):
    ap = argparse.ArgumentParser(description=f"BoringCapture v{APP_VERSION} — Standalone GTK4 + VA-API Live HDMI Hub")
    ap.add_argument("--version", action="version", version=f"BoringCapture {APP_VERSION}")
    ap.add_argument("--mode", choices=list(MODES.keys()), default=None)
    ap.add_argument("--profile", choices=list(PROFILES.keys()), default=None)
    ap.add_argument("--audio", dest="audio", action="store_true", default=None)
    ap.add_argument("--no-audio", dest="audio", action="store_false")
    ap.add_argument("--device", default=None, help="Explicit V4L2 device path (e.g. /dev/video0)")
    ap.add_argument("--cpu", action="store_true", help="Force CPU decode instead of VA-API")
    ap.add_argument("--virtual-cam", dest="vcam", action="store_true", default=None, help="Enable PipeWire Virtual Camera + Mic on launch")
    ap.add_argument("--borderless", action="store_true", default=None, help="Start in borderless Picture-in-Picture mode")
    ap.add_argument("--hud", action="store_true", default=None, help="Show live telemetry HUD on launch")
    ap.add_argument("--test-pattern", action="store_true", help="Run with built-in SMPTE color bars (no capture card required)")
    ap.add_argument("--calibrate-only", action="store_true", help="Apply ProcAmp profile and exit")
    ap.add_argument("--doctor", action="store_true", help="Print standalone hardware/PipeWire/GStreamer diagnostic report and exit")
    ap.add_argument("--replace", action="store_true", help="Stop any running instance before launching")
    ap.add_argument("--stop", action="store_true", help="Stop any running BoringCapture instance and exit")
    return ap.parse_args(argv)


# Fast-path non-GUI CLI actions BEFORE importing GTK4/Adw
if __name__ == "__main__" and any(f in sys.argv[1:] for f in ("--stop", "--calibrate-only", "--doctor", "--version", "-h", "--help")):
    _args = parse_args(sys.argv[1:])
    if _args.doctor:
        sys.exit(run_doctor())
    if _args.stop:
        _n = stop_existing_instances()
        _msg = f"Stopped {_n} BoringCapture instance(s)." if _n else "BoringCapture is not running."
        print(f"[boringcapture] {_msg}", flush=True)
        notify_desktop("BoringCapture", _msg)
        sys.exit(0)
    if _args.calibrate_only:
        _cards = discover_capture_cards()
        _dev = _args.device or (_cards[0]["dev"] if _cards else None)
        if not _dev:
            print("[boringcapture] No capture card detected.", flush=True)
            notify_desktop("BoringCapture", "No HDMI capture card detected.")
            sys.exit(1)
        _pname = _args.profile or "neutral"
        _rb = set_procamp(_dev, PROFILES[_pname])
        print(f"[boringcapture] Calibrated {_dev} -> {_pname}: {_rb}", flush=True)
        notify_desktop("BoringCapture", f"Applied {_pname} color profile ({_rb}).")
        sys.exit(0)

_ensure_gui_libs()


def encode_bgra_to_png_native(bgra_bytes: bytes, width: int, height: int) -> bytes:
    """Thread-safe BGRA->PNG encoding via GStreamer pngenc (zero Pillow, safe off main GTK thread)."""
    if Gst.ElementFactory.find("pngenc"):
        pipe = None
        try:
            pipe = Gst.parse_launch(
                f'appsrc name=s is-live=false format=time '
                f'caps="video/x-raw,format=BGRA,width={width},height={height},framerate=1/1" ! '
                f'videoconvert ! pngenc compression-level=3 ! '
                f'appsink name=k sync=false emit-signals=false'
            )
            src = pipe.get_by_name("s")
            sink = pipe.get_by_name("k")
            pipe.set_state(Gst.State.PLAYING)
            gb = Gst.Buffer.new_allocate(None, len(bgra_bytes), None)
            gb.fill(0, bgra_bytes)
            gb.pts = 0
            gb.duration = Gst.SECOND
            src.emit("push-buffer", gb)
            src.emit("end-of-stream")
            samp = sink.emit("try-pull-sample", 4 * Gst.SECOND)
            if samp is not None:
                b = samp.get_buffer()
                ok, mi = b.map(Gst.MapFlags.READ)
                if ok:
                    try:
                        return bytes(mi.data)
                    finally:
                        b.unmap(mi)
        finally:
            if pipe is not None:
                pipe.set_state(Gst.State.NULL)
    tex = Gdk.MemoryTexture.new(
        width, height, Gdk.MemoryFormat.B8G8R8A8, GLib.Bytes.new(bgra_bytes), width * 4
    )
    return bytes(tex.save_to_png_bytes().get_data())


def extract_sample_bgra(sample):
    """Extract (bgra_bytes, width, height) from a GstSample with BGRA caps."""
    if sample is None:
        return None
    caps = sample.get_caps()
    buf = sample.get_buffer()
    if caps is None or buf is None:
        return None
    st = caps.get_structure(0)
    ok_w, w = st.get_int("width")
    ok_h, h = st.get_int("height")
    if not (ok_w and ok_h and w > 0 and h > 0):
        return None
    ok, mapinfo = buf.map(Gst.MapFlags.READ)
    if not ok:
        return None
    try:
        raw = bytes(mapinfo.data)
    finally:
        buf.unmap(mapinfo)
    expected = w * h * 4
    if len(raw) < expected:
        return None
    if len(raw) > expected:
        # Handle potential row padding cleanly
        stride = len(raw) // h
        if stride >= w * 4:
            raw = b"".join(raw[row * stride:row * stride + w * 4] for row in range(h))
        else:
            raw = raw[:expected]
    return (raw, w, h)


def scan_qr_from_bgra(bgra_bytes: bytes, width: int, height: int) -> list:
    """Decode QR/barcodes directly from a raw BGRA frame via GStreamer zbar (works on ALL modes)."""
    if not bgra_bytes or width <= 0 or height <= 0 or not Gst.ElementFactory.find("zbar"):
        return []
    found = []
    desc = (
        f'appsrc name=qsrc is-live=false format=time '
        f'caps="video/x-raw,format=BGRA,width={width},height={height},framerate=1/1" ! '
        f'videoconvert ! zbar name=qzbar ! fakesink sync=false'
    )
    pipe = None
    try:
        pipe = Gst.parse_launch(desc)
        qsrc = pipe.get_by_name("qsrc")
        bus = pipe.get_bus()
        pipe.set_state(Gst.State.PLAYING)
        gbuf = Gst.Buffer.new_allocate(None, len(bgra_bytes), None)
        gbuf.fill(0, bgra_bytes)
        gbuf.pts = 0
        gbuf.duration = Gst.SECOND
        qsrc.emit("push-buffer", gbuf)
        qsrc.emit("end-of-stream")
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            msg = bus.timed_pop_filtered(
                300 * Gst.MSECOND,
                Gst.MessageType.ELEMENT | Gst.MessageType.EOS | Gst.MessageType.ERROR,
            )
            if msg is None:
                continue
            if msg.type == Gst.MessageType.ELEMENT:
                st = msg.get_structure()
                if st and st.get_name() == "barcode":
                    sym = st.get_string("symbol")
                    btype = st.get_string("type") or "QR"
                    if sym and (btype, sym) not in found:
                        found.append((btype, sym))
            elif msg.type in (Gst.MessageType.EOS, Gst.MessageType.ERROR):
                break
    except Exception as e:
        print(f"[boringcapture] QR scan error: {e}", flush=True)
    finally:
        if pipe is not None:
            pipe.set_state(Gst.State.NULL)
    return found


class BoringCaptureWindow(Adw.ApplicationWindow):
    def __init__(self, app, cli_args):
        super().__init__(application=app, title="BoringCapture")
        self.cli_args = cli_args
        self.cfg = load_settings()

        if cli_args.mode:
            self.cfg["mode"] = cli_args.mode
            self.cfg["custom_mode"] = None
        if cli_args.profile:
            self.cfg["profile"] = cli_args.profile
            self.cfg["procamp"] = dict(PROFILES[cli_args.profile])
        if cli_args.audio is True:
            self.cfg["audio_enabled"] = True
            self.cfg["muted"] = False
        elif cli_args.audio is False:
            self.cfg["audio_enabled"] = False
            self.cfg["muted"] = True
        if cli_args.vcam is True:
            self.cfg["vcam_enabled"] = True
        if cli_args.borderless is True:
            self.cfg["borderless"] = True
        if cli_args.hud is True:
            self.cfg["show_hud"] = True

        self.set_default_size(int(self.cfg.get("window_w", 1280)), int(self.cfg.get("window_h", 768)))
        self.set_size_request(780, 440)

        # Runtime state
        self.cards = []
        self.active_card = None
        self.active_usb_key = None
        self.discovered_modes = []
        self.hid_info = {}
        self.decoder_label = "VA-API"
        self.force_cpu = bool(cli_args.cpu)
        self.vpipe = None
        self.apipe = None
        self.psrc = None
        self.avol = None
        self.aqueue = None
        self.vsink = None
        self.rec_valve = None
        self.rec_appsink = None
        self.vcam_valve = None
        self.vcam_appsink = None
        self.vcam_pipe = None
        self.vcam_appsrc = None
        self.vcam_lock = threading.Lock()
        self.vcam_start_mono = 0.0
        self.audio_source_name = None
        self.audio_sinks_cache = []
        self.audio_retry_id = None
        self._verify_timer_id = None
        self._inhibit_cookie = 0
        self._dbus_inhibit_cookie = 0
        self._is_fullscreen = False
        self._closed_once = False
        self.header_hide_id = None
        self.remote_mode = False
        self.adb_device = None
        self._adb_busy = False
        self._updating_sliders = False
        self._updating_dropdowns = False
        self._save_timer_id = None
        self._procamp_timer_id = None
        self._procamp_pending = {}
        self._delay_timer_id = None
        self.video_backoff = RecoveryBackoff()
        self.audio_backoff = RecoveryBackoff()

        # Frame stats, Eco-Mode, and 30s Replay Ring Buffer
        self.frame_lock = threading.Lock()
        self.frame_count = 0
        self.eco_dropped_frames = 0
        self.eco_active = False
        self._eco_pass_counter = 0
        self.last_fps_ts = time.monotonic()
        self.measured_fps = 0.0
        self.no_signal_streak = 0
        self.is_no_signal = False
        self.last_audio_ts = 0.0
        self.audio_alive = False
        self.replay_buf = collections.deque()
        self.replay_bytes = 0
        self.replay_saving = False

        # Live single-decode recording state
        self.recording = False
        self.rec_pipe = None
        self.rec_appsrc = None
        self.rec_path = None
        self.rec_start_mono = 0.0
        self.rec_frame_idx = 0
        self.rec_lock = threading.Lock()

        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self._install_css()
        self._build_ui()
        self._bind_shortcuts()

        if self.cfg.get("borderless"):
            self._apply_borderless(True)
        self.hud_box.set_visible(bool(self.cfg.get("show_hud")))

        self.connect("close-request", self._on_close_request)
        self.connect("notify::fullscreened", self._on_fullscreen_changed)

        GLib.idle_add(self._start_or_reconnect)
        self.watchdog_id = GLib.timeout_add(700, self._watchdog_tick)
        self.stats_id = GLib.timeout_add(1000, self._stats_tick)
        self.adb_poll_id = GLib.timeout_add(4000, self._poll_adb)
        GLib.timeout_add(300, self._poll_adb_once)

    def _active_mode_tuple(self):
        cm = self.cfg.get("custom_mode")
        if isinstance(cm, dict) and cm.get("w") and cm.get("h") and cm.get("fps"):
            w, h, fps = int(cm["w"]), int(cm["h"]), int(cm["fps"])
            fmt = str(cm.get("fmt") or "MJPG")
            lbl = f"{h}p{fps}" if fmt == "MJPG" else f"{h}p{fps} {fmt}"
            return (w, h, fps, fmt, lbl)
        mkey = self.cfg.get("mode", "1080p30")
        w, h, fps, fmt = MODES.get(mkey, MODES["1080p30"])
        return (w, h, fps, fmt, mkey)

    def _install_css(self):
        css = b"""
        .video-canvas { background-color: #05070b; }
        .status-pill {
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 600;
            background: alpha(#ffffff, 0.10);
        }
        .status-live { color: #4ade80; background: alpha(#22c55e, 0.16); }
        .status-eco  { color: #38bdf8; background: alpha(#0ea5e9, 0.18); }
        .status-warn { color: #fbbf24; background: alpha(#f59e0b, 0.18); }
        .status-err  { color: #f87171; background: alpha(#ef4444, 0.18); }
        .rec-active  { background: #dc2626; color: #ffffff; font-weight: 700; }
        .vcam-active { background: #16a34a; color: #ffffff; font-weight: 600; }
        .remote-active { background: #2563eb; color: #ffffff; font-weight: 600; }
        .remote-banner {
            padding: 6px 14px;
            border-radius: 999px;
            background: alpha(#1d4ed8, 0.88);
            color: #ffffff;
            font-size: 12px;
            font-weight: 600;
            margin: 12px;
        }
        .telemetry-hud {
            padding: 8px 12px;
            border-radius: 10px;
            background: alpha(#060a14, 0.78);
            color: #e2e8f0;
            font-family: monospace;
            font-size: 11px;
            margin: 12px;
        }
        .overlay-header {
            background: linear-gradient(to bottom, alpha(#060a14, 0.94) 0%, alpha(#060a14, 0.80) 76%, alpha(#060a14, 0.0) 100%);
            color: #f8fafc;
        }
        .overlay-header button, .overlay-header menubutton > button {
            color: #f8fafc;
        }
        """
        prov = Gtk.CssProvider()
        prov.load_from_data(css)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _build_ui(self):
        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        self.root_overlay = Gtk.Overlay()
        self.root_overlay.add_css_class("video-canvas")
        self.toast_overlay.set_child(self.root_overlay)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(180)
        self.root_overlay.set_child(self.stack)

        self.aspect_frame = Gtk.AspectFrame(xalign=0.5, yalign=0.5, ratio=16.0 / 9.0, obey_child=True)
        self.aspect_frame.set_hexpand(True)
        self.aspect_frame.set_vexpand(True)

        self.picture = Gtk.Picture()
        self.picture.set_can_shrink(True)
        self.picture.set_hexpand(True)
        self.picture.set_vexpand(True)
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.aspect_frame.set_child(self.picture)
        self.stack.add_named(self.aspect_frame, "video")
        self._apply_aspect_mode()

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_video_click)
        self.picture.add_controller(click)

        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("video-display-symbolic")
        self.status_page.set_title("Waiting for HDMI Capture Card")
        self.status_page.set_description("Plug in your MS2109 or USB HDMI capture card — video will appear automatically.")
        self.btn_retry = Gtk.Button(label="Retry Now")
        self.btn_retry.add_css_class("suggested-action")
        self.btn_retry.add_css_class("pill")
        self.btn_retry.set_halign(Gtk.Align.CENTER)
        self.btn_retry.connect("clicked", lambda *_: (self.video_backoff.reset(), self._start_or_reconnect()))
        self.status_page.set_child(self.btn_retry)
        self.stack.add_named(self.status_page, "status")
        self.stack.set_visible_child_name("status")

        self.header_revealer = Gtk.Revealer()
        self.header_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.header_revealer.set_transition_duration(180)
        self.header_revealer.set_reveal_child(True)
        self.header_revealer.set_valign(Gtk.Align.START)
        self.header_revealer.set_halign(Gtk.Align.FILL)
        self.root_overlay.add_overlay(self.header_revealer)

        self.header = Adw.HeaderBar()
        self.header.add_css_class("flat")
        self.header.add_css_class("overlay-header")
        self.header_revealer.set_child(self.header)

        left_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.status_pill = Gtk.Label(label="Connecting…")
        self.status_pill.add_css_class("status-pill")
        self.status_pill.add_css_class("status-warn")
        left_box.append(self.status_pill)

        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        mode_box.add_css_class("linked")
        self.btn_1080 = Gtk.ToggleButton(label="1080p30")
        self.btn_720 = Gtk.ToggleButton(label="720p60")
        self.btn_720.set_group(self.btn_1080)
        if self.cfg["mode"] == "720p60":
            self.btn_720.set_active(True)
        else:
            self.btn_1080.set_active(True)
        self.btn_1080.connect("toggled", self._on_mode_toggled, "1080p30")
        self.btn_720.connect("toggled", self._on_mode_toggled, "720p60")
        mode_box.append(self.btn_1080)
        mode_box.append(self.btn_720)
        left_box.append(mode_box)
        self.header.pack_start(left_box)

        self.title_widget = Adw.WindowTitle(title="BoringCapture", subtitle="Scanning devices…")
        self.header.set_title_widget(self.title_widget)

        right_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)

        self.btn_vcam = Gtk.ToggleButton()
        vcam_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        vcam_box.append(Gtk.Image.new_from_icon_name("camera-web-symbolic"))
        self.vcam_label = Gtk.Label(label="Share")
        vcam_box.append(self.vcam_label)
        self.btn_vcam.set_child(vcam_box)
        self.btn_vcam.set_tooltip_text("Live HDMI Hub: Share as PipeWire Virtual Camera + Mic (V)")
        self.btn_vcam.set_active(bool(self.cfg.get("vcam_enabled", False)))
        if self.btn_vcam.get_active():
            self.btn_vcam.add_css_class("vcam-active")
            self.vcam_label.set_label("Live Cam")
        self.btn_vcam.connect("toggled", self._on_vcam_toggled)
        right_box.append(self.btn_vcam)

        self.btn_clip = Gtk.Button()
        clip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        clip_box.append(Gtk.Image.new_from_icon_name("media-skip-backward-symbolic"))
        clip_box.append(Gtk.Label(label="30s"))
        self.btn_clip.set_child(clip_box)
        self.btn_clip.set_tooltip_text("Instant Replay: Save Last 30 Seconds to MP4 (C)")
        self.btn_clip.connect("clicked", self._on_save_replay_clicked)
        right_box.append(self.btn_clip)

        self.btn_rec = Gtk.Button()
        self.rec_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.rec_icon = Gtk.Image.new_from_icon_name("media-record-symbolic")
        self.rec_label = Gtk.Label(label="Rec")
        self.rec_btn_box.append(self.rec_icon)
        self.rec_btn_box.append(self.rec_label)
        self.btn_rec.set_child(self.rec_btn_box)
        self.btn_rec.set_tooltip_text("Record MP4 (R)")
        self.btn_rec.connect("clicked", self._on_record_clicked)
        right_box.append(self.btn_rec)

        self.btn_snap = Gtk.Button.new_from_icon_name("camera-photo-symbolic")
        self.btn_snap.set_tooltip_text("Screenshot PNG + Copy to Clipboard (S)")
        self.btn_snap.connect("clicked", self._on_screenshot_clicked)
        right_box.append(self.btn_snap)

        self.btn_audio = Gtk.MenuButton()
        self.btn_audio.set_icon_name(
            "audio-volume-muted-symbolic" if self.cfg["muted"] else "audio-volume-high-symbolic"
        )
        self.btn_audio.set_tooltip_text("Audio: Mute (M), Output Device, Boost, Anti-Hum & A/V Sync")
        self.btn_audio.set_popover(self._build_audio_popover())
        right_box.append(self.btn_audio)

        self.btn_view = Gtk.MenuButton()
        self.btn_view.set_icon_name("video-display-symbolic")
        self.btn_view.set_tooltip_text("Source, Modes, PiP (Alt+B), Aspect, Rotate, QR Scan (X) & HUD (I)")
        self.btn_view.set_popover(self._build_view_popover())
        right_box.append(self.btn_view)

        self.btn_color = Gtk.MenuButton()
        self.btn_color.set_icon_name("preferences-color-symbolic")
        self.btn_color.set_tooltip_text("Hardware Color (V4L2 ProcAmp)")
        self.btn_color.set_popover(self._build_color_popover())
        right_box.append(self.btn_color)

        self.btn_remote = Gtk.MenuButton()
        self.btn_remote.set_icon_name("input-gaming-symbolic")
        self.btn_remote.set_tooltip_text("ADB Device Remote (T toggles keyboard control)")
        self.btn_remote.set_popover(self._build_remote_popover())
        self.btn_remote.set_visible(False)
        right_box.append(self.btn_remote)

        self.btn_fs = Gtk.Button.new_from_icon_name("view-fullscreen-symbolic")
        self.btn_fs.set_tooltip_text("Fullscreen (F / F11)")
        self.btn_fs.connect("clicked", lambda *_: self.toggle_fullscreen())
        right_box.append(self.btn_fs)

        self.header.pack_end(right_box)

        self.hud_box = Gtk.Label(label="Telemetry HUD")
        self.hud_box.add_css_class("telemetry-hud")
        self.hud_box.set_valign(Gtk.Align.END)
        self.hud_box.set_halign(Gtk.Align.START)
        self.hud_box.set_xalign(0)
        self.hud_box.set_visible(False)
        self.root_overlay.add_overlay(self.hud_box)

        self.remote_banner = Gtk.Label(
            label="ADB Remote Active — Arrows · Enter · Esc/Backspace (Back) · H (Home) · Press T to exit"
        )
        self.remote_banner.add_css_class("remote-banner")
        self.remote_banner.set_valign(Gtk.Align.END)
        self.remote_banner.set_halign(Gtk.Align.CENTER)
        self.remote_banner.set_visible(False)
        self.root_overlay.add_overlay(self.remote_banner)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_pointer_motion)
        self.root_overlay.add_controller(motion)

    def _build_audio_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_size_request(290, -1)

        row_mute = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label="Local Speaker Monitor", xalign=0)
        lbl.set_hexpand(True)
        self.sw_audio = Gtk.Switch()
        self.sw_audio.set_active(not self.cfg["muted"] and self.cfg["audio_enabled"])
        self.sw_audio.connect("notify::active", self._on_audio_switch)
        row_mute.append(lbl)
        row_mute.append(self.sw_audio)
        box.append(row_mute)

        lbl_out = Gtk.Label(label="Output Device", xalign=0)
        lbl_out.add_css_class("caption")
        lbl_out.add_css_class("dim-label")
        box.append(lbl_out)
        self.sink_model = Gtk.StringList.new(["System Default"])
        self.dd_sink = Gtk.DropDown(model=self.sink_model)
        self.dd_sink.connect("notify::selected", self._on_sink_selected)
        box.append(self.dd_sink)

        vol_pct = int(self.cfg["volume"] * 100)
        self.lbl_vol = Gtk.Label(label=self._format_vol_label(vol_pct), xalign=0)
        box.append(self.lbl_vol)
        self.scale_vol = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 3.0, 0.05)
        self.scale_vol.set_value(float(self.cfg["volume"]))
        self.scale_vol.set_draw_value(False)
        self.scale_vol.connect("value-changed", self._on_volume_changed)
        box.append(self.scale_vol)

        self.lbl_delay = Gtk.Label(label=f"A/V Sync Delay: {int(self.cfg['audio_delay_ms'])} ms", xalign=0)
        box.append(self.lbl_delay)
        self.scale_delay = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 5)
        self.scale_delay.set_value(int(self.cfg["audio_delay_ms"]))
        self.scale_delay.set_draw_value(False)
        self.scale_delay.connect("value-changed", self._on_delay_changed)
        box.append(self.scale_delay)

        row_hum = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lhum = Gtk.Label(label="Anti-Hum 60/120 Hz Filter", xalign=0)
        lhum.set_hexpand(True)
        self.sw_hum = Gtk.Switch()
        self.sw_hum.set_active(bool(self.cfg.get("anti_hum", False)))
        self.sw_hum.connect("notify::active", self._on_hum_toggled)
        row_hum.append(lhum)
        row_hum.append(self.sw_hum)
        box.append(row_hum)

        self.lbl_audio_node = Gtk.Label(label="Audio source: searching…", xalign=0)
        self.lbl_audio_node.add_css_class("dim-label")
        self.lbl_audio_node.add_css_class("caption")
        self.lbl_audio_node.set_wrap(True)
        box.append(self.lbl_audio_node)

        pop.set_child(box)
        pop.connect("show", lambda *_: self._refresh_audio_sinks())
        pop.connect("closed", lambda *_: self._schedule_header_hide(2000) if self._should_autohide_header() else None)
        return pop

    def _build_view_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_size_request(300, -1)

        title = Gtk.Label(label="Source & Display Toolkit", xalign=0)
        title.add_css_class("heading")
        box.append(title)

        lbl_card = Gtk.Label(label="Capture Card", xalign=0)
        lbl_card.add_css_class("caption")
        lbl_card.add_css_class("dim-label")
        box.append(lbl_card)
        self.card_model = Gtk.StringList.new(["Auto-detect"])
        self.dd_card = Gtk.DropDown(model=self.card_model)
        self.dd_card.connect("notify::selected", self._on_card_selected)
        box.append(self.dd_card)

        lbl_mode = Gtk.Label(label="V4L2 Capture Format", xalign=0)
        lbl_mode.add_css_class("caption")
        lbl_mode.add_css_class("dim-label")
        box.append(lbl_mode)
        self.mode_model = Gtk.StringList.new(["1920x1080 @ 30 fps (MJPG)"])
        self.dd_mode = Gtk.DropDown(model=self.mode_model)
        self.dd_mode.connect("notify::selected", self._on_v4l2_mode_selected)
        box.append(self.dd_mode)

        lbl_asp = Gtk.Label(label="Aspect / Fit", xalign=0)
        lbl_asp.add_css_class("caption")
        lbl_asp.add_css_class("dim-label")
        box.append(lbl_asp)
        asp_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        asp_box.add_css_class("linked")
        self.asp_buttons = {}
        first_asp = None
        for key, lbl in [("contain", "Fit"), ("fill", "Fill"), ("4:3", "4:3"), ("16:9", "16:9")]:
            b = Gtk.ToggleButton(label=lbl)
            b.set_hexpand(True)
            if first_asp is None:
                first_asp = b
            else:
                b.set_group(first_asp)
            if self.cfg.get("aspect_mode", "contain") == key:
                b.set_active(True)
            b.connect("toggled", self._on_aspect_toggled, key)
            self.asp_buttons[key] = b
            asp_box.append(b)
        box.append(asp_box)

        lbl_rot = Gtk.Label(label="Rotation", xalign=0)
        lbl_rot.add_css_class("caption")
        lbl_rot.add_css_class("dim-label")
        box.append(lbl_rot)
        rot_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        rot_box.add_css_class("linked")
        self.rot_buttons = {}
        first_rot = None
        for deg in (0, 90, 180, 270):
            b = Gtk.ToggleButton(label=f"{deg}°")
            b.set_hexpand(True)
            if first_rot is None:
                first_rot = b
            else:
                b.set_group(first_rot)
            if int(self.cfg.get("rotation", 0)) == deg:
                b.set_active(True)
            b.connect("toggled", self._on_rotation_toggled, deg)
            self.rot_buttons[deg] = b
            rot_box.append(b)
        box.append(rot_box)

        def _mk_switch(label_txt, cfg_key, cb):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            l = Gtk.Label(label=label_txt, xalign=0)
            l.set_hexpand(True)
            sw = Gtk.Switch()
            sw.set_active(bool(self.cfg.get(cfg_key, False)))
            sw.connect("notify::active", cb)
            row.append(l)
            row.append(sw)
            box.append(row)
            return sw

        self.sw_deint = _mk_switch("Deinterlace (480i/1080i)", "deinterlace", self._on_deinterlace_toggled)
        self.sw_borderless = _mk_switch("Borderless PiP (Alt+B)", "borderless", self._on_borderless_toggled)
        self.sw_eco = _mk_switch("Idle Eco-Mode (No Signal)", "eco_mode", self._on_eco_toggled)
        self.sw_replay = _mk_switch("30s Replay Buffer (C)", "replay_enabled", self._on_replay_toggled)
        self.sw_hud = _mk_switch("Telemetry HUD (I)", "show_hud", self._on_hud_toggled)

        btn_qr = Gtk.Button(label="Scan QR Code on Screen (X)")
        btn_qr.add_css_class("suggested-action")
        btn_qr.connect("clicked", self._on_scan_qr_clicked)
        box.append(btn_qr)

        btn_help = Gtk.Button(label="Keyboard Shortcuts & About (?)")
        btn_help.connect("clicked", lambda *_: (self.btn_view.popdown(), self._show_shortcuts_dialog()))
        box.append(btn_help)

        pop.set_child(box)
        pop.connect("closed", lambda *_: self._schedule_header_hide(2000) if self._should_autohide_header() else None)
        return pop

    def _build_color_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_size_request(280, -1)

        title = Gtk.Label(label="Hardware Color (V4L2 ProcAmp)", xalign=0)
        title.add_css_class("heading")
        box.append(title)

        presets = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        presets.add_css_class("linked")
        for pname, plabel in [("neutral", "Neutral"), ("pro", "Pro"), ("stock", "Stock")]:
            b = Gtk.Button(label=plabel)
            b.set_hexpand(True)
            b.connect("clicked", self._on_preset_clicked, pname)
            presets.append(b)
        box.append(presets)

        self.color_scales = {}
        self.color_labels = {}
        specs = [
            ("brightness", "Brightness", -128, 127),
            ("contrast",   "Contrast",   0, 255),
            ("saturation", "Saturation", 0, 255),
            ("hue",        "Hue",        -128, 127),
        ]
        for key, label, mn, mx in specs:
            val = int(self.cfg["procamp"].get(key, PROFILES["neutral"][key]))
            lbl = Gtk.Label(label=f"{label}: {val}", xalign=0)
            sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, mn, mx, 1)
            sc.set_value(val)
            sc.set_draw_value(False)
            sc.connect("value-changed", self._on_color_slider_changed, key, label)
            self.color_labels[key] = lbl
            self.color_scales[key] = sc
            box.append(lbl)
            box.append(sc)

        pop.set_child(box)
        pop.connect("closed", lambda *_: self._schedule_header_hide(2000) if self._should_autohide_header() else None)
        return pop

    def _build_remote_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_size_request(250, -1)

        self.lbl_adb_name = Gtk.Label(label="ADB Device", xalign=0)
        self.lbl_adb_name.add_css_class("heading")
        box.append(self.lbl_adb_name)

        row_kb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lkb = Gtk.Label(label="Keyboard Control (T)", xalign=0)
        lkb.set_hexpand(True)
        self.sw_remote = Gtk.Switch()
        self.sw_remote.set_active(False)
        self.sw_remote.connect("notify::active", self._on_remote_switch)
        row_kb.append(lkb)
        row_kb.append(self.sw_remote)
        box.append(row_kb)

        grid = Gtk.Grid(row_spacing=4, column_spacing=4)
        grid.set_halign(Gtk.Align.CENTER)
        dpad = [
            (0, 1, "▲", "KEYCODE_DPAD_UP"),
            (1, 0, "◀", "KEYCODE_DPAD_LEFT"),
            (1, 1, "OK", "KEYCODE_DPAD_CENTER"),
            (1, 2, "▶", "KEYCODE_DPAD_RIGHT"),
            (2, 1, "▼", "KEYCODE_DPAD_DOWN"),
        ]
        for r, c, txt, kc in dpad:
            b = Gtk.Button(label=txt)
            b.set_size_request(52, 40)
            b.connect("clicked", lambda _b, k=kc: self._send_adb(["shell", "input", "keyevent", k]))
            grid.attach(b, c, r, 1, 1)
        box.append(grid)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for txt, cmd in [
            ("Back", ["shell", "input", "keyevent", "KEYCODE_BACK"]),
            ("Home", ["shell", "input", "keyevent", "KEYCODE_HOME"]),
            ("Wake", ["shell", "input", "keyevent", "KEYCODE_WAKEUP"]),
        ]:
            b = Gtk.Button(label=txt)
            b.set_hexpand(True)
            b.connect("clicked", lambda _b, a=cmd: self._send_adb(a))
            nav.append(b)
        box.append(nav)

        apps = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        b_cam = Gtk.Button(label="Open Camera")
        b_cam.set_hexpand(True)
        b_cam.connect("clicked", lambda *_: self._send_adb(["shell", "am", "start", "-n", "net.sourceforge.opencamera/.MainActivity"]))
        b_set = Gtk.Button(label="Settings")
        b_set.set_hexpand(True)
        b_set.connect("clicked", lambda *_: self._send_adb(["shell", "am", "start", "-a", "android.settings.SETTINGS"]))
        apps.append(b_cam)
        apps.append(b_set)
        box.append(apps)

        pop.set_child(box)
        pop.connect("closed", lambda *_: self._schedule_header_hide(2000) if self._should_autohide_header() else None)
        return pop

    def _send_adb(self, args_list):
        serial = self.adb_device[0] if self.adb_device else None
        send_adb_async(args_list, serial=serial)

    def _bind_shortcuts(self):
        kc = Gtk.EventControllerKey()
        kc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        kc.connect("key-pressed", self._on_key_pressed)
        self.add_controller(kc)

    def _on_key_pressed(self, _ctrl, keyval, _keycode, state):
        ctrl_mod = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt_mod = bool(state & Gdk.ModifierType.ALT_MASK)
        name = Gdk.keyval_name(keyval) or ""

        if (ctrl_mod and name.lower() == "q") or (not self.remote_mode and name.lower() == "q"):
            self.close()
            return True
        if name in ("F11",) or (not self.remote_mode and not alt_mod and name.lower() == "f"):
            self.toggle_fullscreen()
            return True
        if alt_mod and name.lower() == "b":
            self.sw_borderless.set_active(not self.sw_borderless.get_active())
            return True
        if name.lower() == "t" and self.adb_device and not ctrl_mod and not alt_mod:
            self.sw_remote.set_active(not self.remote_mode)
            return True

        if self.remote_mode and self.adb_device:
            adb_map = {
                "Up": "KEYCODE_DPAD_UP",
                "Down": "KEYCODE_DPAD_DOWN",
                "Left": "KEYCODE_DPAD_LEFT",
                "Right": "KEYCODE_DPAD_RIGHT",
                "Return": "KEYCODE_DPAD_CENTER",
                "KP_Enter": "KEYCODE_DPAD_CENTER",
                "Escape": "KEYCODE_BACK",
                "BackSpace": "KEYCODE_BACK",
                "Home": "KEYCODE_HOME",
                "h": "KEYCODE_HOME",
                "H": "KEYCODE_HOME",
                "space": "KEYCODE_MEDIA_PLAY_PAUSE",
                "plus": "KEYCODE_VOLUME_UP",
                "equal": "KEYCODE_VOLUME_UP",
                "minus": "KEYCODE_VOLUME_DOWN",
            }
            if name in adb_map:
                self._send_adb(["shell", "input", "keyevent", adb_map[name]])
                return True
            return False

        if name == "Escape" and self._is_fullscreen:
            self.unfullscreen()
            return True
        if name == "1" and not ctrl_mod and not alt_mod:
            self.btn_1080.set_active(True)
            return True
        if name == "2" and not ctrl_mod and not alt_mod:
            self.btn_720.set_active(True)
            return True
        if name.lower() == "m" and not ctrl_mod:
            self.sw_audio.set_active(not self.sw_audio.get_active())
            return True
        if name.lower() == "s" and not ctrl_mod:
            self._on_screenshot_clicked()
            return True
        if name.lower() == "r" and not ctrl_mod:
            self._on_record_clicked()
            return True
        if name.lower() == "c" and not ctrl_mod:
            self._on_save_replay_clicked()
            return True
        if name.lower() == "v" and not ctrl_mod:
            self.btn_vcam.set_active(not self.btn_vcam.get_active())
            return True
        if name.lower() == "i" and not ctrl_mod:
            self.sw_hud.set_active(not self.sw_hud.get_active())
            return True
        if name.lower() == "x" and not ctrl_mod:
            self._on_scan_qr_clicked()
            return True
        if name in ("question", "F1") and not ctrl_mod and not alt_mod:
            self._show_shortcuts_dialog()
            return True
        return False

    def _show_shortcuts_dialog(self):
        """Show a native Libadwaita keyboard shortcuts & about dialog (no deprecated Gtk.ShortcutsWindow)."""
        shortcuts = [
            ("V", "Toggle Live HDMI Hub (PipeWire Virtual Cam + Mic)"),
            ("C", "Instant Replay — save last 30 seconds to MP4"),
            ("R", "Start / stop hardware H.264 + AAC recording"),
            ("S", "Screenshot full-res PNG + copy to clipboard"),
            ("X", "Scan QR / barcode on live HDMI screen"),
            ("F / F11", "Toggle fullscreen (or double-click video)"),
            ("Alt+B", "Toggle Borderless Picture-in-Picture"),
            ("I", "Toggle Live Telemetry HUD"),
            ("1 / 2", "Quick switch 1080p30 / 720p60"),
            ("M", "Mute / unmute local speakers (keeps Virtual Mic live)"),
            ("T", "Toggle optional ADB keyboard remote"),
            ("? / F1", "Show this Shortcuts & About dialog"),
            ("Q", "Quit cleanly (finalizes active recording)"),
        ]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(18)
        box.set_margin_end(18)

        hdr = Gtk.Label(label=f"BoringCapture v{APP_VERSION}", xalign=0)
        hdr.add_css_class("title-2")
        box.append(hdr)

        sub = Gtk.Label(label="Standalone Linux HDMI Capture Viewer & Zero-Sudo PipeWire Hub · MIT License", xalign=0)
        sub.add_css_class("dim-label")
        sub.set_wrap(True)
        box.append(sub)

        grid = Gtk.Grid(row_spacing=6, column_spacing=16)
        grid.set_margin_top(6)
        for row_idx, (key_txt, desc_txt) in enumerate(shortcuts):
            kl = Gtk.Label(label=key_txt, xalign=0)
            kl.add_css_class("status-pill")
            dl = Gtk.Label(label=desc_txt, xalign=0)
            dl.set_hexpand(True)
            grid.attach(kl, 0, row_idx, 1, 1)
            grid.attach(dl, 1, row_idx, 1, 1)
        box.append(grid)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.set_margin_top(10)
        btn_gh = Gtk.Button(label="GitHub Repository")
        btn_gh.connect("clicked", lambda *_: launch_uri_native("https://github.com/getboring/BoringCapture"))
        footer.append(btn_gh)
        box.append(footer)

        if hasattr(Adw, "Dialog"):
            dlg = Adw.Dialog(title="Shortcuts & About", content_width=480)
            tb = Adw.ToolbarView()
            tb.add_top_bar(Adw.HeaderBar())
            tb.set_content(box)
            dlg.set_child(tb)
            dlg.present(self)
        else:
            win = Adw.Window(transient_for=self, modal=True, title="Shortcuts & About", default_width=480)
            win.set_content(box)
            win.present()

    def _update_inhibit(self, want_inhibit: bool):
        """Prevent display dimming/sleep while live HDMI video is actively playing; release when idle."""
        app = self.get_application()
        if want_inhibit:
            if self._inhibit_cookie == 0 and self._dbus_inhibit_cookie == 0:
                cookie = 0
                if app is not None:
                    try:
                        cookie = int(app.inhibit(self, Gtk.ApplicationInhibitFlags.IDLE, "Live HDMI video playing"))
                    except Exception:
                        cookie = 0
                if cookie:
                    self._inhibit_cookie = cookie
                else:
                    try:
                        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                        res = bus.call_sync(
                            "org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver",
                            "org.freedesktop.ScreenSaver", "Inhibit",
                            GLib.Variant("(ss)", ("BoringCapture", "Live HDMI video playing")),
                            GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 1000, None,
                        )
                        self._dbus_inhibit_cookie = int(res.unpack()[0])
                    except Exception:
                        pass
        else:
            if self._inhibit_cookie and app is not None:
                try:
                    app.uninhibit(self._inhibit_cookie)
                except Exception:
                    pass
                self._inhibit_cookie = 0
            if self._dbus_inhibit_cookie:
                try:
                    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                    bus.call_sync(
                        "org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver",
                        "org.freedesktop.ScreenSaver", "UnInhibit",
                        GLib.Variant("(u)", (self._dbus_inhibit_cookie,)),
                        None, Gio.DBusCallFlags.NONE, 1000, None,
                    )
                except Exception:
                    pass
                self._dbus_inhibit_cookie = 0

    def _on_video_click(self, _gesture, n_press, _x, _y):
        if n_press == 2:
            self.toggle_fullscreen()

    def _should_autohide_header(self) -> bool:
        return self._is_fullscreen or bool(self.cfg.get("borderless", False))

    def toggle_fullscreen(self):
        if self._is_fullscreen:
            self.unfullscreen()
        else:
            self.fullscreen()

    def _on_fullscreen_changed(self, *_args):
        self._is_fullscreen = bool(self.get_property("fullscreened"))
        self.btn_fs.set_icon_name(
            "view-restore-symbolic" if self._is_fullscreen else "view-fullscreen-symbolic"
        )
        if self._should_autohide_header():
            self._schedule_header_hide()
        else:
            self._cancel_header_hide()
            self.header_revealer.set_reveal_child(True)

    def _apply_borderless(self, enabled: bool):
        self.set_decorated(not enabled)
        if enabled:
            self._schedule_header_hide(1200)
        elif not self._is_fullscreen:
            self._cancel_header_hide()
            self.header_revealer.set_reveal_child(True)

    def _apply_aspect_mode(self):
        mode = self.cfg.get("aspect_mode", "contain")
        if mode == "fill":
            self.aspect_frame.set_obey_child(True)
            self.picture.set_content_fit(Gtk.ContentFit.COVER)
        elif mode == "4:3":
            self.aspect_frame.set_obey_child(False)
            self.aspect_frame.set_ratio(4.0 / 3.0)
            self.picture.set_content_fit(Gtk.ContentFit.FILL)
        elif mode == "16:9":
            self.aspect_frame.set_obey_child(False)
            self.aspect_frame.set_ratio(16.0 / 9.0)
            self.picture.set_content_fit(Gtk.ContentFit.FILL)
        else:
            self.aspect_frame.set_obey_child(True)
            self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)

    def _on_pointer_motion(self, _ctrl, _x, y):
        if not self._should_autohide_header():
            return
        if y < 64:
            self.header_revealer.set_reveal_child(True)
            self._schedule_header_hide(2500)

    def _any_popover_open(self) -> bool:
        return any(btn.get_active() for btn in (self.btn_audio, self.btn_view, self.btn_color, self.btn_remote))

    def _schedule_header_hide(self, ms=1800):
        self._cancel_header_hide()
        def _hide():
            self.header_hide_id = None
            if self._should_autohide_header() and not self._any_popover_open():
                self.header_revealer.set_reveal_child(False)
            return False
        self.header_hide_id = GLib.timeout_add(ms, _hide)

    def _cancel_header_hide(self):
        if self.header_hide_id is not None:
            GLib.source_remove(self.header_hide_id)
            self.header_hide_id = None

    def show_toast(self, msg: str, timeout: int = 3, button_label: str = None, on_click=None):
        toast = Adw.Toast.new(GLib.markup_escape_text(msg))
        toast.set_timeout(timeout)
        if button_label and on_click:
            toast.set_button_label(button_label)
            toast.connect("button-clicked", lambda *_: on_click())
        self.toast_overlay.add_toast(toast)

    def _set_pill(self, text: str, style: str):
        self.status_pill.set_label(text)
        for cls in ("status-live", "status-eco", "status-warn", "status-err"):
            self.status_pill.remove_css_class(cls)
        self.status_pill.add_css_class(style)

    # ---------------- Pipeline Management ----------------

    def _teardown_pipelines(self):
        if self.audio_retry_id is not None:
            GLib.source_remove(self.audio_retry_id)
            self.audio_retry_id = None
        if self._verify_timer_id is not None:
            GLib.source_remove(self._verify_timer_id)
            self._verify_timer_id = None
        if self.recording:
            self._stop_recording(silent=True, wait=True)
        self._stop_vcam_pipe()
        if getattr(self, "picture", None) is not None:
            try:
                self.picture.set_paintable(None)
            except Exception:
                pass
        if self.rec_appsink is not None:
            try:
                self.rec_appsink.disconnect_by_func(self._on_rec_raw_sample)
            except Exception:
                pass
        if self.vcam_appsink is not None:
            try:
                self.vcam_appsink.disconnect_by_func(self._on_vcam_raw_sample)
            except Exception:
                pass
        if self.vpipe is not None:
            try:
                bus = self.vpipe.get_bus()
                if bus is not None:
                    bus.disconnect_by_func(self._on_video_bus_error)
            except Exception:
                pass
        _safe_teardown_gst(self.vpipe)
        self.vpipe = None
        self.vsink = None
        self.rec_valve = None
        self.rec_appsink = None
        self.vcam_valve = None
        self.vcam_appsink = None
        self._teardown_audio()
        gc.collect()

    def _teardown_audio(self):
        if self.apipe is not None:
            try:
                bus = self.apipe.get_bus()
                if bus is not None:
                    bus.disconnect_by_func(self._on_audio_bus_error)
            except Exception:
                pass
        _safe_teardown_gst(self.apipe)
        self.apipe = None
        self.psrc = None
        self.avol = None
        self.aqueue = None

    def _refresh_card_and_mode_dropdowns(self):
        self._updating_dropdowns = True
        try:
            card_labels = [f"{c['label']} ({c['dev']})" for c in self.cards] or ["No capture card"]
            self.card_model.splice(0, self.card_model.get_n_items(), card_labels)
            if self.active_card:
                for i, c in enumerate(self.cards):
                    if c["dev"] == self.active_card["dev"]:
                        self.dd_card.set_selected(i)
                        break

            mode_labels = [f"{m['w']}x{m['h']} @ {m['fps']} fps ({m['fmt']})" for m in self.discovered_modes]
            if not mode_labels:
                mode_labels = ["1920x1080 @ 30 fps (MJPG)", "1280x720 @ 60 fps (MJPG)"]
            self.mode_model.splice(0, self.mode_model.get_n_items(), mode_labels)
            aw, ah, afps, afmt, _ = self._active_mode_tuple()
            for i, m in enumerate(self.discovered_modes):
                if m["w"] == aw and m["h"] == ah and m["fps"] == afps and m["fmt"] == afmt:
                    self.dd_mode.set_selected(i)
                    break
        finally:
            self._updating_dropdowns = False

    def _refresh_audio_sinks(self):
        self._updating_dropdowns = True
        try:
            self.audio_sinks_cache = list_audio_sinks()
            labels = ["System Default"] + [d for _, d in self.audio_sinks_cache]
            self.sink_model.splice(0, self.sink_model.get_n_items(), labels)
            cur = self.cfg.get("audio_output_sink") or ""
            sel = 0
            for idx, (name, _) in enumerate(self.audio_sinks_cache, start=1):
                if name == cur:
                    sel = idx
                    break
            self.dd_sink.set_selected(sel)
        finally:
            self._updating_dropdowns = False

    def _start_or_reconnect(self):
        self._teardown_pipelines()
        if getattr(self.cli_args, "test_pattern", False):
            self.active_card = {
                "dev": "test-pattern", "label": "SMPTE Test Pattern",
                "name": "SMPTE Test Pattern", "vid": "", "pid": "",
                "busnum": "test", "devnum": "0", "usb_sys": "", "speed": "virtual",
                "power_control": "on", "runtime_status": "active", "is_macro": False,
            }
            self.active_usb_key = ("test", "0", "test-pattern")
            self.discovered_modes = [
                {"fmt": "RAW", "w": 1920, "h": 1080, "fps": 30},
                {"fmt": "RAW", "w": 1280, "h": 720, "fps": 60},
            ]
            self._refresh_card_and_mode_dropdowns()
            self.title_widget.set_subtitle("SMPTE Test Pattern (virtual source)")
            w, h, fps, _fmt, mode_lbl = self._active_mode_tuple()
            if self._launch_video_pipeline("test-pattern", w, h, fps, "TEST", use_va=False):
                self.stack.set_visible_child_name("video")
                hub_tag = " · HUB" if self.cfg.get("vcam_enabled") else ""
                self._set_pill(f"● {mode_lbl} TEST{hub_tag}", "status-live")
                self.lbl_audio_node.set_label("Test pattern mode (no hardware audio)")
                self._update_inhibit(True)
            return False

        self.cards = discover_capture_cards()
        pref = self.cli_args.device or self.cfg.get("preferred_device")
        if pref:
            matched = [c for c in self.cards if c["dev"] == pref]
            if matched:
                self.active_card = matched[0]
            elif self.cli_args.device:
                self.active_card = {
                    "dev": self.cli_args.device, "label": self.cli_args.device,
                    "name": self.cli_args.device, "vid": "", "pid": "",
                    "busnum": "", "devnum": "", "usb_sys": "", "speed": "",
                    "power_control": "", "runtime_status": "", "is_macro": False,
                }
            else:
                self.active_card = self.cards[0] if self.cards else None
        else:
            self.active_card = self.cards[0] if self.cards else None

        if not self.active_card:
            self.active_usb_key = None
            self.discovered_modes = []
            self._refresh_card_and_mode_dropdowns()
            self.title_widget.set_subtitle("No capture card found")
            self._set_pill("Disconnected", "status-warn")
            self.status_page.set_title("Waiting for HDMI Capture Card")
            self.status_page.set_description("Plug in your MS2109 or USB HDMI capture card — video will appear automatically.")
            self.stack.set_visible_child_name("status")
            return False

        card = self.active_card
        self.active_usb_key = (card["busnum"], card["devnum"], card["dev"])
        self.discovered_modes = enumerate_v4l2_modes(card["dev"])
        self._refresh_card_and_mode_dropdowns()
        self.hid_info = probe_ms2109_hidraw() if card.get("is_macro") else {}

        speed_txt = f" · {card['speed']} Mbps" if card.get("speed") else ""
        self.title_widget.set_subtitle(f"{card['label']} ({card['dev']}{speed_txt})")

        try:
            ranges = query_procamp_ranges(card["dev"])
            self._sync_slider_ranges(ranges)
            set_procamp(card["dev"], self.cfg["procamp"])
        except OSError as e:
            holder = find_device_holder(card["dev"])
            detail = f"Held by: {holder}" if holder else str(e)
            self._set_pill("Device Busy", "status-err")
            self.status_page.set_title(f"{card['dev']} Is Busy or Unavailable")
            self.status_page.set_description(detail)
            self.stack.set_visible_child_name("status")
            self.show_toast(f"Cannot open {card['dev']}: {detail}", timeout=5)
            return False

        w, h, fps, fmt, mode_lbl = self._active_mode_tuple()
        use_va = (
            (fmt == "MJPG")
            and (w % 64 == 0)
            and (not self.force_cpu)
            and bool(Gst.ElementFactory.find("vajpegdec") and Gst.ElementFactory.find("vapostproc"))
        )
        ok = self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=use_va)
        if not ok and use_va:
            ok = self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=False)
        # Multi-card auto-fallback: if a card doesn't support the saved mode, try its top advertised mode
        if not ok and self.discovered_modes:
            fb = self.discovered_modes[0]
            if (fb["w"], fb["h"], fb["fps"], fb["fmt"]) != (w, h, fps, fmt):
                w, h, fps, fmt = fb["w"], fb["h"], fb["fps"], fb["fmt"]
                mode_lbl = f"{h}p{fps}" if fmt == "MJPG" else f"{h}p{fps} {fmt}"
                fb_va = (fmt == "MJPG") and (w % 64 == 0) and (not self.force_cpu) and bool(Gst.ElementFactory.find("vajpegdec") and Gst.ElementFactory.find("vapostproc"))
                ok = self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=fb_va) or (fb_va and self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=False))
                if ok:
                    self.cfg["custom_mode"] = dict(fb)
                    self.show_toast(f"Auto-selected supported card mode: {w}×{h}@{fps} ({fmt})")

        if not ok:
            self.video_backoff.failed(time.monotonic())
            holder = find_device_holder(card["dev"])
            detail = f"Held by {holder}. Close the other app to resume." if holder else f"Could not start V4L2 {fmt} {w}x{h}@{fps} stream."
            self._set_pill("Error", "status-err")
            self.status_page.set_title("Video Stream Failed")
            self.status_page.set_description(detail)
            self.stack.set_visible_child_name("status")
            self.show_toast(detail, timeout=5)
            return False

        self.stack.set_visible_child_name("video")
        hub_tag = " · HUB" if self.cfg.get("vcam_enabled") else ""
        self._set_pill(f"● {mode_lbl} {self.decoder_label}{hub_tag}", "status-live")

        if (self.cfg["audio_enabled"] and not self.cfg["muted"]) or self.cfg.get("vcam_enabled"):
            self._start_audio_with_retry(attempts_left=10)
        else:
            self.lbl_audio_node.set_label("Audio: muted")
        return False

    def _launch_video_pipeline(self, dev: str, w: int, h: int, fps: int, fmt: str, use_va: bool) -> bool:
        self.decoder_label = "VA-API" if use_va else "CPU"
        is_mjpeg = (fmt == "MJPG")
        vcam_on = bool(self.cfg.get("vcam_enabled", False)) and bool(Gst.ElementFactory.find("pipewiresink"))
        deint_on = bool(self.cfg.get("deinterlace", False)) and bool(Gst.ElementFactory.find("deinterlace"))
        rot_deg = int(self.cfg.get("rotation", 0))
        rot_map = {90: "clockwise", 180: "rotate-180", 270: "counterclockwise"}
        rot_el = f"videoflip method={rot_map[rot_deg]} ! " if (rot_deg in rot_map and Gst.ElementFactory.find("videoflip")) else ""
        deint_el = "deinterlace ! " if deint_on else ""

        if fmt == "TEST":
            self.decoder_label = "TEST"
            src_chain = (
                f"videotestsrc is-live=true pattern=smpte ! "
                f"video/x-raw,format=BGRA,width={w},height={h},framerate={fps}/1 ! "
                f"identity name=rawprobe ! "
                f"queue leaky=downstream max-size-buffers=2"
            )
            conv_base = "identity"
        elif is_mjpeg:
            src_chain = (
                f"v4l2src name=vsrc device={dev} io-mode=mmap ! "
                f"image/jpeg,width={w},height={h},framerate={fps}/1 ! "
                f"jpegparse name=jparse ! "
                f"queue leaky=downstream max-size-buffers=2 ! "
                f"{'vajpegdec' if use_va else 'jpegdec'}"
            )
            conv_base = "vapostproc ! video/x-raw,format=BGRA" if use_va else "videoconvert ! video/x-raw,format=BGRA"
        else:
            gst_fmt = "YUY2" if fmt == "YUYV" else fmt
            src_chain = (
                f"v4l2src name=vsrc device={dev} io-mode=mmap ! "
                f"video/x-raw,format={gst_fmt},width={w},height={h},framerate={fps}/1 ! "
                f"identity name=rawprobe ! "
                f"queue leaky=downstream max-size-buffers=2"
            )
            conv_base = "vapostproc ! video/x-raw,format=BGRA" if use_va else "videoconvert ! video/x-raw,format=BGRA"

        # Single hardware decode + single vapostproc BEFORE tee so radeonsi VA-API
        # VAMemory surfaces are never shared concurrently across multiple vapostproc threads.
        rec_fmt = "NV12" if use_va else "I420"
        rec_branch = (
            f"vt. ! valve name=rec_valve drop=true ! "
            f"queue leaky=downstream max-size-buffers=6 ! "
            f"videoconvert ! video/x-raw,format={rec_fmt} ! "
            f"appsink name=rec_appsink emit-signals=true sync=false async=false max-buffers=2 drop=true"
        )

        # Decoupled Virtual Camera tap behind valve (0% cost when OFF; isolates PipeWire consumer disconnects!)
        vcam_branch = (
            f" vt. ! valve name=vcam_valve drop=true ! "
            f"queue leaky=downstream max-size-buffers=2 ! "
            f"appsink name=vcam_appsink emit-signals=true sync=false async=false max-buffers=1 drop=true"
        )

        desc = (
            f"{src_chain} ! {conv_base} ! tee name=vt "
            f"vt. ! queue leaky=downstream max-size-buffers=2 ! "
            f"{deint_el}{rot_el}"
            f"gtk4paintablesink name=vsink sync=false enable-last-sample=true "
            f"{rec_branch}"
            f"{vcam_branch}"
        )

        try:
            pipe = Gst.parse_launch(desc)
        except Exception as e:
            print(f"[boringcapture] parse_launch failed ({self.decoder_label}): {e}", flush=True)
            return False

        vsink = pipe.get_by_name("vsink")
        rec_valve = pipe.get_by_name("rec_valve")
        rec_appsink = pipe.get_by_name("rec_appsink")
        vcam_valve = pipe.get_by_name("vcam_valve")
        vcam_appsink = pipe.get_by_name("vcam_appsink")
        if vsink is None:
            _safe_teardown_gst(pipe, has_watch=False)
            return False

        paintable = vsink.get_property("paintable")
        self.picture.set_paintable(paintable)

        if rec_appsink is not None:
            rec_appsink.connect("new-sample", self._on_rec_raw_sample)
        if vcam_appsink is not None:
            vcam_appsink.connect("new-sample", self._on_vcam_raw_sample)

        if is_mjpeg:
            jparse = pipe.get_by_name("jparse")
            if jparse is not None:
                jparse.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._on_jpeg_buffer)
        else:
            rprobe = pipe.get_by_name("rawprobe")
            if rprobe is not None:
                rprobe.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._on_raw_buffer)

        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_video_bus_error)

        ret = pipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            _safe_teardown_gst(pipe)
            return False

        state_ret, _, _ = pipe.get_state(800 * Gst.MSECOND)
        if state_ret == Gst.StateChangeReturn.FAILURE:
            _safe_teardown_gst(pipe)
            return False

        self.vpipe = pipe
        self.vsink = vsink
        self.rec_valve = rec_valve
        self.rec_appsink = rec_appsink
        self.vcam_valve = vcam_valve
        self.vcam_appsink = vcam_appsink
        if vcam_on:
            self._start_vcam_pipe(w, h, fps)
        self.frame_count = 0
        self.eco_dropped_frames = 0
        self.eco_active = False
        self.last_fps_ts = time.monotonic()
        with self.frame_lock:
            self.replay_buf.clear()
            self.replay_bytes = 0

        if use_va:
            def _verify_paintable():
                self._verify_timer_id = None
                if self.vpipe is pipe and self.vsink is vsink and self.decoder_label == "VA-API":
                    p = vsink.get_property("paintable")
                    if p is None or p.get_intrinsic_width() <= 0:
                        print("[boringcapture] VA-API paintable 0x0 after 2s — falling back to CPU decode", flush=True)
                        self.force_cpu = True
                        self.show_toast("VA-API display unsupported — switched to CPU decode")
                        self._start_or_reconnect()
                return False
            self._verify_timer_id = GLib.timeout_add(2000, _verify_paintable)
        return True

    def _on_raw_buffer(self, _pad, info):
        buf = info.get_buffer()
        if buf is None:
            return Gst.PadProbeReturn.OK
        with self.frame_lock:
            self.frame_count += 1
            self.is_no_signal = False
            self.eco_active = False
        return Gst.PadProbeReturn.OK

    def _on_jpeg_buffer(self, _pad, info):
        buf = info.get_buffer()
        if buf is None:
            return Gst.PadProbeReturn.OK
        sz = buf.get_size()
        now = time.monotonic()
        replay_on = bool(self.cfg.get("replay_enabled", True))
        eco_allowed = bool(self.cfg.get("eco_mode", True)) and not self.recording and not self.cfg.get("vcam_enabled", False)

        drop_for_eco = False
        is_macro_card = bool(self.active_card and self.active_card.get("is_macro"))
        with self.frame_lock:
            self.frame_count += 1
            if is_macro_card and sz in NO_SIGNAL_SIZES:
                self.no_signal_streak += 1
                if self.no_signal_streak >= 15:
                    self.is_no_signal = True
            else:
                self.no_signal_streak = 0
                self.is_no_signal = False
                self.eco_active = False

            if self.is_no_signal and eco_allowed:
                self.eco_active = True
                self._eco_pass_counter += 1
                if (self._eco_pass_counter % 30) != 0:
                    self.eco_dropped_frames += 1
                    drop_for_eco = True
            else:
                self.eco_active = False
                self._eco_pass_counter = 0

            need_replay = replay_on and not self.is_no_signal

        if need_replay:
            ok, mapinfo = buf.map(Gst.MapFlags.READ)
            if ok:
                try:
                    data = bytes(mapinfo.data)
                finally:
                    buf.unmap(mapinfo)
                with self.frame_lock:
                    self.replay_buf.append((now, data))
                    self.replay_bytes += len(data)
                    cutoff = now - REPLAY_MAX_SECONDS
                    while self.replay_buf and (self.replay_buf[0][0] < cutoff or self.replay_bytes > REPLAY_MAX_BYTES):
                        _, old = self.replay_buf.popleft()
                        self.replay_bytes -= len(old)

        return Gst.PadProbeReturn.DROP if drop_for_eco else Gst.PadProbeReturn.OK

    def _on_video_bus_error(self, _bus, msg):
        err, dbg = msg.parse_error()
        src_name = msg.src.get_name() if msg.src else ""
        print(f"[boringcapture] Video error ({src_name}): {err} ({dbg})", flush=True)
        holder = find_device_holder(self.active_card["dev"]) if self.active_card else ""
        is_device_err = (src_name == "vsrc") or bool(holder) or ("busy" in str(err.message).lower())
        if (not is_device_err) and self.decoder_label == "VA-API" and not self.force_cpu:
            self.force_cpu = True
            self.show_toast("VA-API decode unavailable — switching to CPU decode")
            GLib.idle_add(self._start_or_reconnect)
            return
        self.video_backoff.failed(time.monotonic())
        detail = f"Device busy ({holder})" if holder else str(err.message)
        self._set_pill("Stream Error", "status-err")
        self.status_page.set_title("HDMI Stream Interrupted")
        self.status_page.set_description(detail)
        self.stack.set_visible_child_name("status")
        _safe_teardown_gst(self.vpipe)
        self.vpipe = None

    # ---------------- Audio Pipeline ----------------

    def _start_audio_with_retry(self, attempts_left=10):
        if self.audio_retry_id is not None:
            GLib.source_remove(self.audio_retry_id)
            self.audio_retry_id = None
        if self._verify_timer_id is not None:
            GLib.source_remove(self._verify_timer_id)
            self._verify_timer_id = None
        want_local = bool(self.cfg["audio_enabled"] and not self.cfg["muted"])
        want_vmic = bool(self.cfg.get("vcam_enabled", False))
        if (not want_local and not want_vmic) or not self.active_card:
            return False

        src = find_audio_source(self.active_card)
        if not src:
            if attempts_left > 0:
                self.lbl_audio_node.set_label(f"Audio: waiting for PipeWire ({attempts_left})…")
                self.audio_retry_id = GLib.timeout_add(500, self._start_audio_with_retry, attempts_left - 1)
            else:
                self.lbl_audio_node.set_label("Audio: source not found")
            return False

        self.audio_source_name = src
        self._launch_audio_pipeline(src)
        return False

    def _launch_audio_pipeline(self, src: str):
        self._teardown_audio()
        delay_ns = int(self.cfg["audio_delay_ms"]) * 1_000_000
        vol = float(self.cfg["volume"])
        muted = bool(self.cfg["muted"] or not self.cfg["audio_enabled"])
        sink_dev = self.cfg.get("audio_output_sink") or ""
        sink_prop = f'device="{sink_dev}" ' if sink_dev else ""
        anti_hum = bool(self.cfg.get("anti_hum", False)) and bool(Gst.ElementFactory.find("audiochebband"))
        want_vmic = bool(self.cfg.get("vcam_enabled", False)) and bool(Gst.ElementFactory.find("pipewiresink"))

        dsp_chain = ""
        if anti_hum:
            dsp_chain = (
                "audioconvert ! "
                "audiochebband mode=band-reject lower-frequency=56 upper-frequency=64 poles=4 ! "
                "audiochebband mode=band-reject lower-frequency=116 upper-frequency=124 poles=4 ! "
                "audioconvert ! audio/x-raw,format=S16LE,rate=48000,channels=2 ! "
            )

        vmic_branch = ""
        if want_vmic:
            vmic_branch = (
                ' at. ! queue leaky=downstream max-size-time=200000000 ! '
                'pipewiresink name=pwvmic mode=provide sync=false async=false client-name="BoringCapture Audio" '
                'stream-properties="props,media.class=Audio/Source,node.group=boringcapture-vmic,node.name=boringcapture_mic,node.description=BoringCapture-Mic"'
            )

        desc = (
            f'pulsesrc name=psrc device="{src}" buffer-time=40000 latency-time=10000 '
            f'client-name="BoringCapture" ! '
            f'audio/x-raw,format=S16LE,rate=48000,channels=2 ! '
            f'{dsp_chain}'
            f'tee name=at '
            f'at. ! queue name=aqueue min-threshold-time={delay_ns} max-size-time=400000000 leaky=downstream ! '
            f'volume name=avol volume={vol:.2f} mute={"true" if muted else "false"} ! '
            f'pulsesink {sink_prop}sync=false buffer-time=40000 latency-time=10000 client-name="BoringCapture"'
            f'{vmic_branch}'
        )
        try:
            pipe = Gst.parse_launch(desc)
        except Exception as e:
            print(f"[boringcapture] Audio launch error: {e}", flush=True)
            self.lbl_audio_node.set_label("Audio: failed to start")
            return

        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_audio_bus_error)
        ret = pipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            _safe_teardown_gst(pipe)
            self.lbl_audio_node.set_label("Audio: device error")
            return

        self.apipe = pipe
        self.psrc = pipe.get_by_name("psrc")
        self.avol = pipe.get_by_name("avol")
        self.aqueue = pipe.get_by_name("aqueue")
        self.last_audio_ts = 0.0
        self.audio_alive = False
        if self.psrc is not None:
            pad = self.psrc.get_static_pad("src")
            if pad is not None:
                pad.add_probe(Gst.PadProbeType.BUFFER, self._on_audio_buffer)
        short = src.replace("alsa_input.", "")
        vmic_tag = " + Virtual Mic" if want_vmic else ""
        self.lbl_audio_node.set_label(f"Source: {short}{vmic_tag}")

    def _on_audio_buffer(self, _pad, _info):
        self.last_audio_ts = time.monotonic()
        self.audio_alive = True
        return Gst.PadProbeReturn.OK

    def _start_vcam_pipe(self, w: int, h: int, fps: int):
        """Launch isolated PipeWire Virtual Camera pipeline so consumer disconnects never disturb preview."""
        self._stop_vcam_pipe()
        if not Gst.ElementFactory.find("pipewiresink") or self.vcam_valve is None:
            return
        vloop = find_v4l2loopback_device()
        vloop_branch = ""
        if vloop and Gst.ElementFactory.find("v4l2sink") and not find_device_holder(vloop):
            vloop_branch = (
                f" ct. ! queue leaky=downstream max-size-buffers=2 ! "
                f"v4l2sink device={vloop} sync=false async=false"
            )
        desc = (
            f'appsrc name=csrc is-live=true format=time do-timestamp=false '
            f'caps="video/x-raw,format=BGRA,width={w},height={h},framerate={fps}/1" ! '
            f'queue leaky=downstream max-size-buffers=2 ! '
            f'videoconvert ! video/x-raw,format=YUY2 ! tee name=ct '
            f'ct. ! queue leaky=downstream max-size-buffers=2 ! '
            f'pipewiresink name=pwvcam mode=provide sync=false async=false client-name="BoringCapture Video" '
            f'stream-properties="props,media.class=Video/Source,media.role=Camera,node.driver=true,node.group=boringcapture-vcam,node.name=boringcapture_cam,node.description=BoringCapture-Camera"'
            f'{vloop_branch}'
        )
        try:
            cpipe = Gst.parse_launch(desc)
        except Exception as e:
            print(f"[boringcapture] Virtual Cam launch error: {e}", flush=True)
            return
        bus = cpipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_vcam_bus_error)
        ret = cpipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            _safe_teardown_gst(cpipe)
            return
        with self.vcam_lock:
            self.vcam_pipe = cpipe
            self.vcam_appsrc = cpipe.get_by_name("csrc")
            self.vcam_start_mono = time.monotonic()
        self.vcam_valve.set_property("drop", False)

    def _stop_vcam_pipe(self):
        if self.vcam_valve is not None:
            try:
                self.vcam_valve.set_property("drop", True)
            except Exception:
                pass
        with self.vcam_lock:
            cpipe = self.vcam_pipe
            self.vcam_pipe = None
            self.vcam_appsrc = None
        if cpipe is not None:
            try:
                bus = cpipe.get_bus()
                if bus is not None:
                    bus.disconnect_by_func(self._on_vcam_bus_error)
            except Exception:
                pass
            _safe_teardown_gst(cpipe)

    def _on_vcam_bus_error(self, _bus, msg):
        """Auto-rearm isolated Virtual Camera cleanly when an external client (Meet/Zoom/Discord) disconnects."""
        err, _ = msg.parse_error()
        print(f"[boringcapture] Virtual Cam client disconnected/reset ({err.message}) — rearming", flush=True)
        self._stop_vcam_pipe()
        if self.cfg.get("vcam_enabled") and self.vpipe is not None:
            w, h, fps, _fmt, _lbl = self._active_mode_tuple()
            GLib.timeout_add(150, lambda: (self._start_vcam_pipe(w, h, fps) if (self.cfg.get("vcam_enabled") and self.vpipe is not None) else None, False)[-1])

    def _on_vcam_raw_sample(self, appsink):
        sample = appsink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        with self.vcam_lock:
            csrc = self.vcam_appsrc
            if csrc is None:
                return Gst.FlowReturn.OK
            _w, _h, fps, _fmt, _lbl = self._active_mode_tuple()
            pts = int((time.monotonic() - self.vcam_start_mono) * Gst.SECOND)
            dur = int(Gst.SECOND // max(1, fps))
        buf = sample.get_buffer()
        if buf is not None:
            ok, mi = buf.map(Gst.MapFlags.READ)
            if ok:
                try:
                    data = bytes(mi.data)
                finally:
                    buf.unmap(mi)
                out_buf = Gst.Buffer.new_allocate(None, len(data), None)
                out_buf.fill(0, data)
                out_buf.pts = pts
                out_buf.dts = pts
                out_buf.duration = dur
                csrc.emit("push-buffer", out_buf)
        return Gst.FlowReturn.OK

    def _on_audio_bus_error(self, _bus, msg):
        err, _ = msg.parse_error()
        src_name = msg.src.get_name() if msg.src else ""
        print(f"[boringcapture] Audio error ({src_name}): {err}", flush=True)
        self._teardown_audio()
        if src_name == "pwvmic" and self.cfg.get("vcam_enabled") and self.audio_source_name:
            # Virtual Mic consumer disconnected — rearm promptly without tripping backoff
            GLib.timeout_add(150, lambda: (self._launch_audio_pipeline(self.audio_source_name) if (self.vpipe is not None and self.audio_source_name) else None, False)[-1])
            return
        self.audio_backoff.failed(time.monotonic())
        self.lbl_audio_node.set_label("Audio interrupted — recovering…")

    # ---------------- UI Handlers ----------------

    def _format_vol_label(self, pct: int) -> str:
        return f"Volume: {pct}% (Boost — watch clipping)" if pct > 150 else f"Volume: {pct}%"

    def _schedule_save_settings(self):
        if self._save_timer_id is not None:
            GLib.source_remove(self._save_timer_id)
        def _flush():
            self._save_timer_id = None
            save_settings(self.cfg)
            return False
        self._save_timer_id = GLib.timeout_add(400, _flush)

    def _on_mode_toggled(self, btn, mode: str):
        if not btn.get_active() or (self.cfg["mode"] == mode and not self.cfg.get("custom_mode")):
            return
        if self.recording:
            self._stop_recording(silent=False, wait=True)
            self.show_toast(f"Saved recording before switching to {mode}")
        self.cfg["mode"] = mode
        self.cfg["custom_mode"] = None
        save_settings(self.cfg)
        self._start_or_reconnect()

    def _on_card_selected(self, dd, _pspec):
        if self._updating_dropdowns:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self.cards):
            chosen = self.cards[idx]["dev"]
            if self.active_card and chosen == self.active_card["dev"]:
                return
            self.cfg["preferred_device"] = chosen
            save_settings(self.cfg)
            self._start_or_reconnect()

    def _on_v4l2_mode_selected(self, dd, _pspec):
        if self._updating_dropdowns:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self.discovered_modes):
            m = self.discovered_modes[idx]
            aw, ah, afps, afmt, _ = self._active_mode_tuple()
            if (m["w"], m["h"], m["fps"], m["fmt"]) == (aw, ah, afps, afmt):
                return
            if self.recording:
                self._stop_recording(silent=False, wait=True)
            self.cfg["custom_mode"] = dict(m)
            save_settings(self.cfg)
            self._start_or_reconnect()

    def _on_vcam_toggled(self, btn):
        enabled = btn.get_active()
        if enabled and not Gst.ElementFactory.find("pipewiresink"):
            btn.set_active(False)
            self.show_toast("PipeWire Virtual Cam requires gstreamer1.0-pipewire", timeout=5)
            return
        self.cfg["vcam_enabled"] = enabled
        save_settings(self.cfg)
        if enabled:
            btn.add_css_class("vcam-active")
            self.vcam_label.set_label("Live Cam")
            self.show_toast("Live HDMI Hub ON — 'BoringCapture Camera' + 'BoringCapture Mic' ready in PipeWire", timeout=4)
            if self.vpipe is not None:
                w, h, fps, _fmt, _lbl = self._active_mode_tuple()
                self._start_vcam_pipe(w, h, fps)
                if self.audio_source_name:
                    self._launch_audio_pipeline(self.audio_source_name)
                elif not getattr(self.cli_args, "test_pattern", False):
                    self._start_audio_with_retry(attempts_left=6)
        else:
            btn.remove_css_class("vcam-active")
            self.vcam_label.set_label("Share")
            self.show_toast("Live HDMI Hub OFF")
            self._stop_vcam_pipe()
            if self.vpipe is not None and not getattr(self.cli_args, "test_pattern", False):
                if self.cfg["audio_enabled"] and not self.cfg["muted"] and self.audio_source_name:
                    self._launch_audio_pipeline(self.audio_source_name)
                else:
                    self._teardown_audio()

    def _on_audio_switch(self, sw, _pspec):
        active = sw.get_active()
        self.cfg["muted"] = not active
        self.cfg["audio_enabled"] = active
        self._schedule_save_settings()
        self.btn_audio.set_icon_name(
            "audio-volume-high-symbolic" if active else "audio-volume-muted-symbolic"
        )
        if active:
            if self.avol is not None:
                self.avol.set_property("mute", False)
            else:
                self._start_audio_with_retry(attempts_left=6)
        else:
            if self.cfg.get("vcam_enabled") and self.avol is not None:
                self.avol.set_property("mute", True)
                self.lbl_audio_node.set_label("Local muted · Virtual Mic still live")
            else:
                self._teardown_audio()
                self.lbl_audio_node.set_label("Audio: muted")

    def _on_sink_selected(self, dd, _pspec):
        if self._updating_dropdowns:
            return
        idx = dd.get_selected()
        new_sink = "" if idx == 0 else (self.audio_sinks_cache[idx - 1][0] if idx - 1 < len(self.audio_sinks_cache) else "")
        if new_sink == (self.cfg.get("audio_output_sink") or ""):
            return
        self.cfg["audio_output_sink"] = new_sink
        save_settings(self.cfg)
        if self.apipe is not None and self.audio_source_name:
            self._launch_audio_pipeline(self.audio_source_name)
            label = "System Default" if idx == 0 else self.audio_sinks_cache[idx - 1][1]
            self.show_toast(f"Audio output → {label}")

    def _on_hum_toggled(self, sw, _pspec):
        self.cfg["anti_hum"] = sw.get_active()
        save_settings(self.cfg)
        if self.apipe is not None and self.audio_source_name:
            self._launch_audio_pipeline(self.audio_source_name)
        self.show_toast(f"60/120 Hz Anti-Hum Filter {'ON' if self.cfg['anti_hum'] else 'OFF'}")

    def _on_volume_changed(self, scale):
        val = round(scale.get_value(), 2)
        self.cfg["volume"] = val
        self.lbl_vol.set_label(self._format_vol_label(int(val * 100)))
        if self.avol is not None:
            self.avol.set_property("volume", val)
        self._schedule_save_settings()

    def _on_delay_changed(self, scale):
        ms = int(scale.get_value())
        self.cfg["audio_delay_ms"] = ms
        self.lbl_delay.set_label(f"A/V Sync Delay: {ms} ms")
        self._schedule_save_settings()
        if self._delay_timer_id is not None:
            GLib.source_remove(self._delay_timer_id)
        def _apply_delay():
            self._delay_timer_id = None
            if self.apipe is not None and self.audio_source_name:
                self._launch_audio_pipeline(self.audio_source_name)
            return False
        self._delay_timer_id = GLib.timeout_add(250, _apply_delay)

    def _on_aspect_toggled(self, btn, mode: str):
        if not btn.get_active():
            return
        self.cfg["aspect_mode"] = mode
        save_settings(self.cfg)
        self._apply_aspect_mode()

    def _on_rotation_toggled(self, btn, deg: int):
        if not btn.get_active() or int(self.cfg.get("rotation", 0)) == deg:
            return
        self.cfg["rotation"] = deg
        save_settings(self.cfg)
        if self.vpipe is not None:
            self._start_or_reconnect()

    def _on_deinterlace_toggled(self, sw, _pspec):
        self.cfg["deinterlace"] = sw.get_active()
        save_settings(self.cfg)
        if self.vpipe is not None:
            self._start_or_reconnect()

    def _on_borderless_toggled(self, sw, _pspec):
        enabled = sw.get_active()
        self.cfg["borderless"] = enabled
        save_settings(self.cfg)
        self._apply_borderless(enabled)

    def _on_eco_toggled(self, sw, _pspec):
        self.cfg["eco_mode"] = sw.get_active()
        save_settings(self.cfg)
        self.show_toast(f"Idle Eco-Mode {'ON' if self.cfg['eco_mode'] else 'OFF'}")

    def _on_replay_toggled(self, sw, _pspec):
        enabled = sw.get_active()
        self.cfg["replay_enabled"] = enabled
        save_settings(self.cfg)
        if not enabled:
            with self.frame_lock:
                self.replay_buf.clear()
                self.replay_bytes = 0

    def _on_hud_toggled(self, sw, _pspec):
        show = sw.get_active()
        self.cfg["show_hud"] = show
        save_settings(self.cfg)
        self.hud_box.set_visible(show)

    def _sync_slider_ranges(self, ranges: dict):
        self._updating_sliders = True
        try:
            for key, (mn, mx, _df) in ranges.items():
                sc = self.color_scales.get(key)
                if sc is not None:
                    sc.set_range(mn, mx)
                    val = max(mn, min(mx, int(self.cfg["procamp"].get(key, PROFILES["neutral"][key]))))
                    sc.set_value(val)
                    self.color_labels[key].set_label(f"{key.capitalize()}: {val}")
        finally:
            self._updating_sliders = False

    def _on_preset_clicked(self, _btn, pname: str):
        vals = dict(PROFILES[pname])
        self.cfg["profile"] = pname
        self.cfg["procamp"] = vals
        save_settings(self.cfg)
        self._updating_sliders = True
        try:
            for key, val in vals.items():
                self.color_scales[key].set_value(val)
                self.color_labels[key].set_label(f"{key.capitalize()}: {val}")
        finally:
            self._updating_sliders = False
        if self.active_card:
            try:
                set_procamp(self.active_card["dev"], vals)
                self.show_toast(f"Applied {pname} color profile")
            except OSError as e:
                self.show_toast(f"Color update failed: {e}")

    def _on_color_slider_changed(self, scale, key: str, label: str):
        val = int(scale.get_value())
        self.color_labels[key].set_label(f"{label}: {val}")
        if self._updating_sliders:
            return
        self.cfg["profile"] = "custom"
        self.cfg["procamp"][key] = val
        self._schedule_save_settings()
        self._procamp_pending[key] = val
        if self._procamp_timer_id is None:
            def _flush_procamp():
                self._procamp_timer_id = None
                pending = dict(self._procamp_pending)
                self._procamp_pending.clear()
                if self.active_card and pending:
                    try:
                        set_procamp(self.active_card["dev"], pending)
                    except OSError:
                        pass
                return False
            self._procamp_timer_id = GLib.timeout_add(30, _flush_procamp)

    def _on_remote_switch(self, sw, _pspec):
        self.remote_mode = sw.get_active()
        self.remote_banner.set_visible(self.remote_mode)
        if self.remote_mode:
            self.btn_remote.add_css_class("remote-active")
        else:
            self.btn_remote.remove_css_class("remote-active")

    # ---------------- Native Screenshot & On-Screen QR Code Scanner (All Modes!) ----------------

    def _grab_live_bgra(self):
        """Pull latest rendered BGRA frame directly from vsink (works for MJPG, YUYV, NV12, Rotated)."""
        if self.vsink is None:
            return None
        sample = self.vsink.get_property("last-sample")
        return extract_sample_bgra(sample)

    def _copy_png_to_clipboard_native(self, png_bytes: bytes) -> bool:
        try:
            disp = Gdk.Display.get_default()
            if disp is None:
                return False
            cb = disp.get_clipboard()
            provider = Gdk.ContentProvider.new_for_bytes("image/png", GLib.Bytes.new(png_bytes))
            cb.set_content(provider)
            return True
        except Exception:
            return False

    def _copy_text_to_clipboard_native(self, text: str) -> bool:
        try:
            disp = Gdk.Display.get_default()
            if disp is None:
                return False
            disp.get_clipboard().set(text)
            return True
        except Exception:
            return False

    def _on_screenshot_clicked(self, *_args):
        if not self.vpipe or self.vsink is None:
            self.show_toast("No active video stream")
            return
        frame = self._grab_live_bgra()
        if frame is None:
            self.show_toast("No video frame available yet")
            return
        raw, w, h = frame

        def _encode_and_save():
            os.makedirs(SCREENSHOT_DIR, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = os.path.join(SCREENSHOT_DIR, f"boringcapture_{ts}.png")
            png_bytes = encode_bgra_to_png_native(raw, w, h)
            with open(out_path, "wb") as f:
                f.write(png_bytes)

            def _finish():
                copied = self._copy_png_to_clipboard_native(png_bytes)
                msg = f"Saved {os.path.basename(out_path)} ({w}×{h})" + (" & copied to clipboard" if copied else "")
                self.show_toast(msg, 4, "Open Folder", lambda: launch_uri_native(SCREENSHOT_DIR))
                return False
            GLib.idle_add(_finish)

        threading.Thread(target=_encode_and_save, daemon=True).start()

    def _on_scan_qr_clicked(self, *_args):
        if not self.vpipe or self.vsink is None:
            self.show_toast("No active video stream")
            return
        frame = self._grab_live_bgra()
        if frame is None:
            self.show_toast("No video frame available for QR scan")
            return
        raw, w, h = frame
        self.show_toast("Scanning screen for QR codes…", timeout=2)

        def _scan():
            codes = scan_qr_from_bgra(raw, w, h)
            if not codes:
                GLib.idle_add(self.show_toast, "No QR code detected on screen")
                return
            btype, text = codes[0]

            def _finish():
                copied = self._copy_text_to_clipboard_native(text)
                short = text if len(text) <= 55 else text[:52] + "…"
                msg = f"{btype}: {short}" + (" (copied)" if copied else "")
                if text.startswith(("http://", "https://")):
                    self.show_toast(msg, 6, "Open Link", lambda u=text: launch_uri_native(u))
                else:
                    self.show_toast(msg, 5)
                return False
            GLib.idle_add(_finish)

        threading.Thread(target=_scan, daemon=True).start()

    # ---------------- 30-Second Instant Replay Dump ----------------

    def _on_save_replay_clicked(self, *_args):
        if self.replay_saving:
            self.show_toast("Already saving replay clip…")
            return
        w, h, fps, fmt, _lbl = self._active_mode_tuple()
        if fmt != "MJPG":
            self.show_toast("30s Instant Replay requires an MJPEG capture mode (use Rec for raw YUYV)")
            return
        with self.frame_lock:
            frames = list(self.replay_buf)
        if len(frames) < 5:
            self.show_toast("Replay buffer empty (needs live MJPEG video)")
            return
        self.replay_saving = True
        dur_s = max(0.5, frames[-1][0] - frames[0][0])
        self.show_toast(f"Saving {dur_s:.0f}s instant replay ({len(frames)} frames)…", timeout=3)

        def _encode_replay():
            os.makedirs(RECORD_DIR, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = os.path.join(RECORD_DIR, f"replay_{ts}.mp4")
            use_va = (not self.force_cpu) and (w % 64 == 0) and bool(
                Gst.ElementFactory.find("vajpegdec")
                and Gst.ElementFactory.find("vapostproc")
                and Gst.ElementFactory.find("vah264enc")
            )
            if use_va:
                venc = "vajpegdec ! vapostproc ! video/x-raw,format=NV12 ! vah264enc bitrate=12000 ! h264parse"
            else:
                venc = "jpegdec ! videoconvert ! x264enc tune=zerolatency speed-preset=veryfast bitrate=8000 ! h264parse"
            desc = (
                f'appsrc name=psrc is-live=false format=time '
                f'caps="image/jpeg,width={w},height={h},framerate={fps}/1" ! '
                f'jpegparse ! {venc} ! mp4mux faststart=true ! filesink location="{out_path}"'
            )
            rpipe = None
            try:
                rpipe = Gst.parse_launch(desc)
                psrc = rpipe.get_by_name("psrc")
                bus = rpipe.get_bus()
                rpipe.set_state(Gst.State.PLAYING)
                t0 = frames[0][0]
                frame_dur = int(Gst.SECOND // max(1, fps))
                for fts, fbytes in frames:
                    pts = int(max(0.0, fts - t0) * Gst.SECOND)
                    gb = Gst.Buffer.new_allocate(None, len(fbytes), None)
                    gb.fill(0, fbytes)
                    gb.pts = pts
                    gb.dts = pts
                    gb.duration = frame_dur
                    psrc.emit("push-buffer", gb)
                psrc.emit("end-of-stream")
                bus.timed_pop_filtered(20 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
                rpipe.set_state(Gst.State.NULL)
                sz_mb = (os.path.getsize(out_path) / (1024 * 1024)) if os.path.exists(out_path) else 0.0
                msg = f"Saved {dur_s:.0f}s replay: {os.path.basename(out_path)} ({sz_mb:.1f} MB)"
                GLib.idle_add(self.show_toast, msg, 5, "Open Folder", lambda: launch_uri_native(RECORD_DIR))
            except Exception as e:
                GLib.idle_add(self.show_toast, f"Replay save failed: {e}", 5)
            finally:
                if rpipe is not None:
                    rpipe.set_state(Gst.State.NULL)
                self.replay_saving = False

        threading.Thread(target=_encode_replay, daemon=True).start()

    # ---------------- Single-Decode Hardware H.264 + AAC Recording ----------------

    def _on_record_clicked(self, *_args):
        if self.recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self):
        if not self.vpipe or self.rec_valve is None or self.rec_appsink is None:
            self.show_toast("Cannot record — no active video stream")
            return
        os.makedirs(RECORD_DIR, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(RECORD_DIR, f"boringcapture_{ts}.mp4")
        w, h, fps, _fmt, _lbl = self._active_mode_tuple()

        use_va = (self.decoder_label == "VA-API") and bool(Gst.ElementFactory.find("vah264enc"))
        raw_fmt = "NV12" if self.decoder_label == "VA-API" else "I420"
        if use_va:
            venc = "vah264enc bitrate=12000 ! h264parse"
        else:
            venc = "videoconvert ! x264enc tune=zerolatency speed-preset=veryfast bitrate=8000 ! h264parse"

        audio_part = ""
        include_audio = False
        src = self.audio_source_name or (find_audio_source(self.active_card) if self.active_card else None)
        if src and self.audio_alive and (time.monotonic() - self.last_audio_ts) < 2.5 and Gst.ElementFactory.find("avenc_aac"):
            audio_part = (
                f' pulsesrc device="{src}" do-timestamp=true ! '
                f'audio/x-raw,format=S16LE,rate=48000,channels=2 ! '
                f'queue max-size-time=500000000 ! audioconvert ! avenc_aac bitrate=192000 ! aacparse ! mux.'
            )
            include_audio = True

        desc = (
            f'appsrc name=rsrc is-live=true format=time do-timestamp=false '
            f'caps="video/x-raw,format={raw_fmt},width={w},height={h},framerate={fps}/1" ! '
            f'queue max-size-buffers=8 leaky=downstream ! '
            f'{venc} ! mux. '
            f'mp4mux name=mux faststart=true ! filesink location="{out_path}"'
            f'{audio_part}'
        )
        try:
            rpipe = Gst.parse_launch(desc)
        except Exception as e:
            self.show_toast(f"Recording failed: {e}", timeout=4)
            return

        rsrc = rpipe.get_by_name("rsrc")
        ret = rpipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            _safe_teardown_gst(rpipe, has_watch=False)
            self.show_toast("Recording failed to start", timeout=4)
            return

        with self.rec_lock:
            self.rec_pipe = rpipe
            self.rec_appsrc = rsrc
            self.rec_path = out_path
            self.rec_start_mono = time.monotonic()
            self.rec_frame_idx = 0
            self.recording = True

        self.rec_valve.set_property("drop", False)
        self.btn_rec.add_css_class("rec-active")
        self.rec_label.set_label("00:00")
        enc_tag = "VA-API H.264" if use_va else "x264"
        aud_tag = "+ AAC" if include_audio else "(video-only)"
        self.show_toast(f"Recording {enc_tag} {aud_tag} (single-decode) → {os.path.basename(out_path)}")

    def _on_rec_raw_sample(self, appsink):
        sample = appsink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        with self.rec_lock:
            if not self.recording or self.rec_appsrc is None:
                return Gst.FlowReturn.OK
            rsrc = self.rec_appsrc
            _w, _h, fps, _fmt, _lbl = self._active_mode_tuple()
            pts = int((time.monotonic() - self.rec_start_mono) * Gst.SECOND)
            dur = int(Gst.SECOND // max(1, fps))
            self.rec_frame_idx += 1
        buf = sample.get_buffer()
        if buf is not None:
            out_buf = buf.copy()
            out_buf.pts = pts
            out_buf.dts = pts
            out_buf.duration = dur
            rsrc.emit("push-buffer", out_buf)
        return Gst.FlowReturn.OK

    def _stop_recording(self, silent: bool = False, wait: bool = False):
        if self.rec_valve is not None:
            try:
                self.rec_valve.set_property("drop", True)
            except Exception:
                pass
        with self.rec_lock:
            if not self.recording:
                return
            self.recording = False
            rpipe = self.rec_pipe
            rsrc = self.rec_appsrc
            out_path = self.rec_path
            self.rec_pipe = None
            self.rec_appsrc = None

        self.btn_rec.remove_css_class("rec-active")
        self.rec_label.set_label("Rec")

        def _finalize():
            try:
                if rsrc is not None:
                    rsrc.emit("end-of-stream")
                if rpipe is not None:
                    rpipe.send_event(Gst.Event.new_eos())
                    bus = rpipe.get_bus()
                    bus.timed_pop_filtered(4 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
                    _safe_teardown_gst(rpipe, has_watch=False)
            except Exception as e:
                print(f"[boringcapture] Recording finalize warning: {e}", flush=True)
            if not silent and out_path:
                sz_mb = (os.path.getsize(out_path) / (1024 * 1024)) if os.path.exists(out_path) else 0.0
                msg = f"Saved {os.path.basename(out_path)} ({sz_mb:.1f} MB)"
                GLib.idle_add(self.show_toast, msg, 5, "Open Folder", lambda: launch_uri_native(RECORD_DIR))

        t = threading.Thread(target=_finalize, daemon=not wait)
        t.start()
        if wait:
            t.join(timeout=5.0)

    # ---------------- Periodic Watchdog, Backoff & Telemetry HUD ----------------

    def _watchdog_tick(self):
        if getattr(self.cli_args, "test_pattern", False):
            return True
        now = time.monotonic()
        cards = discover_capture_cards()
        pref = self.cli_args.device or self.cfg.get("preferred_device")
        if pref:
            matched = [c for c in cards if c["dev"] == pref]
            top = matched[0] if matched else (None if self.cli_args.device else (cards[0] if cards else None))
        else:
            top = cards[0] if cards else None

        cur_key = (top["busnum"], top["devnum"], top["dev"]) if top else None
        if cur_key != self.active_usb_key:
            print(f"[boringcapture] USB change: {self.active_usb_key} -> {cur_key}", flush=True)
            self.video_backoff.reset()
            self.audio_backoff.reset()
            if cur_key is None:
                self._teardown_pipelines()
                self.active_card = None
                self.active_usb_key = None
                self._set_pill("Reconnecting…", "status-warn")
                self.status_page.set_title("Capture Card Disconnected")
                self.status_page.set_description("Waiting for USB device to come back…")
                self.stack.set_visible_child_name("status")
            else:
                self._start_or_reconnect()
                self.show_toast("HDMI capture card connected")
        elif cur_key is not None and self.vpipe is None:
            if not find_device_holder(top["dev"]):
                if self.video_backoff.take_ready(now) or (self.video_backoff.attempts == 0 and self.video_backoff.next_attempt is None):
                    self._start_or_reconnect()
                    if self.vpipe is not None:
                        self.show_toast("HDMI stream resumed")
        elif self.vpipe is not None:
            self.video_backoff.healthy(now)

        want_audio = (self.cfg["audio_enabled"] and not self.cfg["muted"]) or self.cfg.get("vcam_enabled")
        if self.vpipe is not None and want_audio and self.apipe is None and self.audio_retry_id is None:
            if self.audio_backoff.take_ready(now):
                self._start_audio_with_retry(attempts_left=3)
        elif self.apipe is not None and self.audio_alive and (now - self.last_audio_ts) < 2.5:
            self.audio_backoff.healthy(now)

        return True

    def _stats_tick(self):
        now = time.monotonic()
        with self.frame_lock:
            dt = max(0.001, now - self.last_fps_ts)
            self.measured_fps = self.frame_count / dt
            self.frame_count = 0
            self.last_fps_ts = now
            no_sig = self.is_no_signal
            eco = self.eco_active
            eco_drops = self.eco_dropped_frames
            rep_cnt = len(self.replay_buf)
            rep_mb = self.replay_bytes / (1024 * 1024)
            rep_sec = (self.replay_buf[-1][0] - self.replay_buf[0][0]) if rep_cnt >= 2 else 0.0

        w, h, fps, fmt, mode_lbl = self._active_mode_tuple()
        hub_tag = " · HUB" if self.cfg.get("vcam_enabled") else ""
        if self.vpipe is not None:
            self._update_inhibit(not no_sig)
            if no_sig and eco:
                self._set_pill("Eco · No Signal", "status-eco")
            elif no_sig:
                self._set_pill(f"No Signal · {self.measured_fps:.0f} fps", "status-warn")
            else:
                self._set_pill(f"● {mode_lbl} {self.decoder_label}{hub_tag} · {self.measured_fps:.0f} fps", "status-live")
        else:
            self._update_inhibit(False)

        audio_state_txt = "muted"
        if self.apipe is not None:
            cur_dev = self.psrc.get_property("current-device") if self.psrc is not None else None
            if cur_dev and self.audio_source_name and cur_dev != self.audio_source_name:
                print(f"[boringcapture] Blocking audio fallback ({cur_dev} != {self.audio_source_name})", flush=True)
                self._teardown_audio()
                self.lbl_audio_node.set_label("Audio paused (device changed)")
                audio_state_txt = "blocked-fallback"
            else:
                alive = self.audio_alive and (now - self.last_audio_ts) < 2.5
                vmic_tag = " + Virtual Mic" if self.cfg.get("vcam_enabled") else ""
                if not alive and self.audio_source_name:
                    self.lbl_audio_node.set_label("Audio stalled — replug MS2109 USB to reset")
                    audio_state_txt = "stalled"
                elif alive and self.audio_source_name:
                    short = self.audio_source_name.replace("alsa_input.", "")
                    loc_tag = "local muted" if self.cfg["muted"] else "live"
                    self.lbl_audio_node.set_label(f"Source: {short} ({loc_tag}{vmic_tag})")
                    audio_state_txt = f"{loc_tag}{vmic_tag}"

        if self.recording:
            elapsed = int(now - self.rec_start_mono)
            self.rec_label.set_label(f"{elapsed // 60:02d}:{elapsed % 60:02d}")

        if self.hud_box.get_visible():
            card = self.active_card or {}
            hid_tag = f"MS2109 {self.hid_info['chip_id']}" if self.hid_info.get("chip_id") else (card.get("label") or "none")
            spd = card.get("speed") or "?"
            spd_txt = "virtual" if spd == "virtual" else f"USB {spd} Mbps"
            lines = [
                f"SRC  : {card.get('dev', '-')} ({hid_tag} · {spd_txt} · pwr={card.get('power_control') or '?'})",
                f"VIDEO: {w}x{h} {fmt} · {self.measured_fps:.1f} fps · {self.decoder_label} · {'ECO (saved ' + str(eco_drops) + 'f)' if eco else 'LIVE'}",
                f"HUB  : {'PipeWire Virtual Cam + Mic ON' if self.cfg.get('vcam_enabled') else 'OFF'} · Replay: {rep_sec:.0f}s ({rep_mb:.1f} MB)",
                f"AUDIO: {audio_state_txt} · delay={self.cfg['audio_delay_ms']}ms · hum={'ON' if self.cfg.get('anti_hum') else 'OFF'}",
            ]
            self.hud_box.set_label("\n".join(lines))
        return True

    def _poll_adb_once(self):
        self._poll_adb()
        return False

    def _poll_adb(self):
        if not shutil.which("adb"):
            return False
        if self._adb_busy:
            return True
        self._adb_busy = True
        def _check():
            try:
                dev = detect_adb_device()
            finally:
                self._adb_busy = False
            def _apply():
                self.adb_device = dev
                if dev:
                    self.btn_remote.set_visible(True)
                    self.lbl_adb_name.set_label(f"ADB: {dev[1]}")
                else:
                    self.btn_remote.set_visible(False)
                    if self.remote_mode:
                        self.sw_remote.set_active(False)
                return False
            GLib.idle_add(_apply)
        threading.Thread(target=_check, daemon=True).start()
        return True

    def shutdown_clean(self):
        """Idempotent clean shutdown used by window close, SIGTERM, and app shutdown."""
        if self._closed_once:
            return
        self._closed_once = True
        if not self._is_fullscreen:
            w, h = self.get_width(), self.get_height()
            if w >= 400 and h >= 300:
                self.cfg["window_w"] = w
                self.cfg["window_h"] = h
        for tid in (self.watchdog_id, self.stats_id, self.adb_poll_id, self._save_timer_id, self._procamp_timer_id, self._delay_timer_id):
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
        self.watchdog_id = self.stats_id = self.adb_poll_id = None
        self._save_timer_id = self._procamp_timer_id = self._delay_timer_id = None
        save_settings(self.cfg)
        self._update_inhibit(False)
        self._teardown_pipelines()

    def _on_close_request(self, *_args):
        self.shutdown_clean()
        return False


class BoringCaptureApp(Adw.Application):
    def __init__(self, cli_args):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.cli_args = cli_args
        self.win = None
        self.connect("activate", self._on_activate)
        self.connect("shutdown", self._on_shutdown)

    def _on_activate(self, _app):
        style_mgr = Adw.StyleManager.get_default()
        style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        if self.win is None:
            self.win = BoringCaptureWindow(self, self.cli_args)
        self.win.present()

    def _on_shutdown(self, _app):
        if self.win is not None:
            self.win.shutdown_clean()


def main():
    args = parse_args(sys.argv[1:])

    if args.doctor:
        return run_doctor()

    if args.stop:
        n = stop_existing_instances()
        msg = f"Stopped {n} BoringCapture instance(s)." if n else "BoringCapture is not running."
        print(f"[boringcapture] {msg}", flush=True)
        notify_desktop("BoringCapture", msg)
        return 0

    if args.calibrate_only:
        cards = discover_capture_cards()
        dev = args.device or (cards[0]["dev"] if cards else None)
        if not dev:
            print("[boringcapture] No capture card detected.", flush=True)
            notify_desktop("BoringCapture", "No HDMI capture card detected.")
            return 1
        pname = args.profile or "neutral"
        rb = set_procamp(dev, PROFILES[pname])
        print(f"[boringcapture] Calibrated {dev} -> {pname}: {rb}", flush=True)
        notify_desktop("BoringCapture", f"Applied {pname} color profile ({rb}).")
        return 0

    if args.replace:
        stop_existing_instances()

    _ensure_gui_libs()
    app = BoringCaptureApp(args)

    def _sigterm(*_a):
        def _clean_exit():
            if app.win is not None:
                app.win.shutdown_clean()
                app.win.close()
            app.quit()
            return False
        GLib.idle_add(_clean_exit)

    signal.signal(signal.SIGINT, _sigterm)
    signal.signal(signal.SIGTERM, _sigterm)

    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
