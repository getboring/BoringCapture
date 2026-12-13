# SPDX-License-Identifier: MIT
"""Desktop notification and native GIO URI launcher helpers."""

import os
import shutil
import subprocess

from . import gi_env


def notify_desktop(title: str, body: str) -> None:
    """Best-effort CLI notification (strictly optional; never required)."""
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", "-a", "BoringCapture", "-i", "boringcapture", title, body],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def launch_uri_native(uri_or_path: str) -> None:
    """Open a folder or URL using native GIO (zero xdg-open dependency)."""
    if not uri_or_path:
        return
    if gi_env.Gio is None or gi_env.GLib is None:
        gi_env.ensure_gui_libs()
    if "://" not in uri_or_path:
        uri = gi_env.GLib.filename_to_uri(os.path.abspath(uri_or_path), None)
    else:
        uri = uri_or_path
    try:
        gi_env.Gio.AppInfo.launch_default_for_uri(uri, None)
    except Exception as e:
        print(f"[boringcapture] URI open warning: {e}", flush=True)
