# SPDX-License-Identifier: MIT
"""Pure-kernel V4L2 capture card discovery, mode enumeration, ProcAmp, and EBUSY inspection."""

import fcntl
import glob
import os
import struct

from .. import MACRO_VIDS

CTRL_IDS = {
    "brightness": 0x00980900,
    "contrast":   0x00980901,
    "saturation": 0x00980902,
    "hue":        0x00980903,
}


def _iowr(t: str, nr: int, size: int) -> int:
    return (3 << 30) | (size << 16) | (ord(t) << 8) | nr


VIDIOC_ENUM_FMT = _iowr("V", 2, 64)
VIDIOC_G_CTRL = _iowr("V", 27, 8)
VIDIOC_S_CTRL = _iowr("V", 28, 8)
VIDIOC_QUERYCTRL = _iowr("V", 36, 68)
VIDIOC_ENUM_FRAMESIZES = _iowr("V", 74, 44)
VIDIOC_ENUM_FRAMEINTERVALS = _iowr("V", 75, 52)
V4L2_BUF_TYPE_VIDEO_CAPTURE = 1


def read_sysfs_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def discover_capture_cards() -> list[dict]:
    """Return list of dicts for V4L2 video capture devices, MacroSilicon first."""
    cards = []
    for vdir in sorted(glob.glob("/sys/class/video4linux/video*")):
        try:
            idx = read_sysfs_text(os.path.join(vdir, "index"))
            if idx != "0":
                continue
            name = read_sysfs_text(os.path.join(vdir, "name"))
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
                    vid = read_sysfs_text(vf).lower()
                    pid = read_sysfs_text(pf).lower()
                    busnum = read_sysfs_text(os.path.join(cur, "busnum"))
                    devnum = read_sysfs_text(os.path.join(cur, "devnum"))
                    speed = read_sysfs_text(os.path.join(cur, "speed"))
                    pwr_ctrl = read_sysfs_text(os.path.join(cur, "power", "control"))
                    pwr_stat = read_sysfs_text(os.path.join(cur, "power", "runtime_status"))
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


def find_v4l2loopback_device() -> str | None:
    """Return first available v4l2loopback device path if module is loaded, else None."""
    for vdir in sorted(glob.glob("/sys/class/video4linux/video*")):
        name = read_sysfs_text(os.path.join(vdir, "name")).lower()
        uevent = read_sysfs_text(os.path.join(vdir, "device", "uevent")).lower()
        if "v4l2loopback" in name or "v4l2loopback" in uevent or "capture view" in name or "boringcapture" in name or "hdmi capture" in name:
            return "/dev/" + os.path.basename(vdir)
    return None


def enumerate_v4l2_modes(dev: str) -> list[dict]:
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
                        comm = read_sysfs_text(f"/proc/{entry}/comm")
                        if comm not in passive_daemons:
                            holders.append(f"{comm} (PID {entry})")
                        break
                except OSError:
                    pass
        except OSError:
            continue
    return ", ".join(holders[:3])
