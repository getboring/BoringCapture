# SPDX-License-Identifier: MIT
"""Thread-safe native BGRA->PNG encoding and GStreamer zbar QR/barcode scanning."""

import time

from .. import gi_env


def encode_bgra_to_png_native(bgra_bytes: bytes, width: int, height: int) -> bytes:
    """Thread-safe BGRA->PNG encoding via GStreamer pngenc (zero Pillow, safe off main GTK thread)."""
    _, gst = gi_env.ensure_gst()
    if gst.ElementFactory.find("pngenc"):
        pipe = None
        try:
            pipe = gst.parse_launch(
                f'appsrc name=s is-live=false format=time '
                f'caps="video/x-raw,format=BGRA,width={width},height={height},framerate=1/1" ! '
                f'videoconvert ! pngenc compression-level=3 ! '
                f'appsink name=k sync=false emit-signals=false'
            )
            src = pipe.get_by_name("s")
            sink = pipe.get_by_name("k")
            pipe.set_state(gst.State.PLAYING)
            gb = gst.Buffer.new_allocate(None, len(bgra_bytes), None)
            gb.fill(0, bgra_bytes)
            gb.pts = 0
            gb.duration = gst.SECOND
            src.emit("push-buffer", gb)
            src.emit("end-of-stream")
            samp = sink.emit("try-pull-sample", 4 * gst.SECOND)
            if samp is not None:
                b = samp.get_buffer()
                ok, mi = b.map(gst.MapFlags.READ)
                if ok:
                    try:
                        return bytes(mi.data)
                    finally:
                        b.unmap(mi)
        finally:
            if pipe is not None:
                pipe.set_state(gst.State.NULL)
    # Headless-safe fallback: only touch Gdk.MemoryTexture if GUI libs were already initialized
    if gi_env.Gdk is not None and gi_env.GLib is not None:
        tex = gi_env.Gdk.MemoryTexture.new(
            width, height, gi_env.Gdk.MemoryFormat.B8G8R8A8, gi_env.GLib.Bytes.new(bgra_bytes), width * 4
        )
        return bytes(tex.save_to_png_bytes().get_data())
    raise RuntimeError("GStreamer pngenc plugin is required for headless PNG encoding")


def extract_sample_bgra(sample) -> tuple[bytes, int, int] | None:
    """Extract (bgra_bytes, width, height) from a GstSample with BGRA caps."""
    if sample is None:
        return None
    _, gst = gi_env.ensure_gst()
    caps = sample.get_caps()
    buf = sample.get_buffer()
    if caps is None or buf is None:
        return None
    st = caps.get_structure(0)
    ok_w, w = st.get_int("width")
    ok_h, h = st.get_int("height")
    if not (ok_w and ok_h and w > 0 and h > 0):
        return None
    ok, mapinfo = buf.map(gst.MapFlags.READ)
    if not ok:
        return None
    try:
        raw = bytes(mapinfo.data)
    finally:
        buf.unmap(mapinfo)
    expected = w * h * 4
    if len(raw) < expected:
        return None
    if len(raw) > expected:
        stride = len(raw) // h
        if stride >= w * 4:
            raw = b"".join(raw[row * stride:row * stride + w * 4] for row in range(h))
        else:
            raw = raw[:expected]
    return (raw, w, h)


def scan_qr_from_bgra(bgra_bytes: bytes, width: int, height: int) -> list[tuple[str, str]]:
    """Decode QR/barcodes directly from a raw BGRA frame via GStreamer zbar (works on ALL modes)."""
    _, gst = gi_env.ensure_gst()
    if not bgra_bytes or width <= 0 or height <= 0 or not gst.ElementFactory.find("zbar"):
        return []
    found = []
    desc = (
        f'appsrc name=qsrc is-live=false format=time '
        f'caps="video/x-raw,format=BGRA,width={width},height={height},framerate=1/1" ! '
        f'videoconvert ! zbar name=qzbar ! fakesink sync=false'
    )
    pipe = None
    try:
        pipe = gst.parse_launch(desc)
        qsrc = pipe.get_by_name("qsrc")
        bus = pipe.get_bus()
        pipe.set_state(gst.State.PLAYING)
        gbuf = gst.Buffer.new_allocate(None, len(bgra_bytes), None)
        gbuf.fill(0, bgra_bytes)
        gbuf.pts = 0
        gbuf.duration = gst.SECOND
        qsrc.emit("push-buffer", gbuf)
        qsrc.emit("end-of-stream")
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            msg = bus.timed_pop_filtered(
                300 * gst.MSECOND,
                gst.MessageType.ELEMENT | gst.MessageType.EOS | gst.MessageType.ERROR,
            )
            if msg is None:
                continue
            if msg.type == gst.MessageType.ELEMENT:
                st = msg.get_structure()
                if st and st.get_name() == "barcode":
                    sym = st.get_string("symbol")
                    btype = st.get_string("type") or "QR"
                    if sym and (btype, sym) not in found:
                        found.append((btype, sym))
            elif msg.type in (gst.MessageType.EOS, gst.MessageType.ERROR):
                break
    except Exception as e:
        print(f"[boringcapture] QR scan error: {e}", flush=True)
    finally:
        if pipe is not None:
            pipe.set_state(gst.State.NULL)
    return found
