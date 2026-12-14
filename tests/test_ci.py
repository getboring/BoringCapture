#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Headless CI tests (no capture card or display required) for BoringCapture."""

import ast
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _package_py_files() -> list[str]:
    files = sorted(glob.glob(os.path.join(ROOT, "boringcapture", "**", "*.py"), recursive=True))
    files.append(os.path.join(ROOT, "boringcapture.py"))
    return files


def test_standalone_ast_and_license_hygiene():
    forbidden_imports = {"PIL", "cv2", "pyzbar", "pyserial", "numpy"}
    forbidden_bins = {"wl-copy", "xdg-open", "pw-dump", "gst-inspect-1.0", "ffplay", "ffmpeg", "v4l2-ctl", "pactl"}
    forbidden_gst = {"x264enc", "avenc_aac", "mpeg2enc", "amrnbdec"}
    bad = []

    for path in _package_py_files():
        rel = os.path.relpath(path, ROOT)
        src = open(path, "r", encoding="utf-8").read()
        assert "SPDX-License-Identifier: MIT" in src[:240], f"Missing SPDX MIT header in {rel}"
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    top = a.name.split(".")[0]
                    if top in forbidden_imports:
                        bad.append(f"{rel}:import:{a.name}")
                    if top == "gi" and rel != os.path.join("boringcapture", "gi_env.py"):
                        bad.append(f"{rel}:direct-gi-import")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in forbidden_imports:
                    bad.append(f"{rel}:from:{node.module}")
                if top == "gi" and rel != os.path.join("boringcapture", "gi_env.py"):
                    bad.append(f"{rel}:direct-gi-from")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in forbidden_bins:
                    bad.append(f"{rel}:bin:{node.value}")
                for g in forbidden_gst:
                    if g in node.value:
                        bad.append(f"{rel}:forbidden-gst:{g}")
    for extra in ("install.sh", "uninstall.sh", "scripts/build_single_file.py", "packaging/deb/build_deb.sh", "tests/test_ci.py", "tests/test_hardware_e2e.py"):
        src = open(os.path.join(ROOT, extra), "r", encoding="utf-8").read()
        assert "SPDX-License-Identifier: MIT" in src[:240], f"Missing SPDX MIT header in {extra}"
    assert not bad, f"AST hygiene violations: {bad}"
    print("[PASS] AST standalone, zero-GPL/zero-libav, lazy-GI, and SPDX header check")


def test_no_hardcoded_personal_paths():
    targets = _package_py_files() + [
        os.path.join(ROOT, rel)
        for rel in (
            "install.sh",
            "uninstall.sh",
            "README.md",
            "CHANGELOG.md",
            "THIRD_PARTY_NOTICES.md",
            "SECURITY.md",
            "docs/DEPENDENCIES.md",
            "udev/70-ms2109.rules",
            "assets/boringcapture.desktop",
            "pyproject.toml",
            "scripts/build_single_file.py",
        )
    ]
    for path in targets:
        rel = os.path.relpath(path, ROOT)
        txt = open(path, "r", encoding="utf-8").read()
        assert "/home/" not in txt, f"Hardcoded local /home/ path found in {rel}"
    print("[PASS] Clean repo path hygiene check")


def test_import_hygiene_and_x11_env_safety():
    """Verify `import boringcapture` does NOT mutate os.environ or load Gtk, and X11 env stays safe."""
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    env["XDG_RUNTIME_DIR"] = "/tmp/nonexistent-xdg-rt-dir-for-ci"
    env["DISPLAY"] = ":99"
    code = (
        "import os, sys; "
        f"sys.path.insert(0, {ROOT!r}); "
        "import boringcapture; "
        "assert 'gi.repository.Gtk' not in sys.modules, 'Gtk imported eagerly!'; "
        "assert 'WAYLAND_DISPLAY' not in os.environ, 'Import mutated WAYLAND_DISPLAY!'; "
        "from boringcapture import gi_env; "
        "gi_env.apply_display_env_defaults(); "
        "assert 'WAYLAND_DISPLAY' not in os.environ, f'Forced WAYLAND_DISPLAY on X11: {os.environ.get(\"WAYLAND_DISPLAY\")}'; "
        "assert os.environ.get('DISPLAY') == ':99'"
    )
    subprocess.check_call([sys.executable, "-c", code], env=env, timeout=5)
    print("[PASS] Zero import-time side effects & X11/Wayland env safety")


def test_cli_fast_paths():
    out = subprocess.check_output([sys.executable, "-m", "boringcapture", "--version"], cwd=ROOT, text=True, timeout=5)
    assert "BoringCapture 1.3.0" in out, f"Unexpected --version output: {out}"
    help_out = subprocess.check_output([sys.executable, "-m", "boringcapture", "--help"], cwd=ROOT, text=True, timeout=5)
    for flag in ("--virtual-cam", "--doctor", "--json", "--borderless", "--background-hub", "--test-pattern", "--hud", "--codec-policy", "--no-config", "--output-dir", "--headless", "--snapshot", "--scan-qr", "--record", "--duration", "--reset-usb"):
        assert flag in help_out, f"Missing CLI flag {flag} in --help"
    print("[PASS] CLI --version and --help fast-paths")


def test_recovery_backoff_and_cmdline_matching():
    from boringcapture.recovery import RecoveryBackoff, _matches_boringcapture_cmdline

    rb = RecoveryBackoff()
    t = 100.0
    for d in (3.0, 6.0, 12.0):
        rb.failed(t)
        rb.failed(t + 1.0)
        assert not rb.take_ready(t + d - 0.1)
        assert rb.take_ready(t + d)
        assert not rb.take_ready(t + d)
        t += d
    rb.failed(t)
    assert rb.exhausted()
    rb.healthy(t + 1.0)
    rb.healthy(t + 62.0)
    assert rb.attempts == 0

    assert _matches_boringcapture_cmdline(["/usr/bin/boringcapture"])
    assert _matches_boringcapture_cmdline(["python3", "-m", "boringcapture", "--hud"])
    assert _matches_boringcapture_cmdline(["python3", "boringcapture.py"])
    assert not _matches_boringcapture_cmdline(["python3", "-m", "http.server"])
    print("[PASS] RecoveryBackoff state machine & -m cmdline matching")


def test_config_schema_v2_and_ephemeral_mode():
    from boringcapture import config

    with tempfile.TemporaryDirectory(prefix="bc_cfg_test_") as td:
        old_env = os.environ.get("BORINGCAPTURE_CONFIG_DIR")
        os.environ["BORINGCAPTURE_CONFIG_DIR"] = td
        try:
            config.set_ephemeral_mode(False)
            cfg_path = config.get_config_path()
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"mode": "720p60", "future_custom_key": 42}, f)
            loaded = config.load_settings()
            assert loaded["schema_version"] == 2
            assert loaded["mode"] == "720p60"
            assert loaded["future_custom_key"] == 42
            assert os.path.exists(cfg_path + ".v1.bak")

            # Ephemeral --no-config must not write to disk
            config.set_ephemeral_mode(True)
            ephemeral_cfg = config.load_settings()
            assert ephemeral_cfg["mode"] == "1080p30"
            ephemeral_cfg["mode"] = "720p60"
            config.save_settings(ephemeral_cfg)
            on_disk = json.load(open(cfg_path, "r", encoding="utf-8"))
            assert on_disk["future_custom_key"] == 42
        finally:
            config.set_ephemeral_mode(False)
            if old_env is None:
                os.environ.pop("BORINGCAPTURE_CONFIG_DIR", None)
            else:
                os.environ["BORINGCAPTURE_CONFIG_DIR"] = old_env
    print("[PASS] Config schema v2 migration, unknown-key preservation & --no-config")


def test_encoder_licenses_zero_gpl():
    """If GStreamer is installed, verify every encoder ladder element reports a non-GPL license."""
    try:
        from boringcapture import gi_env
        _, gst = gi_env.ensure_gst()
    except SystemExit:
        print("[SKIP] GStreamer not installed in CI runner; skipping live plugin license check")
        return

    from boringcapture.media.encoders import iter_video_encoder_candidates, select_audio_encoder

    allowed = {"LGPL", "BSD", "MIT/X11", "MIT", "MPL"}
    checked = 0
    for policy in ("auto", "royalty-free"):
        for src_mjpeg in (False, True):
            cands = iter_video_encoder_candidates(prefer_hw=True, source_is_mjpeg=src_mjpeg, codec_policy=policy)
            assert cands, f"No video encoder candidates for policy={policy} mjpeg={src_mjpeg}"
            if policy == "royalty-free":
                assert all(c.container_ext == "mkv" and "h264" not in c.name for c in cands)
            for spec in cands:
                for el in spec.elements:
                    fac = gst.ElementFactory.find(el)
                    assert fac is not None, f"Missing element {el}"
                    plugin = fac.get_plugin()
                    lic = plugin.get_license() if plugin else ""
                    assert lic in allowed, f"Disallowed plugin license for {el}: {lic!r}"
                    checked += 1

    aud = select_audio_encoder()
    if aud is not None:
        for el in aud.elements:
            fac = gst.ElementFactory.find(el)
            assert fac is not None
            lic = fac.get_plugin().get_license()
            assert lic in allowed, f"Disallowed audio plugin license for {el}: {lic!r}"
            checked += 1
    print(f"[PASS] Live GStreamer encoder SPDX check ({checked} element checks, 0 GPL)")


def test_zipapp_out_of_tree_execution():
    subprocess.check_call([sys.executable, os.path.join(ROOT, "scripts", "build_single_file.py")], cwd=ROOT, timeout=15)
    dist_bin = os.path.join(ROOT, "dist", "boringcapture")
    assert os.path.isfile(dist_bin) and os.access(dist_bin, os.X_OK)
    with tempfile.TemporaryDirectory(prefix="bc_zipapp_run_") as td:
        copied = os.path.join(td, "boringcapture")
        shutil.copy2(dist_bin, copied)
        ver = subprocess.check_output([copied, "--version"], cwd=td, text=True, timeout=5)
        assert "BoringCapture 1.3.0" in ver, ver
    print("[PASS] Standalone zipapp build & out-of-tree execution")


def test_phase2_hal_profiles_and_flatness():
    from boringcapture import config
    from boringcapture.hal.v4l2 import V4L2_TO_GST_FORMAT, expand_stepwise_fps, expand_stepwise_sizes
    from boringcapture.media.pipelines import is_flat_bgra_frame

    assert len(V4L2_TO_GST_FORMAT) >= 9
    assert V4L2_TO_GST_FORMAT["YU12"] == "I420" and V4L2_TO_GST_FORMAT["RGB3"] == "RGB"
    sizes = expand_stepwise_sizes(640, 1920, 16, 480, 1080, 8)
    assert (1920, 1080) in sizes and (1280, 720) in sizes
    fps = expand_stepwise_fps(1, 60, 1, 15)
    assert 60 in fps and 30 in fps

    cfg = config.default_settings()
    card = {"dev": "/dev/video0", "vid": "345f", "pid": "2130", "serial": "ABC123"}
    cfg["rotation"] = 90
    config.save_device_profile(cfg, card)
    cfg["rotation"] = 0
    assert config.apply_device_profile(cfg, card) is True
    assert cfg["rotation"] == 90

    flat_black = bytes([7, 7, 7, 255] * 256)
    is_flat, var, bgr = is_flat_bgra_frame(flat_black)
    assert is_flat and var < 0.01 and bgr == (7, 7, 7)
    colorful = b"".join(bytes((i % 256, (i * 3) % 256, (i * 7) % 256, 255)) for i in range(256))
    is_flat2, var2, _ = is_flat_bgra_frame(colorful)
    assert not is_flat2 and var2 > 100.0
    print("[PASS] Phase 2 V4L2 STEPWISE/FourCC, per-device profiles & pixel-variance No-Signal")


def test_phase2_headless_cli_and_sdk():
    try:
        from boringcapture import gi_env
        gi_env.ensure_gst()
    except SystemExit:
        print("[SKIP] GStreamer not installed; skipping headless CLI/SDK test")
        return

    env = dict(os.environ)
    env["DISPLAY"] = ""
    env["WAYLAND_DISPLAY"] = ""
    with tempfile.TemporaryDirectory(prefix="bc_headless_ci_") as td:
        png_path = os.path.join(td, "nested", "snap.png")
        mkv_path = os.path.join(td, "clip.mkv")
        subprocess.check_call(
            [sys.executable, "-m", "boringcapture", "--test-pattern", "--snapshot", png_path],
            cwd=ROOT, env=env, timeout=15,
        )
        assert os.path.isfile(png_path) and open(png_path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"

        # Clean JSON error handling (exit 1, zero raw traceback) on missing device
        bad_run = subprocess.run(
            [sys.executable, "-m", "boringcapture", "--device", "/dev/video99", "--snapshot", os.path.join(td, "fail.png"), "--json"],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10,
        )
        assert bad_run.returncode == 1 and "Traceback" not in bad_run.stderr
        err_obj = json.loads(bad_run.stderr.strip())
        assert "error" in err_obj and err_obj["error"]

        subprocess.check_call(
            [sys.executable, "-m", "boringcapture", "--test-pattern", "--record", mkv_path, "--duration", "1.2", "--codec-policy", "royalty-free"],
            cwd=ROOT, env=env, timeout=20,
        )
        assert os.path.isfile(mkv_path) and os.path.getsize(mkv_path) > 10000

        import boringcapture
        with boringcapture.CaptureSession(test_pattern=True, codec_policy="royalty-free") as sess:
            raw_png, w, h = sess.snapshot_png()
            assert raw_png[:8] == b"\x89PNG\r\n\x1a\n" and w == 1920 and h == 1080

        # Verify 0-audio matroskamux EOS finalization using make_silence_pcm_buffer()
        from boringcapture.media.pipelines import make_silence_pcm_buffer
        _, gst = gi_env.ensure_gst()
        zero_mkv = os.path.join(td, "zero_audio.mkv")
        rp = gst.parse_launch(
            f'appsrc name=vsrc is-live=true format=time caps="video/x-raw,format=I420,width=320,height=240,framerate=30/1" ! '
            f'queue ! vp8enc deadline=1 target-bitrate=1000000 ! queue ! mux. '
            f'appsrc name=asrc is-live=true format=time caps="audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2" ! '
            f'queue ! audioconvert ! opusenc bitrate=128000 ! queue ! mux. '
            f'matroskamux name=mux ! filesink location="{zero_mkv}"'
        )
        vs, aus, bus = rp.get_by_name("vsrc"), rp.get_by_name("asrc"), rp.get_bus()
        rp.set_state(gst.State.PLAYING)
        for i in range(6):
            b = gst.Buffer.new_allocate(None, 320 * 240 * 3 // 2, None)
            b.pts = b.dts = i * (gst.SECOND // 30)
            b.duration = gst.SECOND // 30
            vs.emit("push-buffer", b)
        aus.emit("push-buffer", make_silence_pcm_buffer(20, 0))
        vs.emit("end-of-stream")
        aus.emit("end-of-stream")
        msg = bus.timed_pop_filtered(4 * gst.SECOND, gst.MessageType.EOS | gst.MessageType.ERROR)
        rp.set_state(gst.State.NULL)
        assert msg and msg.type == gst.MessageType.EOS and os.path.getsize(zero_mkv) > 500
    print("[PASS] Display-free headless CLI (--snapshot / --record royalty-free), CaptureSession SDK & 0-audio MKV EOS")


def test_phase3_usb_reset_and_packaging_files():
    from boringcapture.hal.usb_reset import USBDEVFS_RESET, get_usb_dev_path, is_capture_card_usb_path, reset_usb_device_direct

    assert USBDEVFS_RESET == 0x5514
    assert get_usb_dev_path({"busnum": "1", "devnum": "12"}) == "/dev/bus/usb/001/012"
    assert get_usb_dev_path({"busnum": "test", "devnum": "0"}) is None
    assert not is_capture_card_usb_path("/etc/passwd")
    ok, msg = reset_usb_device_direct("/dev/null")
    assert not ok and "non-capture" in msg.lower()

    meta = os.path.join(ROOT, "packaging", "metainfo", "io.github.getboring.BoringCapture.metainfo.xml")
    svc = os.path.join(ROOT, "packaging", "systemd", "boringcapture-hub.service")
    deb_sh = os.path.join(ROOT, "packaging", "deb", "build_deb.sh")
    assert os.path.isfile(meta) and "io.github.getboring.BoringCapture" in open(meta, encoding="utf-8").read()
    assert os.path.isfile(svc) and "--headless --virtual-cam" in open(svc, encoding="utf-8").read()
    deb_txt = open(deb_sh, encoding="utf-8").read()
    assert 'chmod 0755 "$STAGE"' in deb_txt and "umask 0022" in deb_txt
    print("[PASS] Phase 3 USBDEVFS_RESET safety guards & packaging metadata")


if __name__ == "__main__":
    test_standalone_ast_and_license_hygiene()
    test_no_hardcoded_personal_paths()
    test_import_hygiene_and_x11_env_safety()
    test_cli_fast_paths()
    test_recovery_backoff_and_cmdline_matching()
    test_config_schema_v2_and_ephemeral_mode()
    test_encoder_licenses_zero_gpl()
    test_zipapp_out_of_tree_execution()
    test_phase2_hal_profiles_and_flatness()
    test_phase2_headless_cli_and_sdk()
    test_phase3_usb_reset_and_packaging_files()
    print("ALL CI CHECKS PASSED!")
