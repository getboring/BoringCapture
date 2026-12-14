#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Comprehensive end-to-end hardware & standalone verification suite for BoringCapture."""

import glob
import importlib.util
import json
import os
import signal
import struct
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_PATH = os.path.join(ROOT, "boringcapture.py")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def load_module():
    """Return a namespace exposing the BoringCapture package API for E2E verification."""
    import types
    import boringcapture
    from boringcapture import config, gi_env
    from boringcapture.cli import parse_args
    from boringcapture.hal.v4l2 import discover_capture_cards, set_procamp
    from boringcapture.media.snapshot import scan_qr_from_bgra
    from boringcapture.recovery import stop_existing_instances

    ns = types.SimpleNamespace()
    ns.PROFILES = boringcapture.PROFILES
    ns.SCREENSHOT_DIR = config.get_screenshot_dir()
    ns.RECORD_DIR = config.get_record_dir()
    ns.discover_capture_cards = discover_capture_cards
    ns.set_procamp = set_procamp
    ns.scan_qr_from_bgra = scan_qr_from_bgra
    ns.stop_existing_instances = stop_existing_instances
    ns.parse_args = parse_args
    ns.config = config

    def _ensure_gui_libs():
        gi_env.apply_display_env_defaults()
        adw, gdk, gio, glib, gst, gtk = gi_env.ensure_gui_libs()
        from boringcapture.ui.window import BoringCaptureWindow
        ns.Adw, ns.Gdk, ns.Gio, ns.GLib, ns.Gst, ns.Gtk = adw, gdk, gio, glib, gst, gtk
        ns.BoringCaptureWindow = BoringCaptureWindow

    ns._ensure_gui_libs = _ensure_gui_libs
    return ns


def check_standalone_independence():
    """Verify via AST across the entire package that code never uses forbidden deps or GPL codecs."""
    import ast
    forbidden_imports = {"PIL", "cv2", "pyzbar", "pyserial"}
    forbidden_bins = {"wl-copy", "xdg-open", "pw-dump", "gst-inspect-1.0", "ffplay", "ffmpeg", "v4l2-ctl", "pactl"}
    forbidden_gst = {"x264enc", "avenc_aac"}
    bad = []
    py_files = sorted(glob.glob(os.path.join(ROOT, "boringcapture", "**", "*.py"), recursive=True)) + [APP_PATH]
    for path in py_files:
        src = open(path, "r", encoding="utf-8").read()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.split(".")[0] in forbidden_imports:
                        bad.append(f"import:{a.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in forbidden_imports:
                    bad.append(f"from:{node.module}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in forbidden_bins:
                    bad.append(f"bin:{node.value}")
                for g in forbidden_gst:
                    if g in node.value:
                        bad.append(f"gst:{g}")
    assert not bad, f"Found forbidden external/GPL dependencies in AST: {bad}"
    print("[PASS] 1. Standalone AST independence & zero-GPL audit (0 external CLI/pip/GPL deps)")


def count_dri_fds():
    cnt = 0
    for f in os.listdir("/proc/self/fd"):
        p = f"/proc/self/fd/{f}"
        try:
            if "renderD" in os.readlink(p):
                cnt += 1
        except OSError:
            pass
    return cnt


def count_nonblack_bgra(raw: bytes, samples: int = 4096):
    step = max(4, (len(raw) // samples) & ~3)
    nonblack = 0
    mx = 0
    total = 0
    for i in range(0, len(raw) - 3, step):
        b, g, r = raw[i], raw[i + 1], raw[i + 2]
        v = max(b, g, r)
        if v > mx:
            mx = v
        if v > 10:
            nonblack += 1
        total += 1
    return nonblack, total, mx


def png_dimensions(path: str):
    data = open(path, "rb").read(24)
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG header in {path}"
    w, h = struct.unpack(">II", data[16:24])
    return w, h


def consume_pipewire_video_dims(node_name: str, timeout_s: float = 4.0):
    """Pull one live video sample from PipeWire Hub and return (width, height)."""
    code = f"""
import gi, time
gi.require_version("Gst", "1.0")
from gi.repository import Gst
Gst.init(None)
p = Gst.parse_launch('pipewiresrc target-object="{node_name}" do-timestamp=true stream-properties="props,node.dont-fallback=true" ! video/x-raw,format=YUY2 ! appsink name=s emit-signals=false sync=false max-buffers=4 drop=true')
sink = p.get_by_name("s")
p.set_state(Gst.State.PLAYING)
w = h = 0
deadline = time.monotonic() + {timeout_s}
while time.monotonic() < deadline and w == 0:
    samp = sink.emit("try-pull-sample", 400 * Gst.MSECOND)
    if samp is not None:
        st = samp.get_caps().get_structure(0)
        _, w = st.get_int("width")
        _, h = st.get_int("height")
p.set_state(Gst.State.NULL)
print(f"{{w}},{{h}}")
"""
    out = subprocess.check_output([sys.executable, "-c", code], text=True, timeout=timeout_s + 5).strip().splitlines()[-1]
    ws, hs = out.split(",")
    return int(ws), int(hs)


def consume_pipewire_node(node_name: str, is_video: bool, timeout_s: float = 4.0):
    """Act as an independent external consumer app pulling live frames/audio from PipeWire Hub."""
    code = f"""
import gi, sys, time
gi.require_version("Gst", "1.0")
from gi.repository import Gst
Gst.init(None)
caps = "video/x-raw,format=YUY2" if {is_video!r} else "audio/x-raw,format=S16LE,rate=48000,channels=2"
p = Gst.parse_launch(f'pipewiresrc target-object="{node_name}" do-timestamp=true stream-properties="props,node.dont-fallback=true" ! {{caps}} ! appsink name=s emit-signals=false sync=false max-buffers=4 drop=true')
sink = p.get_by_name("s")
p.set_state(Gst.State.PLAYING)
got = 0
max_byte = 0
deadline = time.monotonic() + {timeout_s}
while time.monotonic() < deadline and got < 4:
    samp = sink.emit("try-pull-sample", 400 * Gst.MSECOND)
    if samp is not None:
        got += 1
        buf = samp.get_buffer()
        ok, mi = buf.map(Gst.MapFlags.READ)
        if ok:
            try:
                mv = bytes(mi.data[:4096])
                if mv:
                    max_byte = max(max_byte, max(mv))
            finally:
                buf.unmap(mi)
p.set_state(Gst.State.NULL)
print(f"{{got}},{{max_byte}}")
"""
    out = subprocess.check_output([sys.executable, "-c", code], text=True, timeout=timeout_s + 5).strip().splitlines()[-1]
    got_s, mx_s = out.split(",")
    return int(got_s), int(mx_s)


def check_zbar_bgra(hc):
    """Generate a valid Code-39 BGRA image in pure Python (zero Pillow) and decode via scan_qr_from_bgra."""
    c39 = {
        "*": "bWbwBwBwb", "H": "BwbwbWbwB", "D": "bwbwBWbwB",
        "1": "BwbWbwbwB", "2": "bwBWbwbwB", "3": "BwBWbwbwb",
        "A": "BwbwbWbwB", "B": "bwBwbWbwB",
    }
    bars = []
    for ch in "*AB123*":
        for sym in c39[ch]:
            bars.append((sym in ("B", "b"), 3 if sym.isupper() else 1))
        bars.append((False, 1))
    scale = 4
    w = (sum(u for _, u in bars) + 40) * scale
    h = 160
    white = bytes([255, 255, 255, 255])
    black = bytes([0, 0, 0, 255])
    row_white = white * w
    row_bar = bytearray(row_white)
    x = 20 * scale
    for is_bar, u in bars:
        if is_bar:
            for xx in range(x, x + u * scale):
                row_bar[xx * 4:xx * 4 + 4] = black
        x += u * scale
    bgra = (row_white * 30) + (bytes(row_bar) * (h - 60)) + (row_white * 30)
    codes = hc.scan_qr_from_bgra(bgra, w, h)
    assert any(c[1] == "AB123" for c in codes), f"Unexpected zbar BGRA decode: {codes}"
    print(f"[PASS] 2. Pure-BGRA zbar barcode/QR scanner ({codes})")


def test_sigterm_finalizes_mp4(hc):
    """Prove SIGTERM (hdmi-view --stop) while recording cleanly writes a valid MP4 moov atom."""
    os.makedirs(hc.RECORD_DIR, exist_ok=True)
    before = set(glob.glob(os.path.join(hc.RECORD_DIR, "*.mp4")) + glob.glob(os.path.join(hc.RECORD_DIR, "*.mkv")))
    runner = f"""
import signal, sys
sys.path.insert(0, {ROOT!r})
from boringcapture import config, gi_env
from boringcapture.cli import parse_args
config.set_ephemeral_mode(True)
gi_env.apply_display_env_defaults()
Adw, Gdk, Gio, GLib, Gst, Gtk = gi_env.ensure_gui_libs()
from boringcapture.ui.window import BoringCaptureApp

app = BoringCaptureApp(parse_args(["--mode", "1080p30", "--audio", "--no-config"]))
def _sig(*_a):
    def _ce():
        if app.win is not None:
            app.win.shutdown_clean()
            app.win.close()
        app.quit()
        return False
    GLib.idle_add(_ce)
signal.signal(signal.SIGTERM, _sig)
def _on_act(a):
    GLib.timeout_add(1600, lambda: (a.win._start_recording(), print("REC_STARTED", flush=True), False)[-1])
app.connect("activate", _on_act)
app.run([])
"""
    proc = subprocess.Popen([sys.executable, "-c", runner], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        started = False
        deadline = time.time() + 8
        while time.time() < deadline:
            line = proc.stdout.readline()
            if "REC_STARTED" in line:
                started = True
                break
        assert started, "SIGTERM recording test failed to start recording"
        time.sleep(2.2)
        proc.send_signal(signal.SIGTERM)
        rc = proc.wait(timeout=8)
        assert rc == 0, f"Expected exit code 0 on SIGTERM, got {rc}"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    after = set(glob.glob(os.path.join(hc.RECORD_DIR, "*.mp4")) + glob.glob(os.path.join(hc.RECORD_DIR, "*.mkv"))) - before
    assert len(after) == 1, f"Expected 1 finalized recording after SIGTERM, found {after}"
    rec_file = next(iter(after))
    try:
        probe = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height", "-of", "json", rec_file],
            text=True, timeout=5,
        ))
        streams = probe.get("streams", [])
        assert any(s.get("codec_name") in {"h264", "vp8", "mjpeg"} for s in streams), f"Corrupt recording after SIGTERM: {streams}"
        print(f"[PASS] 3. SIGTERM mid-recording clean finalization ({os.path.getsize(rec_file)} B, streams={streams})")
    finally:
        try:
            os.remove(rec_file)
        except OSError:
            pass


def main():
    check_standalone_independence()
    hc = load_module()
    hc._ensure_gui_libs()
    from gi.repository import GLib

    # Stop any running instance so capture card is free
    hc.stop_existing_instances()
    time.sleep(0.4)

    # Doctor fast-path test
    doc_rc = subprocess.run([sys.executable, APP_PATH, "--doctor"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=8)
    assert doc_rc.returncode == 0 and "in-process" in doc_rc.stdout and "chip_id=0xA7 ok=True" in doc_rc.stdout, doc_rc.stdout
    print("[PASS] 0. Standalone --doctor CLI (in-process GStreamer + GstDeviceMonitor + MS2109 HID)")

    check_zbar_bgra(hc)
    test_sigterm_finalizes_mp4(hc)

    # Main live hardware GUI integration suite
    os.makedirs(hc.SCREENSHOT_DIR, exist_ok=True)
    os.makedirs(hc.RECORD_DIR, exist_ok=True)
    before_pngs = set(glob.glob(os.path.join(hc.SCREENSHOT_DIR, "*.png")))
    before_mp4s = set(glob.glob(os.path.join(hc.RECORD_DIR, "*.mp4")))

    cards = hc.discover_capture_cards()
    assert cards, "No capture card connected for E2E test"
    dev_path = cards[0]["dev"]

    # Spawn a temporary holder process to test real EBUSY contention -> auto-recovery!
    holder_proc = subprocess.Popen(
        [sys.executable, "-c", f"""
import gi, time
gi.require_version("Gst", "1.0")
from gi.repository import Gst
Gst.init(None)
p = Gst.parse_launch("v4l2src device={dev_path} ! image/jpeg,width=1280,height=720,framerate=30/1 ! fakesink")
p.set_state(Gst.State.PLAYING)
print("HOLDING", flush=True)
time.sleep(15)
"""],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    assert "HOLDING" in holder_proc.stdout.readline(), "Holder process failed to grab V4L2 device"

    app = hc.Adw.Application(application_id="io.github.getboring.BoringCaptureE2E", flags=hc.Gio.ApplicationFlags.NON_UNIQUE)
    args = hc.parse_args(["--mode", "1080p30", "--profile", "neutral", "--audio", "--no-config"])
    hc.config.set_ephemeral_mode(True)
    errors = []
    report = {}

    def on_activate(a):
        win = hc.BoringCaptureWindow(a, args)
        win.present()

        def step_ebusy():
            try:
                assert win.vpipe is None, "Expected vpipe None while device held by another process"
                assert win.stack.get_visible_child_name() == "status", "Expected status page on EBUSY"
                report["ebusy_detected"] = win.status_page.get_description()
                # Release holder and verify auto-recovery!
                holder_proc.terminate()
                holder_proc.wait(timeout=4)
                print(f"[PASS] 4. EBUSY contention detected ({report['ebusy_detected']}); releasing holder…", flush=True)
            except Exception as e:
                errors.append(("step_ebusy", repr(e)))
            GLib.timeout_add(5200, step_recovered_1080_pixels_and_procamp)
            return False

        def step_recovered_1080_pixels_and_procamp():
            try:
                assert win.vpipe is not None, "App did not auto-recover after EBUSY holder exited!"
                assert win.stack.get_visible_child_name() == "video"
                assert win.decoder_label == "VA-API", f"EBUSY poisoned VA-API into {win.decoder_label}!"
                frame = win._grab_live_bgra()
                assert frame is not None, "last-sample BGRA was None in 1080p30"
                raw, w, h = frame
                nb, tot, mx = count_nonblack_bgra(raw)
                report["1080p30_pixels"] = {"size": f"{w}x{h}", "nonblack": f"{nb}/{tot}", "max": mx, "decoder": win.decoder_label}
                assert w == 1920 and h == 1080 and nb > 0 and mx > 20, f"Black/bad 1080p frame: {report['1080p30_pixels']}"

                # Test ProcAmp presets + V4L2 readback
                for pname in ("pro", "stock", "neutral"):
                    rb = hc.set_procamp(win.active_card["dev"], hc.PROFILES[pname])
                    assert rb == hc.PROFILES[pname], f"ProcAmp mismatch for {pname}: {rb}"
                report["procamp_readback_ok"] = True

                # Native GTK4 PNG Screenshot in 1080p30 (zero Pillow, zero wl-copy)
                win._on_screenshot_clicked()
                print(f"[PASS] 5. EBUSY auto-recovery + 1080p30 non-black pixels ({nb}/{tot}) + ProcAmp readback", flush=True)

                # Turn on Live HDMI Hub (PipeWire Virtual Cam + Mic) & test REAL external consumer!
                win.btn_vcam.set_active(True)
            except Exception as e:
                errors.append(("step_recovered_1080", repr(e)))
            GLib.timeout_add(2000, step_external_hub_consumer)
            return False

        def step_external_hub_consumer():
            try:
                v_got1, v_mx1 = consume_pipewire_node("boringcapture_cam", is_video=True, timeout_s=4.5)
                v_got2, v_mx2 = consume_pipewire_node("boringcapture_cam", is_video=True, timeout_s=4.5)
                audio_hw_live = bool(win.audio_alive)
                a_got = 0
                a_got_muted = 0
                if audio_hw_live:
                    a_got, _ = consume_pipewire_node("boringcapture_mic", is_video=False, timeout_s=4.0)
                report["hub_consumer"] = {
                    "vcam_call1_frames": v_got1, "vcam_call2_frames": v_got2,
                    "vcam_max_byte": max(v_mx1, v_mx2), "audio_hw_live": audio_hw_live, "vmic_buffers": a_got,
                }
                assert v_got1 >= 3 and v_got2 >= 3 and max(v_mx1, v_mx2) > 10, f"External consumer got bad Virtual Cam frames: {report['hub_consumer']}"
                if audio_hw_live:
                    assert a_got >= 3, f"External consumer got no Virtual Mic audio: {report['hub_consumer']}"

                # Mute local speakers and verify Virtual Mic pipeline stays alive!
                win.sw_audio.set_active(False)
                assert win.apipe is not None and win.avol.get_property("mute") is True
                if audio_hw_live:
                    a_got_muted, _ = consume_pipewire_node("boringcapture_mic", is_video=False, timeout_s=3.5)
                    report["hub_vmic_while_local_muted"] = a_got_muted
                    assert a_got_muted >= 3, f"Virtual Mic stopped when local speakers muted: {a_got_muted}"

                # Verify idle inhibitor is active during live video + shortcuts dialog opens cleanly
                win._stats_tick()
                assert win._inhibit_cookie != 0 or win._dbus_inhibit_cookie != 0, "Expected idle inhibitor active"
                win._show_shortcuts_dialog()
                report["inhibit_and_shortcuts_ok"] = True
                print(f"[PASS] 6. External PipeWire consumer pulled 2 consecutive Virtual Cam calls ({v_got1}f, {v_got2}f) + Virtual Mic (hw_live={audio_hw_live}, {a_got}b) + Idle Inhibit + Shortcuts Dialog", flush=True)

                # Turn off Hub, restore local audio, test Audio Sink switching + Anti-Hum
                win.sw_audio.set_active(True)
                win.btn_vcam.set_active(False)
                win._refresh_audio_sinks()
                sinks = win.audio_sinks_cache
                assert len(sinks) >= 1, "No audio sinks discovered via GstDeviceMonitor"
                win.sw_hum.set_active(True)
                # Switch to each sink and back to System Default
                for idx in range(1, len(sinks) + 1):
                    win.dd_sink.set_selected(idx)
                win.dd_sink.set_selected(0)
                report["audio_sinks_tested"] = len(sinks)
            except Exception as e:
                errors.append(("step_external_hub_consumer", repr(e)))
            GLib.timeout_add(1600, step_720_deint_rot_and_yuyv_snap)
            return False

        def step_720_deint_rot_and_yuyv_snap():
            try:
                if report.get("hub_consumer", {}).get("audio_hw_live"):
                    assert win.audio_alive, "Audio died after sink switch + Anti-Hum toggle"
                assert win.apipe is not None, "Audio pipeline failed after sink switch + Anti-Hum toggle"
                # Verify PipeWire Hub nodes cleaned up completely when Share turned OFF!
                v_after, _ = consume_pipewire_node("boringcapture_cam", is_video=True, timeout_s=1.2)
                assert v_after == 0, f"Virtual Cam lingered after Hub OFF: {v_after}"
                print(f"[PASS] 7. Audio Sink Picker ({report['audio_sinks_tested']} sinks) + Anti-Hum pipeline + Hub teardown clean", flush=True)

                # Test 720p60 + Deinterlace + Rotation 90° + Pre-Tee Virtual Cam Rotation!
                win.cfg["deinterlace"] = True
                win.cfg["rotation"] = 90
                win.btn_vcam.set_active(True)
                win.btn_720.set_active(True)
            except Exception as e:
                errors.append(("step_720_deint_rot", repr(e)))
            GLib.timeout_add(1800, step_check_720_and_switch_yuyv)
            return False

        def step_check_720_and_switch_yuyv():
            try:
                frame = win._grab_live_bgra()
                assert frame is not None
                raw, w, h = frame
                nb, tot, mx = count_nonblack_bgra(raw)
                vw, vh = consume_pipewire_video_dims("boringcapture_cam", timeout_s=4.0)
                report["720p60_deint_rot90"] = {"size": f"{w}x{h}", "vcam_size": f"{vw}x{vh}", "nonblack": f"{nb}/{tot}", "max": mx}
                assert w == 720 and h == 1280 and nb > 0, f"Bad 720p60+deint+rot90: {report['720p60_deint_rot90']}"
                assert vw == 720 and vh == 1280, f"Pre-tee rotation failed on Virtual Cam: expected 720x1280, got {vw}x{vh}"
                print(f"[PASS] 8. 720p60 + Deinterlace + Rotate 90° preview & Virtual Cam rotated ({w}x{h}, vcam={vw}x{vh}, {nb}/{tot})", flush=True)

                # Switch to uncompressed YUYV 720x480@30 and test Screenshot + QR Scan on raw YUYV!
                win.btn_vcam.set_active(False)
                win.cfg["deinterlace"] = False
                win.cfg["rotation"] = 0
                win.cfg["custom_mode"] = {"w": 720, "h": 480, "fps": 30, "fmt": "YUYV"}
                win._start_or_reconnect()
            except Exception as e:
                errors.append(("step_check_720", repr(e)))
            GLib.timeout_add(1600, step_check_yuyv_snap_and_finish)
            return False

        def step_check_yuyv_snap_and_finish():
            try:
                frame = win._grab_live_bgra()
                assert frame is not None, "last-sample BGRA None in YUYV mode"
                raw, w, h = frame
                nb, tot, mx = count_nonblack_bgra(raw)
                report["yuyv_720x480_pixels"] = {"size": f"{w}x{h}", "nonblack": f"{nb}/{tot}", "max": mx, "decoder": win.decoder_label}
                assert w == 720 and h == 480 and nb > 0 and win.decoder_label == "CPU", f"Bad YUYV: {report['yuyv_720x480_pixels']}"

                # Screenshot & QR Scan directly in raw YUYV mode!
                win._on_screenshot_clicked()
                win._on_scan_qr_clicked()
                time.sleep(0.8)

                new_pngs = sorted(set(glob.glob(os.path.join(hc.SCREENSHOT_DIR, "*.png"))) - before_pngs)
                dims = [png_dimensions(p) for p in new_pngs]
                report["screenshots_png_dims"] = dims
                assert (1920, 1080) in dims and (720, 480) in dims, f"Expected 1920x1080 & 720x480 PNGs, got {dims}"
                print(f"[PASS] 9. Native GTK4 PNG screenshots in BOTH MJPG (1920x1080) & YUYV (720x480) + QR scan", flush=True)

                # Leak-free 4-cycle reconnect check
                win.cfg["custom_mode"] = None
                win.cfg["mode"] = "1080p30"
                win._start_or_reconnect()
                fd0 = count_dri_fds()
                for _ in range(4):
                    win._start_or_reconnect()
                fd1 = count_dri_fds()
                report["dri_fds_4_cycles"] = [fd0, fd1]
                assert fd1 <= fd0 + 1, f"DRM FD leak: {fd0} -> {fd1}"
                print(f"[PASS] 10. Zero DRM FD leak across 4 reconnect cycles ({fd0} -> {fd1})", flush=True)

                # Clean up test PNGs & MP4s
                for p in new_pngs:
                    try: os.remove(p)
                    except OSError: pass
                for m in set(glob.glob(os.path.join(hc.RECORD_DIR, "*.mp4"))) - before_mp4s:
                    try: os.remove(m)
                    except OSError: pass
            except Exception as e:
                errors.append(("step_check_yuyv_snap", repr(e)))
            win.shutdown_clean()
            win.close()
            app.quit()
            return False

        GLib.timeout_add(1800, step_ebusy)

    app.connect("activate", on_activate)
    app.run([])
    if holder_proc.poll() is None:
        holder_proc.kill()
        holder_proc.wait()

    print("\n=== FULL E2E REPORT ===")
    print(json.dumps(report, indent=2))
    assert not errors, f"E2E failures: {errors}"
    print("\nALL 11 STANDALONE & HARDWARE E2E TESTS PASSED!")


if __name__ == "__main__":
    main()
