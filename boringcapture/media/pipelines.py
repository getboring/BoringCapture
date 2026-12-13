# SPDX-License-Identifier: MIT
"""Leak-free GStreamer teardown, silence primer for matroskamux, and pixel-variance No-Signal."""

from .. import gi_env


def safe_teardown_gst(pipe, has_watch: bool = True) -> None:
    """Properly remove GStreamer bus signal watch before NULL to prevent FD/GSource leaks."""
    if pipe is None:
        return
    _, gst = gi_env.ensure_gst()
    if has_watch:
        try:
            bus = pipe.get_bus()
            if bus is not None:
                bus.remove_signal_watch()
        except Exception:
            pass
    try:
        pipe.set_state(gst.State.NULL)
        pipe.get_state(500 * gst.MSECOND)
    except Exception:
        pass


def make_silence_pcm_buffer(duration_ms: int = 20, pts: int = 0):
    """Allocate a zero-filled S16LE 48kHz stereo PCM buffer (prevents matroskamux 0-audio EOS deadlock)."""
    _, gst = gi_env.ensure_gst()
    samples = max(1, int(48000 * duration_ms // 1000))
    nbytes = samples * 4  # 2 channels * 2 bytes (S16LE)
    buf = gst.Buffer.new_allocate(None, nbytes, None)
    buf.memset(0, 0, nbytes)
    buf.pts = pts
    buf.dts = pts
    buf.duration = duration_ms * gst.MSECOND
    return buf


def is_flat_bgra_frame(raw: bytes, samples: int = 64) -> tuple[bool, float, tuple[int, int, int]]:
    """Sample 64 evenly-spaced BGRA pixels; return (is_flat, variance, mean_bgr).

    Used for universal 1 Hz No-Signal detection across any capture card or resolution.
    """
    n = len(raw)
    if n < 16:
        return (False, 999.0, (0, 0, 0))
    step = max(4, (n // max(1, samples)) & ~3)
    bs = []
    gs = []
    rs = []
    for i in range(0, n - 3, step):
        bs.append(raw[i])
        gs.append(raw[i + 1])
        rs.append(raw[i + 2])
    cnt = len(bs)
    if cnt < 4:
        return (False, 999.0, (0, 0, 0))
    mb = sum(bs) / cnt
    mg = sum(gs) / cnt
    mr = sum(rs) / cnt
    var = (
        sum((x - mb) ** 2 for x in bs)
        + sum((x - mg) ** 2 for x in gs)
        + sum((x - mr) ** 2 for x in rs)
    ) / (3.0 * cnt)
    return (var < 1.5, var, (int(round(mb)), int(round(mg)), int(round(mr))))
