# SPDX-License-Identifier: MIT
"""Hardware Abstraction Layer (HAL) for V4L2, MS2109 HID, PipeWire/ALSA audio, and optional ADB."""

from .adb import detect_adb_device, send_adb_async
from .audio import find_audio_source, list_audio_sinks, query_alsa_capture_status
from .hid_ms2109 import probe_ms2109_hidraw
from .usb_reset import (
    USBDEVFS_RESET,
    enable_v4l2loopback_via_pkexec,
    get_usb_dev_path,
    is_capture_card_usb_path,
    is_v4l2loopback_installed,
    reset_usb_capture_card,
    reset_usb_device_direct,
)
from .v4l2 import (
    CTRL_IDS,
    discover_capture_cards,
    enumerate_v4l2_modes,
    find_device_holder,
    find_v4l2loopback_device,
    query_procamp_ranges,
    set_procamp,
)

__all__ = [
    "CTRL_IDS",
    "detect_adb_device",
    "discover_capture_cards",
    "enumerate_v4l2_modes",
    "find_audio_source",
    "find_device_holder",
    "find_v4l2loopback_device",
    "list_audio_sinks",
    "probe_ms2109_hidraw",
    "query_alsa_capture_status",
    "query_procamp_ranges",
    "send_adb_async",
    "set_procamp",
]
