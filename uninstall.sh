#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail

BIN_PATH="${XDG_BIN_HOME:-$HOME/.local/bin}/boringcapture"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_PATH="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/boringcapture.svg"

if [[ -x "$BIN_PATH" ]]; then
    "$BIN_PATH" --stop >/dev/null 2>&1 || true
fi

rm -f "$BIN_PATH" "$APP_DIR/boringcapture.desktop" "$ICON_PATH"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

echo "Uninstalled BoringCapture cleanly. (User settings kept in ~/.config/boringcapture/)"
