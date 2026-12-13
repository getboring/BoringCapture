# SPDX-License-Identifier: MIT
"""Leak-free GStreamer pipeline teardown helper."""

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
