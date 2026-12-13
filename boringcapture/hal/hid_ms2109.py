# SPDX-License-Identifier: MIT
"""Direct /dev/hidraw XDATA chip probe for MacroSilicon MS2109 (MIT ms210x-tools protocol)."""

import fcntl
import os

from .v4l2 import _iowr, read_sysfs_text

HIDIOCSFEATURE = lambda length: _iowr("H", 0x06, length)
HIDIOCGFEATURE = lambda length: _iowr("H", 0x07, length)


def probe_ms2109_hidraw() -> dict:
    """Read MS2109 chip ID (XDATA 0xF800 == 0xA7) via /dev/hidraw (MIT ms210x-tools protocol)."""
    res = {"found": False, "dev": None, "chip_id": None, "ok": False, "error": None}
    try:
        for entry in sorted(os.scandir("/sys/class/hidraw"), key=lambda e: e.name):
            mod = read_sysfs_text(f"/sys/class/hidraw/{entry.name}/device/modalias").upper()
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
