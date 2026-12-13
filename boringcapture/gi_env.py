# SPDX-License-Identifier: MIT
"""Lazy GObject Introspection (GI) loader and display environment setup.

This is the ONLY module in BoringCapture permitted to import `gi`.
All other modules access Gst/GLib/Gtk/Adw/Gdk/Gio lazily through this module
so CLI fast-paths (--version, --help, --stop, --calibrate-only, --doctor)
never trigger GTK4 or xdg-desktop-portal initialization.
"""

import os
import sys

Adw = Gdk = Gio = GLib = Gst = Gtk = None

DEPENDENCY_HELP = """\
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


def apply_display_env_defaults() -> None:
    """Configure Wayland/X11 defaults safely without breaking X11-only sessions.

    Called explicitly by cli.py before initializing GUI libraries (never at import time).
    """
    xdg_rt = os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    if not os.environ.get("WAYLAND_DISPLAY") and os.path.exists(os.path.join(xdg_rt, "wayland-0")):
        os.environ["WAYLAND_DISPLAY"] = "wayland-0"
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        os.environ["DISPLAY"] = ":0"
    # Prevent 25-120s cold-login hangs if xdg-desktop-portal is slow/unresponsive
    os.environ.setdefault("GTK_USE_PORTAL", "0")
    os.environ.setdefault("ADW_DISABLE_PORTAL", "1")


def ensure_gst():
    """Lazily initialize GStreamer + GLib (100% GTK/Adw-free for headless & CLI)."""
    global GLib, Gst
    if Gst is not None:
        return GLib, Gst
    try:
        import gi
        gi.require_version("Gst", "1.0")
        gi.require_version("GLib", "2.0")
        from gi.repository import GLib as _GLib, Gst as _Gst
    except (ImportError, ValueError) as exc:
        print(f"{DEPENDENCY_HELP}\nDetails: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
    GLib, Gst = _GLib, _Gst
    if not Gst.is_initialized():
        Gst.init(None)
    return GLib, Gst


def ensure_gui_libs():
    """Lazily initialize GTK4, Libadwaita, GDK4, GIO, GLib, and GStreamer."""
    global Adw, Gdk, Gio, GLib, Gst, Gtk
    if Gtk is not None:
        return Adw, Gdk, Gio, GLib, Gst, Gtk
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Gst", "1.0")
        gi.require_version("GLib", "2.0")
        gi.require_version("Gio", "2.0")
        from gi.repository import (
            Adw as _Adw,
            Gdk as _Gdk,
            Gio as _Gio,
            GLib as _GLib,
            Gst as _Gst,
            Gtk as _Gtk,
        )
    except (ImportError, ValueError) as exc:
        print(f"{DEPENDENCY_HELP}\nDetails: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
    Adw, Gdk, Gio, GLib, Gst, Gtk = _Adw, _Gdk, _Gio, _GLib, _Gst, _Gtk
    if not Gst.is_initialized():
        Gst.init(None)
    return Adw, Gdk, Gio, GLib, Gst, Gtk
