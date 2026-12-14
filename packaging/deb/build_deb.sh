#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build a turnkey Debian/Ubuntu .deb package + SHA256SUMS using standard dpkg-deb.
set -euo pipefail
umask 0022

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="$(python3 -c "import sys; sys.path.insert(0, '$ROOT'); import boringcapture; print(boringcapture.__version__)")"
DIST_DIR="$ROOT/dist"
PKG_NAME="boringcapture_${VERSION}_all.deb"
OUT_DEB="$DIST_DIR/$PKG_NAME"

# Build the standalone single-file zipapp first
python3 "$ROOT/scripts/build_single_file.py"

STAGE="$(mktemp -d -t boringcapture_deb_XXXXXX)"
chmod 0755 "$STAGE"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p \
  "$STAGE/DEBIAN" \
  "$STAGE/usr/bin" \
  "$STAGE/usr/share/applications" \
  "$STAGE/usr/share/icons/hicolor/scalable/apps" \
  "$STAGE/usr/share/metainfo" \
  "$STAGE/usr/share/doc/boringcapture" \
  "$STAGE/lib/udev/rules.d" \
  "$STAGE/usr/lib/systemd/user"

install -m 0755 "$DIST_DIR/boringcapture" "$STAGE/usr/bin/boringcapture"
install -m 0644 "$ROOT/assets/boringcapture.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/boringcapture.svg"
sed 's|__BIN_PATH__|/usr/bin/boringcapture|g' "$ROOT/assets/boringcapture.desktop" \
  > "$STAGE/usr/share/applications/io.github.getboring.BoringCapture.desktop"
chmod 0644 "$STAGE/usr/share/applications/io.github.getboring.BoringCapture.desktop"

if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$STAGE/usr/share/applications/io.github.getboring.BoringCapture.desktop"
fi

install -m 0644 "$ROOT/packaging/metainfo/io.github.getboring.BoringCapture.metainfo.xml" \
  "$STAGE/usr/share/metainfo/io.github.getboring.BoringCapture.metainfo.xml"
install -m 0644 "$ROOT/udev/70-ms2109.rules" \
  "$STAGE/lib/udev/rules.d/70-boringcapture-ms2109.rules"
install -m 0644 "$ROOT/packaging/systemd/boringcapture-hub.service" \
  "$STAGE/usr/lib/systemd/user/boringcapture-hub.service"
install -m 0644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/boringcapture/copyright"
install -m 0644 "$ROOT/THIRD_PARTY_NOTICES.md" "$STAGE/usr/share/doc/boringcapture/THIRD_PARTY_NOTICES.md"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: boringcapture
Version: ${VERSION}
Section: video
Priority: optional
Architecture: all
Maintainer: getboring <https://github.com/getboring/BoringCapture>
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-gtk4
Recommends: gstreamer1.0-plugins-bad, gstreamer1.0-pipewire
Suggests: v4l2loopback-dkms
Homepage: https://github.com/getboring/BoringCapture
Description: Standalone Linux HDMI capture viewer & zero-sudo PipeWire Virtual Camera Hub
 Native GTK4/Libadwaita HDMI capture viewer, hardware-accelerated recorder
 (100% GPL-free H.264/VP8/MJPEG + Opus), 30-second instant replay, headless
 CLI daemon, and zero-pip MIT Python SDK.
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules >/dev/null 2>&1 || true
  udevadm trigger --subsystem-match=usb --attr-match=idVendor=534d >/dev/null 2>&1 || true
  udevadm trigger --subsystem-match=usb --attr-match=idVendor=345f >/dev/null 2>&1 || true
  udevadm trigger --subsystem-match=hidraw >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
EOF
chmod 0755 "$STAGE/DEBIAN/postinst"

dpkg-deb --build --root-owner-group "$STAGE" "$OUT_DEB"
(cd "$DIST_DIR" && sha256sum boringcapture "$PKG_NAME" > SHA256SUMS)
echo "[build_deb] Built: $OUT_DEB ($(stat -c '%s' "$OUT_DEB") bytes)"
echo "[build_deb] SHA256SUMS:"
cat "$DIST_DIR/SHA256SUMS"
