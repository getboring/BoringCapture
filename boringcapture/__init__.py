# SPDX-License-Identifier: MIT
"""BoringCapture — Standalone GTK4/Libadwaita + GStreamer VA-API Live HDMI Hub."""

__version__ = "1.1.0"
APP_VERSION = __version__
APP_ID = "io.github.getboring.BoringCapture"

PROFILES = {
    "neutral": {"brightness": 0, "contrast": 128, "saturation": 128, "hue": 0},
    "pro":     {"brightness": -17, "contrast": 148, "saturation": 146, "hue": 0},
    "stock":   {"brightness": -11, "contrast": 148, "saturation": 180, "hue": 0},
}

MODES = {
    "1080p30": (1920, 1080, 30, "MJPG"),
    "720p60":  (1280, 720, 60, "MJPG"),
}

# Known MS2109 fixed-size RGB(7,7,7) no-signal MJPEG frame sizes (bytes)
NO_SIGNAL_SIZES = {41109, 18609}

MACRO_VIDS = {"534d", "345f"}

REPLAY_MAX_SECONDS = 30.0
REPLAY_MAX_BYTES = 120 * 1024 * 1024  # 120 MiB hard ceiling
