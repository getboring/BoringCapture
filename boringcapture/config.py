# SPDX-License-Identifier: MIT
"""XDG-compliant versioned settings (schema v2), ephemeral --no-config, and ring logger."""

import datetime
import json
import os
import shutil

from . import PROFILES

SCHEMA_VERSION = 2
MAX_LOG_BYTES = 256 * 1024  # 256 KiB rotating ring log ceiling

_EPHEMERAL_MODE = False
_OUTPUT_DIR_OVERRIDE = None
_LOG_FILE_OVERRIDE = None


def set_ephemeral_mode(enabled: bool) -> None:
    """When enabled (--no-config), load defaults in memory and never write settings to disk."""
    global _EPHEMERAL_MODE
    _EPHEMERAL_MODE = bool(enabled)


def is_ephemeral_mode() -> bool:
    return _EPHEMERAL_MODE


def set_output_dir(path: str | None) -> None:
    global _OUTPUT_DIR_OVERRIDE
    _OUTPUT_DIR_OVERRIDE = os.path.abspath(os.path.expanduser(path)) if path else None


def set_log_file(path: str | None) -> None:
    global _LOG_FILE_OVERRIDE
    _LOG_FILE_OVERRIDE = os.path.abspath(os.path.expanduser(path)) if path else None


def get_config_dir() -> str:
    override = os.environ.get("BORINGCAPTURE_CONFIG_DIR")
    if override:
        return os.path.expanduser(override)
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(xdg_cfg, "boringcapture")


def get_config_path() -> str:
    return os.path.join(get_config_dir(), "settings.json")


def get_legacy_config_path() -> str:
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(xdg_cfg, "hdmi-capture", "settings.json")


def get_state_dir() -> str:
    xdg_state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(xdg_state, "boringcapture")


def get_log_path() -> str:
    if _LOG_FILE_OVERRIDE:
        return _LOG_FILE_OVERRIDE
    return os.path.join(get_state_dir(), "boringcapture.log")


def get_screenshot_dir() -> str:
    if _OUTPUT_DIR_OVERRIDE:
        return _OUTPUT_DIR_OVERRIDE
    return os.path.expanduser("~/Pictures/BoringCapture")


def get_record_dir() -> str:
    if _OUTPUT_DIR_OVERRIDE:
        return _OUTPUT_DIR_OVERRIDE
    return os.path.expanduser("~/Videos/BoringCapture")


# Module-level compatibility aliases for callers expecting default paths
SCREENSHOT_DIR = os.path.expanduser("~/Pictures/BoringCapture")
RECORD_DIR = os.path.expanduser("~/Videos/BoringCapture")


def default_settings() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "1080p30",
        "custom_mode": None,
        "preferred_device": None,
        "profile": "neutral",
        "procamp": dict(PROFILES["neutral"]),
        "audio_enabled": True,
        "muted": False,
        "volume": 1.0,
        "audio_delay_ms": 40,
        "audio_output_sink": "",
        "anti_hum": False,
        "vcam_enabled": False,
        "eco_mode": True,
        "replay_enabled": True,
        "codec_policy": "auto",
        "aspect_mode": "contain",
        "rotation": 0,
        "deinterlace": False,
        "show_hud": False,
        "borderless": False,
        "background_hub": False,
        "window_w": 1280,
        "window_h": 768,
        "adb_quick_app": "",
        "device_profiles": {},
    }


DEVICE_PROFILE_KEYS = ("mode", "custom_mode", "profile", "procamp", "audio_delay_ms", "deinterlace", "rotation")


def get_card_fingerprint(card: dict | None) -> str | None:
    if not card or card.get("dev") == "test-pattern":
        return None
    fp = card.get("fingerprint")
    if fp:
        return str(fp)
    vid = (card.get("vid") or "").lower()
    pid = (card.get("pid") or "").lower()
    if vid and pid:
        return f"{vid}:{pid}:{card.get('serial') or card.get('usb_port') or card.get('dev')}"
    return str(card.get("name") or card.get("dev") or "") or None


def apply_device_profile(cfg: dict, card: dict | None) -> bool:
    """Apply saved per-card profile onto cfg if one exists; returns True if applied."""
    fp = get_card_fingerprint(card)
    if not fp:
        return False
    profiles = cfg.get("device_profiles")
    if not isinstance(profiles, dict) or fp not in profiles:
        return False
    prof = profiles[fp]
    if not isinstance(prof, dict):
        return False
    for k in DEVICE_PROFILE_KEYS:
        if k in prof:
            cfg[k] = dict(prof[k]) if isinstance(prof[k], dict) else prof[k]
    return True


def save_device_profile(cfg: dict, card: dict | None) -> None:
    """Persist current card-specific settings under cfg['device_profiles'][fingerprint]."""
    fp = get_card_fingerprint(card)
    if not fp:
        return
    profiles = cfg.get("device_profiles")
    if not isinstance(profiles, dict):
        profiles = {}
        cfg["device_profiles"] = profiles
    profiles[fp] = {
        k: (dict(cfg[k]) if isinstance(cfg.get(k), dict) else cfg.get(k))
        for k in DEVICE_PROFILE_KEYS
    }


def load_settings() -> dict:
    defaults = default_settings()
    if _EPHEMERAL_MODE:
        return defaults
    cfg_path = get_config_path()
    legacy_path = get_legacy_config_path()
    cfg_src = cfg_path if os.path.exists(cfg_path) else (legacy_path if os.path.exists(legacy_path) else None)
    if not cfg_src:
        return defaults
    try:
        with open(cfg_src, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            old_ver = int(data.get("schema_version", 1))
            if old_ver < SCHEMA_VERSION and cfg_src == cfg_path:
                bak_path = cfg_path + ".v1.bak"
                if not os.path.exists(bak_path):
                    try:
                        shutil.copy2(cfg_path, bak_path)
                    except OSError:
                        pass
            # Preserve unknown future keys while filling any new defaults
            merged = dict(defaults)
            merged.update(data)
            merged["schema_version"] = max(SCHEMA_VERSION, old_ver)
            if not isinstance(merged.get("procamp"), dict):
                merged["procamp"] = dict(PROFILES["neutral"])
            return merged
    except Exception:
        pass
    return defaults


def save_settings(cfg: dict) -> None:
    if _EPHEMERAL_MODE:
        return
    try:
        cfg_path = get_config_path()
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        out = dict(cfg)
        out["schema_version"] = max(SCHEMA_VERSION, int(out.get("schema_version", SCHEMA_VERSION)))
        tmp = cfg_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        os.replace(tmp, cfg_path)
    except Exception:
        pass


def log_event(message: str, also_print: bool = True) -> None:
    """Write a timestamped line to stdout (optional) and the bounded XDG ring log."""
    if also_print:
        print(f"[boringcapture] {message}", flush=True)
    if _EPHEMERAL_MODE and not _LOG_FILE_OVERRIDE:
        return
    try:
        lp = get_log_path()
        os.makedirs(os.path.dirname(lp), exist_ok=True)
        if os.path.exists(lp) and os.path.getsize(lp) > MAX_LOG_BYTES:
            with open(lp, "rb") as rf:
                rf.seek(-MAX_LOG_BYTES // 2, os.SEEK_END)
                tail = rf.read()
            nl = tail.find(b"\n")
            if nl != -1:
                tail = tail[nl + 1:]
            with open(lp, "wb") as wf:
                wf.write(tail)
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(lp, "a", encoding="utf-8") as f:
            f.write(f"{ts} {message}\n")
    except OSError:
        pass
