# SPDX-License-Identifier: MIT
"""CLI argument parsing, standalone --doctor [--json] diagnostics, and entrypoint."""

import argparse
import json
import signal
import sys

from . import APP_VERSION, MODES, PROFILES, config, gi_env
from .desktop import notify_desktop
from .hal.adb import detect_adb_device
from .hal.audio import find_audio_source, list_audio_sinks, query_alsa_capture_status
from .hal.hid_ms2109 import probe_ms2109_hidraw
from .hal.v4l2 import (
    discover_capture_cards,
    enumerate_v4l2_modes,
    find_device_holder,
    find_v4l2loopback_device,
    set_procamp,
)
from .recovery import stop_existing_instances

DOCTOR_PLUGINS = (
    "vajpegdec",
    "vapostproc",
    "vah264enc",
    "openh264enc",
    "vp8enc",
    "opusenc",
    "jpegenc",
    "mp4mux",
    "matroskamux",
    "gtk4paintablesink",
    "pipewiresink",
    "zbar",
    "deinterlace",
    "audiochebband",
    "videoflip",
    "valve",
)


def parse_args(argv: list[str] | None = None):
    ap = argparse.ArgumentParser(
        prog="boringcapture",
        description=f"BoringCapture v{APP_VERSION} — Standalone GTK4 + VA-API Live HDMI Hub",
    )
    ap.add_argument("--version", action="version", version=f"BoringCapture {APP_VERSION}")
    ap.add_argument("--mode", choices=list(MODES.keys()), default=None)
    ap.add_argument("--profile", choices=list(PROFILES.keys()), default=None)
    ap.add_argument("--audio", dest="audio", action="store_true", default=None)
    ap.add_argument("--no-audio", dest="audio", action="store_false")
    ap.add_argument("--device", default=None, help="Explicit V4L2 device path (e.g. /dev/video0)")
    ap.add_argument("--cpu", action="store_true", help="Force CPU decode instead of VA-API")
    ap.add_argument("--virtual-cam", dest="vcam", action="store_true", default=None, help="Enable PipeWire Virtual Camera + Mic on launch")
    ap.add_argument("--borderless", action="store_true", default=None, help="Start in borderless Picture-in-Picture mode")
    ap.add_argument("--background-hub", dest="background_hub", action="store_true", default=None, help="Keep PipeWire Virtual Camera Hub alive when window is closed")
    ap.add_argument("--hud", action="store_true", default=None, help="Show live telemetry HUD on launch")
    ap.add_argument("--test-pattern", action="store_true", help="Run with built-in SMPTE color bars (no capture card required)")
    ap.add_argument("--codec-policy", choices=["auto", "royalty-free"], default=None, help="Recording codec policy: auto (HW/OpenH264/VP8/MJPEG + Opus) or royalty-free (VP8/MJPEG + Opus only)")
    ap.add_argument("--no-config", action="store_true", help="Ephemeral session: ignore and do not write settings.json")
    ap.add_argument("--output-dir", default=None, help="Override directory for saved screenshots and recordings")
    ap.add_argument("--log-file", default=None, help="Write diagnostic ring log to a custom file path")
    ap.add_argument("--calibrate-only", action="store_true", help="Apply ProcAmp profile and exit")
    ap.add_argument("--doctor", action="store_true", help="Print standalone hardware/PipeWire/GStreamer diagnostic report and exit")
    ap.add_argument("--json", dest="as_json", action="store_true", help="Format --doctor or --scan-qr output as JSON")
    ap.add_argument("--headless", action="store_true", help="Run display-free PipeWire Virtual Camera Hub daemon (no GTK/X11/Wayland)")
    ap.add_argument("--snapshot", default=None, metavar="FILE.png", help="Capture one PNG frame headlessly and exit (no GUI)")
    ap.add_argument("--scan-qr", action="store_true", help="Decode QR/barcodes headlessly (with --snapshot or standalone)")
    ap.add_argument("--record", default=None, metavar="FILE.{mp4,mkv}", help="Record video (+ Opus audio) headlessly and exit")
    ap.add_argument("--duration", type=float, default=5.0, help="Recording duration in seconds for headless --record (default: 5)")
    ap.add_argument("--reset-usb", default=None, metavar="DEV", help="Reset a USB capture card (/dev/bus/usb/BBB/DDD or /dev/videoX) via USBDEVFS_RESET and exit")
    ap.add_argument("--replace", action="store_true", help="Stop any running instance before launching")
    ap.add_argument("--stop", action="store_true", help="Stop any running BoringCapture instance and exit")
    return ap.parse_args(argv)


def collect_doctor_report() -> dict:
    """Gather comprehensive standalone diagnostics (zero external CLI subprocesses)."""
    _, gst = gi_env.ensure_gst()
    cards_out = []
    for c in discover_capture_cards():
        modes = enumerate_v4l2_modes(c["dev"])
        holder = find_device_holder(c["dev"]) or "free"
        src = find_audio_source(c)
        cards_out.append({
            "dev": c["dev"],
            "label": c["label"],
            "vid": c["vid"],
            "pid": c["pid"],
            "speed_mbps": c["speed"] or None,
            "usb_bottleneck": bool(c.get("usb_bottleneck", False)),
            "fingerprint": c.get("fingerprint"),
            "power_control": c["power_control"] or None,
            "runtime_status": c["runtime_status"] or None,
            "holder": holder,
            "mode_count": len(modes),
            "top_modes": modes[:5],
            "audio_source": src,
        })

    hid = probe_ms2109_hidraw()
    alsa = query_alsa_capture_status("MS2109")
    sinks = [{"node": n, "description": d} for n, d in list_audio_sinks()]
    vloop = find_v4l2loopback_device()
    adb = detect_adb_device()
    plugins = {g: bool(gst.ElementFactory.find(g)) for g in DOCTOR_PLUGINS}

    return {
        "version": APP_VERSION,
        "cards": cards_out,
        "ms2109_hid": hid,
        "alsa_ms2109": alsa,
        "audio_sinks": sinks,
        "v4l2loopback": vloop,
        "adb_device": {"serial": adb[0], "model": adb[1]} if adb else None,
        "gst_plugins": plugins,
    }


def run_doctor(as_json: bool = False) -> int:
    """Print standalone hardware/PipeWire/GStreamer diagnostics as text or JSON."""
    report = collect_doctor_report()
    if as_json:
        print(json.dumps(report, indent=2), flush=True)
        return 0

    print(f"=== BoringCapture v{report['version']} Doctor (Standalone) ===")
    cards = report["cards"]
    print(f"Capture cards found: {len(cards)}")
    for c in cards:
        top_modes = ", ".join(f"{m['w']}x{m['h']}@{m['fps']}({m['fmt']})" for m in c["top_modes"])
        bn_warn = " [USB 2.0 bottleneck: use USB 3.0 port]" if c.get("usb_bottleneck") else ""
        print(
            f"  - {c['dev']}: {c['label']} | USB {c['speed_mbps'] or '?'} Mbps{bn_warn} | "
            f"power={c['power_control'] or '?'}/{c['runtime_status'] or '?'} | holder={c['holder']}"
        )
        print(f"    Top modes ({c['mode_count']} total): {top_modes}")
        print(f"    Matched Audio/Source (GstDeviceMonitor): {c['audio_source'] or 'NOT FOUND'}")

    hid = report["ms2109_hid"]
    print(
        f"MS2109 HID (/dev/hidraw): found={hid['found']} dev={hid['dev']} "
        f"chip_id={hid['chip_id']} ok={hid['ok']} err={hid['error']}"
    )

    alsa = report["alsa_ms2109"]
    print(f"ALSA MS2109 PCM: card={alsa['card']} state={alsa['state']} hw_ptr={alsa['hw_ptr']} delay={alsa['delay']}")

    sinks = report["audio_sinks"]
    print(f"Audio/Sinks ({len(sinks)}):")
    for s in sinks:
        print(f"  - {s['description']} [{s['node']}]")

    print(f"v4l2loopback device: {report['v4l2loopback'] or 'not loaded (PipeWire Virtual Camera works without it)'}")
    adb = report["adb_device"]
    print(f"Optional ADB device: {adb['model'] + ' (' + adb['serial'] + ')' if adb else 'none'}")

    gst_status = [f"{g}={'OK' if ok else 'NO'}" for g, ok in report["gst_plugins"].items()]
    print("GStreamer plugins (in-process):", " ".join(gst_status))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    if args.no_config:
        config.set_ephemeral_mode(True)
    if args.output_dir:
        config.set_output_dir(args.output_dir)
    if args.log_file:
        config.set_log_file(args.log_file)

    if args.doctor:
        return run_doctor(as_json=args.as_json)

    if args.reset_usb:
        from .hal.usb_reset import get_usb_dev_path, reset_usb_device_direct

        target = args.reset_usb
        if target.startswith("/dev/video"):
            cards = [c for c in discover_capture_cards() if c["dev"] == target]
            target = get_usb_dev_path(cards[0]) if cards else ""
        ok, msg = reset_usb_device_direct(target)
        print(f"[boringcapture] {msg}", flush=True)
        return 0 if ok else 1

    if args.snapshot or (args.scan_qr and not args.headless):
        import os
        from .headless import grab_frame_bgra
        from .media.snapshot import encode_bgra_to_png_native, scan_qr_from_bgra

        try:
            raw, w, h = grab_frame_bgra(
                device=args.device,
                mode=args.mode or "1080p30",
                test_pattern=bool(args.test_pattern),
                profile=args.profile,
            )
            out_info = {"width": w, "height": h}
            if args.snapshot:
                snap_dir = os.path.dirname(os.path.abspath(args.snapshot))
                if snap_dir:
                    os.makedirs(snap_dir, exist_ok=True)
                png = encode_bgra_to_png_native(raw, w, h)
                with open(args.snapshot, "wb") as f:
                    f.write(png)
                out_info["snapshot"] = args.snapshot
                out_info["bytes"] = len(png)
            if args.scan_qr:
                out_info["codes"] = [{"type": t, "symbol": s} for t, s in scan_qr_from_bgra(raw, w, h)]
        except Exception as exc:
            if args.as_json:
                print(json.dumps({"error": str(exc)}), file=sys.stderr, flush=True)
            else:
                print(f"[boringcapture] Error: {exc}", file=sys.stderr, flush=True)
            return 1
        if args.as_json:
            print(json.dumps(out_info, indent=2), flush=True)
        else:
            print(f"[boringcapture] {out_info}", flush=True)
        return 0

    if args.record:
        from .headless import record_headless

        try:
            res = record_headless(
                out_path=args.record,
                duration_s=args.duration,
                device=args.device,
                mode=args.mode or "1080p30",
                codec_policy=args.codec_policy or "auto",
                test_pattern=bool(args.test_pattern),
                include_audio=(args.audio is not False),
            )
        except Exception as exc:
            if args.as_json:
                print(json.dumps({"error": str(exc)}), file=sys.stderr, flush=True)
            else:
                print(f"[boringcapture] Error: {exc}", file=sys.stderr, flush=True)
            return 1
        print(json.dumps(res) if args.as_json else f"[boringcapture] Recorded {res}", flush=True)
        return 0

    if args.headless:
        from .headless import run_headless_hub

        try:
            return run_headless_hub(
                device=args.device,
                mode=args.mode or "1080p30",
                virtual_cam=(args.vcam is not False),
                test_pattern=bool(args.test_pattern),
            )
        except Exception as exc:
            print(f"[boringcapture] Error: {exc}", file=sys.stderr, flush=True)
            return 1

    if args.stop:
        n = stop_existing_instances()
        msg = f"Stopped {n} BoringCapture instance(s)." if n else "BoringCapture is not running."
        print(f"[boringcapture] {msg}", flush=True)
        notify_desktop("BoringCapture", msg)
        return 0

    if args.calibrate_only:
        cards = discover_capture_cards()
        dev = args.device or (cards[0]["dev"] if cards else None)
        if not dev:
            print("[boringcapture] No capture card detected.", flush=True)
            notify_desktop("BoringCapture", "No HDMI capture card detected.")
            return 1
        pname = args.profile or "neutral"
        rb = set_procamp(dev, PROFILES[pname])
        print(f"[boringcapture] Calibrated {dev} -> {pname}: {rb}", flush=True)
        notify_desktop("BoringCapture", f"Applied {pname} color profile ({rb}).")
        return 0

    if args.replace:
        stop_existing_instances()

    gi_env.apply_display_env_defaults()
    _, _, _, glib, _, _ = gi_env.ensure_gui_libs()
    from .ui.window import create_app

    app = create_app(args)

    def _sigterm(*_a):
        def _clean_exit():
            if app.win is not None:
                app.win.shutdown_clean()
                app.win.close()
            app.quit()
            return False
        glib.idle_add(_clean_exit)

    signal.signal(signal.SIGINT, _sigterm)
    signal.signal(signal.SIGTERM, _sigterm)

    return app.run([])
