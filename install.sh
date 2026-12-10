#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
BIN_PATH="$BIN_DIR/boringcapture"

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"

# Install a completely standalone copy (zero symlinks back to the source directory)
rm -f "$BIN_PATH"
install -m 0755 "$ROOT/boringcapture.py" "$BIN_PATH"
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
