#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
BIN_PATH="$BIN_DIR/boringcapture"

# Non-blocking preflight dependency check so users on fresh distros get an exact install hint
python3 - <<'PY' || true
missing = []
try:
    import gi
    for ns, ver in (("Gtk", "4.0"), ("Adw", "1"), ("Gst", "1.0")):
        try:
            gi.require_version(ns, ver)
        except ValueError:
            missing.append(f"{ns}-{ver}")
    from gi.repository import Gst
    Gst.init(None)
    for el in ("gtk4paintablesink", "pipewiresink"):
        if not Gst.ElementFactory.find(el):
            missing.append(f"gst:{el}")
except ImportError:
    missing.append("python3-gi")

if missing:
    print("[!] Missing system packages:", ", ".join(missing))
    print("    Ubuntu/Debian: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-gtk4 gstreamer1.0-pipewire")
    print("    Fedora       : sudo dnf install python3-gobject gtk4 libadwaita gstreamer1-plugins-good gstreamer1-plugins-bad-free gstreamer1-plugin-gtk4 pipewire-gstreamer")
    print("    Arch Linux   : sudo pacman -S python-gobject gtk4 libadwaita gst-plugins-good gst-plugins-bad gst-plugin-gtk4 gst-plugin-pipewire gst-plugin-va")
PY

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"

# Build and install a completely standalone single-file zipapp executable (zero symlinks back to repo)
python3 "$ROOT/scripts/build_single_file.py"
rm -f "$BIN_PATH"
install -m 0755 "$ROOT/dist/boringcapture" "$BIN_PATH"
install -m 0644 "$ROOT/assets/boringcapture.svg" "$ICON_DIR/boringcapture.svg"

sed "s|__BIN_PATH__|$BIN_PATH|g" "$ROOT/assets/boringcapture.desktop" > "$APP_DIR/boringcapture.desktop"
chmod 0644 "$APP_DIR/boringcapture.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Installed standalone BoringCapture to : $BIN_PATH"
echo "Desktop launcher installed to         : $APP_DIR/boringcapture.desktop"
echo "Run diagnostics anytime with          : $BIN_PATH --doctor"
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "Note: Add $BIN_DIR to your PATH to run 'boringcapture' from any terminal." ;;
esac
