# SPDX-License-Identifier: MIT
"""Native GStreamer Gst.DeviceMonitor audio discovery and ALSA PCM hardware status."""

import os

from .. import gi_env
from .v4l2 import read_sysfs_text

_AUDIO_DEVICE_MONITOR = None


def query_alsa_capture_status(card_hint: str = "MS2109") -> dict:
    """Inspect /proc/asound/card*/pcm0c/sub0/status for real hardware audio packet flow."""
    info = {"card": None, "state": "unknown", "hw_ptr": 0, "delay": 0}
    cards_txt = read_sysfs_text("/proc/asound/cards")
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
    st = read_sysfs_text(f"/proc/asound/card{card_num}/pcm0c/sub0/status")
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


def _get_audio_device_monitor():
    """Single persistent Gst.DeviceMonitor (avoids PipeWire 1.6 libpipewire-module-metadata UAF on stop())."""
    global _AUDIO_DEVICE_MONITOR
    _, gst = gi_env.ensure_gst()
    if _AUDIO_DEVICE_MONITOR is None:
        mon = gst.DeviceMonitor()
        mon.add_filter("Audio/Source", None)
        mon.add_filter("Audio/Sink", None)
        mon.start()
        _AUDIO_DEVICE_MONITOR = mon
    return _AUDIO_DEVICE_MONITOR


def _gst_list_audio_devices(dev_class: str) -> list[dict]:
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


def list_audio_sinks() -> list[tuple[str, str]]:
    """Return list of (node_name, friendly_desc) for PipeWire/Pulse Audio/Sink devices."""
    devs = _gst_list_audio_devices("Audio/Sink")
    sinks = [(d["node"], d["desc"]) for d in devs]
    sinks.sort(key=lambda x: x[1].lower())
    return sinks


def find_audio_source(card: dict) -> str | None:
    """Find PipeWire/PulseAudio source matching capture card via native Gst.DeviceMonitor."""
    if not card:
        return None
    vid = (card.get("vid") or "").lower()
    pid = (card.get("pid") or "").lower()
    usb_sys = card.get("usb_sys") or ""
    usb_id_tail = os.path.basename(usb_sys) if usb_sys else ""
    port_suffix = "-" + usb_id_tail.split("-", 1)[1] if "-" in usb_id_tail else ""

    sources = _gst_list_audio_devices("Audio/Source")
    best = None
    for s in sources:
        node = s["node"]
        if usb_sys and s["sysfs"] and (s["sysfs"] == usb_sys or s["sysfs"].startswith(usb_sys + "/") or os.path.realpath(usb_sys) in s["sysfs"]):
            return node
        comp_match = bool(vid and pid and f"{vid}:{pid}" in s["alsa_components"])
        vp_match = bool(vid and pid and vid in s["vid"] and pid in s["pid"])
        if (comp_match or vp_match) and port_suffix and port_suffix in s["alsa_long"]:
            return node
        if comp_match or vp_match:
            best = node
        elif vid == "534d" and "MACROSILICON" in node and pid in node.lower():
            best = node
    return best
