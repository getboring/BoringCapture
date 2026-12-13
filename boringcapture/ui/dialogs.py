# SPDX-License-Identifier: MIT
"""Native Libadwaita shortcuts & about dialog (no deprecated Gtk.ShortcutsWindow)."""

from .. import APP_VERSION, gi_env
from ..desktop import launch_uri_native


def show_shortcuts_dialog(parent_window) -> None:
    """Present the native Libadwaita Keyboard Shortcuts & About dialog."""
    adw, _gdk, _gio, _glib, _gst, gtk = gi_env.ensure_gui_libs()
    shortcuts = [
        ("V", "Toggle Live HDMI Hub (PipeWire Virtual Cam + Mic)"),
        ("C", "Instant Replay — save last 30 seconds to MP4/MKV"),
        ("R", "Start / stop GPL-free H.264/VP8 + Opus recording"),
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
    box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=10)
    box.set_margin_top(16)
    box.set_margin_bottom(16)
    box.set_margin_start(18)
    box.set_margin_end(18)

    hdr = gtk.Label(label=f"BoringCapture v{APP_VERSION}", xalign=0)
    hdr.add_css_class("title-2")
    box.append(hdr)

    sub = gtk.Label(
        label="Standalone Linux HDMI Capture Viewer & Zero-Sudo PipeWire Hub · MIT License",
        xalign=0,
    )
    sub.add_css_class("dim-label")
    sub.set_wrap(True)
    box.append(sub)

    grid = gtk.Grid(row_spacing=6, column_spacing=16)
    grid.set_margin_top(6)
    for row_idx, (key_txt, desc_txt) in enumerate(shortcuts):
        kl = gtk.Label(label=key_txt, xalign=0)
        kl.add_css_class("status-pill")
        dl = gtk.Label(label=desc_txt, xalign=0)
        dl.set_hexpand(True)
        grid.attach(kl, 0, row_idx, 1, 1)
        grid.attach(dl, 1, row_idx, 1, 1)
    box.append(grid)

    footer = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=8)
    footer.set_margin_top(10)
    btn_gh = gtk.Button(label="GitHub Repository")
    btn_gh.connect("clicked", lambda *_: launch_uri_native("https://github.com/getboring/BoringCapture"))
    footer.append(btn_gh)
    box.append(footer)

    if hasattr(adw, "Dialog"):
        dlg = adw.Dialog(title="Shortcuts & About", content_width=480)
        tb = adw.ToolbarView()
        tb.add_top_bar(adw.HeaderBar())
        tb.set_content(box)
        dlg.set_child(tb)
        dlg.present(parent_window)
    else:
        win = adw.Window(
            transient_for=parent_window,
            modal=True,
            title="Shortcuts & About",
            default_width=480,
        )
        win.set_content(box)
        win.present()
