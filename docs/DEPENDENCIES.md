# Runtime Dependencies & OSPO License Audit

BoringCapture is distributed under the **MIT License** with **zero `pip` dependencies** and **zero required external CLI tools**. At runtime, it dynamically binds to standard Linux desktop libraries installed by the host operating system.

## Zero-GPL / Zero-`libgstlibav` Guarantee

BoringCapture **never** loads:
- `x264enc` (`gstreamer1.0-plugins-ugly`, `GPL`)
- `avenc_aac` or any element from `gstreamer1.0-libav` (`libgstlibav.so`, which on Debian/Ubuntu dynamically links `--enable-gpl` `libavcodec.so` → `libx264.so` / `libx265.so` / `libxvidcore.so`)

This invariant is enforced automatically in `tests/test_ci.py` via AST scanning and live GStreamer plugin license inspection.

## Dynamic System Library & GStreamer Plugin Inventory

| Component | Package / Shared Object | License (SPDX) | Role in BoringCapture |
| :--- | :--- | :--- | :--- |
| Python 3.10+ stdlib | `python3` | `PSF-2.0` | Application runtime, `ioctl` V4L2/HID HAL, `zipapp` packaging |
| PyGObject / GLib / GIO | `python3-gi`, `libglib-2.0`, `libgio-2.0` | `LGPL-2.1+` | Main loop, native URI launcher, idle inhibitor D-Bus |
| GTK4 & Libadwaita | `gir1.2-gtk-4.0`, `gir1.2-adw-1` | `LGPL-2.1+` | Native Wayland/X11 desktop UI (GUI mode only) |
| GStreamer Core & Base | `gstreamer1.0-plugins-base`, `libgstopus.so` | `LGPL-2.1+` / `BSD-3-Clause` (`libopus`) | Pipeline graph, `videoconvert`, `audioconvert`, royalty-free `opusenc` |
| GStreamer Good Plugins | `gstreamer1.0-plugins-good`, `libgstvpx.so`, `libgstjpeg.so`, `libgstpng.so`, `libgstisomp4.so`, `libgstmatroska.so` | `LGPL-2.1+` / `BSD-3-Clause` (`libvpx`, `libjpeg-turbo`) | `v4l2src`, `pulsesrc`, `pulsesink`, `audiochebband`, `videoflip`, `deinterlace`, `vp8enc`, `jpegenc`, `pngenc`, `mp4mux`, `matroskamux` |
| GStreamer Bad Plugins | `gstreamer1.0-plugins-bad`, `libgstva.so`, `libgstopenh264.so`, `libgstzbar.so` | `LGPL-2.1+` / `BSD-2-Clause` (`libopenh264`) / `LGPL-2.1+` (`libzbar`) | Optional hardware `vajpegdec`/`vapostproc`/`vah264enc`, `openh264enc`, `zbar` QR scanner |
| GTK4 GStreamer Sink | `gstreamer1.0-gtk4` (`gtk4paintablesink`) | `MPL-2.0` | Hardware-accelerated GTK4 video paintable |
| PipeWire GStreamer Sink | `gstreamer1.0-pipewire` (`pipewiresink`) | `MIT` | Zero-sudo PipeWire Virtual Camera (`Video/Source`) & Virtual Mic (`Audio/Source`) |

## Commercial / Royalty-Free Codec Policy

For commercial or enterprise deployments that wish to avoid H.264 patent-encumbered encoders completely, launch with:

```bash
boringcapture --codec-policy royalty-free
```

Under `royalty-free`, BoringCapture skips hardware H.264 and OpenH264 and records strictly using **VP8 (`BSD-3-Clause` `libvpx`) or MJPEG (`BSD` `libjpeg-turbo`) + Opus (`BSD-3-Clause` `libopus`) in Matroska (`.mkv`)**.
