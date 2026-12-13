# SPDX-License-Identifier: MIT
"""Optional Android/Portal ADB device detection and async remote input helper."""

import shutil
import subprocess
import threading


def detect_adb_device() -> tuple[str, str] | None:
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


def send_adb_async(args_list: list[str], serial: str | None = None) -> None:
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
