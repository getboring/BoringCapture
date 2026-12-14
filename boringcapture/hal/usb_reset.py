# SPDX-License-Identifier: MIT
"""Software USB capture-card reset (USBDEVFS_RESET) and optional v4l2loopback helper."""

import fcntl
import os
import shutil
import subprocess
import sys

from .v4l2 import discover_capture_cards, find_v4l2loopback_device

# Linux <linux/usbdevice_fs.h>: #define USBDEVFS_RESET _IO('U', 20)
USBDEVFS_RESET = 0x5514


def get_usb_dev_path(card: dict | None) -> str | None:
    """Return `/dev/bus/usb/BBB/DDD` for a discovered capture card, or None if not USB."""
    if not card:
        return None
    bus = str(card.get("busnum") or "").strip()
    dev = str(card.get("devnum") or "").strip()
    if not (bus.isdigit() and dev.isdigit()):
        return None
    return f"/dev/bus/usb/{int(bus):03d}/{int(dev):03d}"


def is_capture_card_usb_path(usb_dev_path: str) -> bool:
    """Validate that `usb_dev_path` belongs to a discovered V4L2 capture card before resetting."""
    if not usb_dev_path or not usb_dev_path.startswith("/dev/bus/usb/"):
        return False
    target = os.path.realpath(usb_dev_path)
    for c in discover_capture_cards():
        p = get_usb_dev_path(c)
        if p and os.path.realpath(p) == target:
            return True
    return False


def reset_usb_device_direct(usb_dev_path: str) -> tuple[bool, str]:
    """Issue Linux USBDEVFS_RESET ioctl directly (requires uaccess udev rule or root)."""
    if not usb_dev_path or not os.path.exists(usb_dev_path):
        return (False, f"USB device path not found: {usb_dev_path}")
    if not is_capture_card_usb_path(usb_dev_path):
        return (False, f"Refusing to reset non-capture USB device: {usb_dev_path}")
    try:
        fd = os.open(usb_dev_path, os.O_WRONLY)
        try:
            fcntl.ioctl(fd, USBDEVFS_RESET, 0)
        finally:
            os.close(fd)
        return (True, f"USB reset succeeded on {usb_dev_path}")
    except PermissionError:
        return (False, "PermissionError")
    except OSError as e:
        return (False, f"USB reset failed: {e}")


def _resolve_pkexec_helper_cmd(usb_dev_path: str) -> list[str]:
    """Build a safe pkexec command that works for both standalone zipapp and dev checkouts."""
    argv0 = os.path.realpath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    if argv0 and os.path.isfile(argv0) and os.access(argv0, os.X_OK) and os.path.basename(argv0) != os.path.basename(sys.executable):
        return ["pkexec", argv0, "--reset-usb", usb_dev_path]
    return ["pkexec", sys.executable, "-m", "boringcapture", "--reset-usb", usb_dev_path]


def reset_usb_capture_card(card: dict | None, allow_pkexec: bool = True) -> tuple[bool, str]:
    """Reset a USB capture card via zero-sudo USBDEVFS_RESET, falling back to pkexec if needed."""
    usb_path = get_usb_dev_path(card)
    if not usb_path:
        return (False, "Active source is not a resettable USB capture card")
    ok, msg = reset_usb_device_direct(usb_path)
    if ok:
        return (True, msg)
    if msg == "PermissionError" and allow_pkexec and shutil.which("pkexec"):
        try:
            cmd = _resolve_pkexec_helper_cmd(usb_path)
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
            if res.returncode == 0:
                return (True, f"USB reset succeeded via pkexec on {usb_path}")
            detail = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
            return (False, f"USB reset cancelled or failed: {detail}")
        except Exception as e:
            return (False, f"pkexec USB reset failed: {e}")
    return (False, f"USB reset requires udev uaccess rule or pkexec ({msg})")


def is_v4l2loopback_installed() -> bool:
    """Return True if the v4l2loopback kernel module is installed on this kernel."""
    if find_v4l2loopback_device():
        return True
    modinfo = shutil.which("modinfo") or "/sbin/modinfo"
    if not os.path.exists(modinfo):
        return False
    try:
        res = subprocess.run([modinfo, "v4l2loopback"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        return res.returncode == 0
    except Exception:
        return False


def enable_v4l2loopback_via_pkexec() -> tuple[bool, str]:
    """Load v4l2loopback via pkexec for legacy V4L2-only apps (Zoom / Teams / Slack)."""
    existing = find_v4l2loopback_device()
    if existing:
        return (True, f"Legacy V4L2 Virtual Cam already active at {existing}")
    if not shutil.which("pkexec"):
        return (False, "pkexec not found; run: sudo modprobe v4l2loopback exclusive_caps=1 card_label=\"BoringCapture Camera\"")
    modprobe = shutil.which("modprobe") or "/sbin/modprobe"
    try:
        res = subprocess.run(
            ["pkexec", modprobe, "v4l2loopback", "exclusive_caps=1", "card_label=BoringCapture Camera"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
        if res.returncode == 0:
            dev = find_v4l2loopback_device()
            return (True, f"Legacy V4L2 Virtual Cam enabled ({dev or '/dev/video*'})")
        detail = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
        return (False, f"Could not load v4l2loopback: {detail}")
    except Exception as e:
        return (False, f"Failed to load v4l2loopback: {e}")
