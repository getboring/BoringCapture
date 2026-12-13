#!/usr/bin/env python3
"""Headless CI tests (no capture card or display required) for BoringCapture."""

import ast
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_PATH = os.path.join(ROOT, "boringcapture.py")


def test_standalone_ast_independence():
    src = open(APP_PATH, "r", encoding="utf-8").read()
    tree = ast.parse(src)
    forbidden_imports = {"PIL", "cv2", "pyzbar", "pyserial"}
    forbidden_bins = {"wl-copy", "xdg-open", "pw-dump", "gst-inspect-1.0", "ffplay", "ffmpeg", "v4l2-ctl", "pactl"}
    bad = []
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
    assert not bad, f"Unexpected external dependency references: {bad}"
    print("[PASS] AST standalone independence check")


def test_no_hardcoded_personal_paths():
    for rel in ("boringcapture.py", "install.sh", "uninstall.sh", "README.md", "CHANGELOG.md", "udev/70-ms2109.rules", "assets/boringcapture.desktop"):
        txt = open(os.path.join(ROOT, rel), "r", encoding="utf-8").read()
        assert "/home/" not in txt, f"Hardcoded local /home/ path found in {rel}"
    print("[PASS] Clean repo path hygiene check")


def test_x11_env_safety():
    """Verify WAYLAND_DISPLAY is NOT unconditionally forced when no wayland-0 socket exists."""
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    env["XDG_RUNTIME_DIR"] = "/tmp/nonexistent-xdg-rt-dir-for-ci"
    env["DISPLAY"] = ":99"
    code = (
        "import os; "
        f"exec(compile(open({APP_PATH!r}).read().split('Adw = Gdk')[0], 'env_hdr', 'exec')); "
        "assert 'WAYLAND_DISPLAY' not in os.environ, f'Forced WAYLAND_DISPLAY on X11: {os.environ.get(\"WAYLAND_DISPLAY\")}'; "
        "assert os.environ.get('DISPLAY') == ':99'"
    )
    subprocess.check_call([sys.executable, "-c", code], env=env, timeout=5)
    print("[PASS] X11 / Wayland environment auto-detection safety")


def test_cli_fast_paths():
    out = subprocess.check_output([sys.executable, APP_PATH, "--version"], text=True, timeout=5)
    assert "BoringCapture 1.0.1" in out, f"Unexpected --version output: {out}"
    help_out = subprocess.check_output([sys.executable, APP_PATH, "--help"], text=True, timeout=5)
    for flag in ("--virtual-cam", "--doctor", "--borderless", "--test-pattern", "--hud"):
        assert flag in help_out, f"Missing CLI flag {flag} in --help"
    print("[PASS] CLI --version and --help fast-paths")


def test_recovery_backoff():
    src = open(APP_PATH, "r", encoding="utf-8").read()
    tree = ast.parse(src)
    cls_node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "RecoveryBackoff")
    mod = ast.Module(body=[cls_node], type_ignores=[])
    ns = {}
    exec(compile(mod, APP_PATH, "exec"), ns)
    rb = ns["RecoveryBackoff"]()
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
    print("[PASS] RecoveryBackoff state machine")


if __name__ == "__main__":
    test_standalone_ast_independence()
    test_no_hardcoded_personal_paths()
    test_x11_env_safety()
    test_cli_fast_paths()
    test_recovery_backoff()
    print("ALL CI CHECKS PASSED!")
