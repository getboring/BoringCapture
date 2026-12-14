# SPDX-License-Identifier: MIT
"""Headless CLI automation and embeddable zero-pip MIT Python SDK (100% GTK/Adw-free).

Runs over SSH, in systemd services, in Docker/CI hardware racks, or embedded in
corporate Python QA/KVM scripts with zero X11/Wayland display server required.
"""

import os
import signal
import time

from . import MODES, PROFILES, config, gi_env
from .hal.audio import find_audio_source
from .hal.v4l2 import (
    V4L2_TO_GST_FORMAT,
    discover_capture_cards,
    enumerate_v4l2_modes,
    find_device_holder,
    find_v4l2loopback_device,
    set_procamp,
)
from .media.encoders import iter_video_encoder_candidates, select_audio_encoder
from .media.pipelines import safe_teardown_gst
from .media.snapshot import encode_bgra_to_png_native, extract_sample_bgra, scan_qr_from_bgra


def list_cards() -> list[dict]:
    """Discover all connected V4L2 HDMI capture cards and their supported modes."""
    cards = discover_capture_cards()
    for c in cards:
        c["modes"] = enumerate_v4l2_modes(c["dev"])
    return cards


def _resolve_source(device: str | None, mode: str, test_pattern: bool) -> tuple[str, int, int, int, str]:
    w, h, fps, fmt = MODES.get(mode, MODES["1080p30"])
    if test_pattern:
        return ("test-pattern", w, h, fps, "TEST")
    cards = discover_capture_cards()
    dev = device or (cards[0]["dev"] if cards else None)
    if not dev:
        raise RuntimeError("No HDMI capture card detected (pass test_pattern=True for virtual SMPTE source)")
    modes = enumerate_v4l2_modes(dev)
    if modes and not any(m["w"] == w and m["h"] == h and m["fps"] == fps and m["fmt"] == fmt for m in modes):
        top = modes[0]
        w, h, fps, fmt = top["w"], top["h"], top["fps"], top["fmt"]
    return (dev, w, h, fps, fmt)


def _build_source_bgra_chain(dev: str, w: int, h: int, fps: int, fmt: str) -> str:
    if fmt == "TEST":
        return (
            f"videotestsrc is-live=true pattern=smpte ! "
            f"video/x-raw,format=BGRA,width={w},height={h},framerate={fps}/1"
        )
    if fmt == "MJPG":
        return (
            f"v4l2src device={dev} io-mode=mmap ! "
            f"image/jpeg,width={w},height={h},framerate={fps}/1 ! "
            f"jpegparse ! jpegdec ! videoconvert ! video/x-raw,format=BGRA"
        )
    gst_fmt = V4L2_TO_GST_FORMAT.get(fmt, "YUY2")
    return (
        f"v4l2src device={dev} io-mode=mmap ! "
        f"video/x-raw,format={gst_fmt},width={w},height={h},framerate={fps}/1 ! "
        f"videoconvert ! video/x-raw,format=BGRA"
    )


def _check_not_busy(dev: str) -> None:
    if dev == "test-pattern":
        return
    holder = find_device_holder(dev)
    if holder:
        raise RuntimeError(f"Capture device {dev} is busy (held by {holder})")


def _is_audio_source_live(src_node: str, probe_s: float = 0.5) -> bool:
    """Quick non-blocking check that a PulseAudio/PipeWire capture source is actually delivering packets."""
    _, gst = gi_env.ensure_gst()
    pipe = None
    try:
        pipe = gst.parse_launch(
            f'pulsesrc device="{src_node}" ! audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2 ! '
            f'appsink name=s sync=false emit-signals=false max-buffers=2 drop=true'
        )
        sink = pipe.get_by_name("s")
        if pipe.set_state(gst.State.PLAYING) == gst.StateChangeReturn.FAILURE:
            return False
        samp = sink.emit("try-pull-sample", int(probe_s * gst.SECOND))
        return samp is not None
    except Exception:
        return False
    finally:
        safe_teardown_gst(pipe, has_watch=False)


def grab_frame_bgra(
    device: str | None = None,
    mode: str = "1080p30",
    test_pattern: bool = False,
    profile: str | None = None,
    timeout_s: float = 4.0,
) -> tuple[bytes, int, int]:
    """Grab a single live BGRA frame headlessly without any GUI or display server."""
    _, gst = gi_env.ensure_gst()
    dev, w, h, fps, fmt = _resolve_source(device, mode, test_pattern)
    _check_not_busy(dev)
    if profile and not test_pattern and profile in PROFILES:
        try:
            set_procamp(dev, PROFILES[profile])
        except OSError:
            pass
    src_chain = _build_source_bgra_chain(dev, w, h, fps, fmt)
    pipe = gst.parse_launch(
        f"{src_chain} ! appsink name=sink sync=false emit-signals=false max-buffers=2 drop=true"
    )
    try:
        bus = pipe.get_bus()
        sink = pipe.get_by_name("sink")
        ret = pipe.set_state(gst.State.PLAYING)
        if ret == gst.StateChangeReturn.FAILURE:
            raise RuntimeError(f"Failed to start headless capture on {dev}")
        samp = sink.emit("try-pull-sample", int(timeout_s * gst.SECOND))
        if samp is None:
            err_msg = bus.pop_filtered(gst.MessageType.ERROR)
            if err_msg is not None:
                err, _dbg = err_msg.parse_error()
                raise RuntimeError(f"Capture error on {dev}: {err.message}")
            raise TimeoutError(f"Timed out waiting for frame from {dev}")
        frame = extract_sample_bgra(samp)
        if frame is None:
            raise RuntimeError(f"Failed to decode BGRA sample from {dev}")
        return frame
    finally:
        safe_teardown_gst(pipe, has_watch=False)


def grab_frame_png(
    device: str | None = None,
    mode: str = "1080p30",
    test_pattern: bool = False,
    profile: str | None = None,
    timeout_s: float = 4.0,
) -> tuple[bytes, int, int]:
    """Grab a single live PNG-encoded frame headlessly (returns `(png_bytes, width, height)`)."""
    raw, w, h = grab_frame_bgra(device=device, mode=mode, test_pattern=test_pattern, profile=profile, timeout_s=timeout_s)
    return (encode_bgra_to_png_native(raw, w, h), w, h)


def scan_qr(
    device: str | None = None,
    mode: str = "1080p30",
    test_pattern: bool = False,
    timeout_s: float = 4.0,
) -> list[tuple[str, str]]:
    """Capture one live frame headlessly and decode any on-screen QR/barcodes via GStreamer zbar."""
    raw, w, h = grab_frame_bgra(device=device, mode=mode, test_pattern=test_pattern, timeout_s=timeout_s)
    return scan_qr_from_bgra(raw, w, h)


def record_headless(
    out_path: str,
    duration_s: float = 5.0,
    device: str | None = None,
    mode: str = "1080p30",
    codec_policy: str = "auto",
    test_pattern: bool = False,
    include_audio: bool = True,
) -> dict:
    """Record live video (+ optional Opus audio) headlessly and finalize cleanly on timer or SIGTERM."""
    _, gst = gi_env.ensure_gst()
    dev, w, h, fps, fmt = _resolve_source(device, mode, test_pattern)
    _check_not_busy(dev)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ext_hint = os.path.splitext(out_path)[1].lstrip(".").lower() or None
    candidates = iter_video_encoder_candidates(
        prefer_hw=(not test_pattern),
        source_is_mjpeg=False,
        codec_policy=codec_policy,
        container_hint=ext_hint,
    )
    if not candidates:
        raise RuntimeError(f"No GPL-free encoder available for policy={codec_policy!r}, container={ext_hint!r}")

    src_chain = _build_source_bgra_chain(dev, w, h, fps, fmt)
    aud_spec = select_audio_encoder()
    audio_part = ""
    if include_audio and aud_spec is not None:
        if test_pattern:
            audio_part = (
                f" audiotestsrc is-live=true wave=silence ! "
                f"audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2 ! "
                f"queue ! {aud_spec.gst_chain} ! queue ! mux."
            )
        else:
            cards = [c for c in discover_capture_cards() if c["dev"] == dev]
            src_node = find_audio_source(cards[0]) if cards else None
            if src_node and _is_audio_source_live(src_node):
                audio_part = (
                    f' pulsesrc device="{src_node}" do-timestamp=true ! '
                    f'audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2 ! '
                    f'queue ! {aud_spec.gst_chain} ! queue ! mux.'
                )
            elif src_node:
                config.log_event(f"Headless record: audio source {src_node} is silent/stalled — recording video-only")

    pipe = None
    chosen = None
    for spec in candidates:
        desc = (
            f"{src_chain} ! queue leaky=downstream max-size-buffers=8 ! "
            f"{spec.gst_chain} ! queue ! mux. "
            f'{spec.mux_chain} ! filesink location="{out_path}"'
            f"{audio_part}"
        )
        try:
            cand = gst.parse_launch(desc)
        except Exception:
            continue
        if cand.set_state(gst.State.PLAYING) == gst.StateChangeReturn.FAILURE:
            safe_teardown_gst(cand, has_watch=False)
            continue
        pipe = cand
        chosen = spec
        break

    if pipe is None or chosen is None:
        raise RuntimeError("All GPL-free video encoder candidates failed to start")

    stop_flag = [False]
    prev_sigterm = signal.getsignal(signal.SIGTERM)
    prev_sigint = signal.getsignal(signal.SIGINT)

    def _req_stop(*_a):
        stop_flag[0] = True

    try:
        signal.signal(signal.SIGTERM, _req_stop)
        signal.signal(signal.SIGINT, _req_stop)
    except ValueError:
        pass  # non-main thread

    bus_err = [None]
    try:
        bus = pipe.get_bus()
        deadline = time.monotonic() + max(0.5, float(duration_s))
        while time.monotonic() < deadline and not stop_flag[0]:
            m = bus.pop_filtered(gst.MessageType.ERROR)
            if m is not None:
                err, _dbg = m.parse_error()
                bus_err[0] = err.message
                break
            time.sleep(0.05)
        if bus_err[0] is None:
            pipe.send_event(gst.Event.new_eos())
            eos_msg = bus.timed_pop_filtered(5 * gst.SECOND, gst.MessageType.EOS | gst.MessageType.ERROR)
            if eos_msg is not None and eos_msg.type == gst.MessageType.ERROR:
                err, _dbg = eos_msg.parse_error()
                bus_err[0] = err.message
    finally:
        safe_teardown_gst(pipe, has_watch=False)
        try:
            signal.signal(signal.SIGTERM, prev_sigterm)
            signal.signal(signal.SIGINT, prev_sigint)
        except ValueError:
            pass

    if bus_err[0] is not None:
        raise RuntimeError(f"Headless recording failed on {dev}: {bus_err[0]}")

    out_size = os.path.getsize(out_path) if os.path.exists(out_path) else 0
    if out_size == 0:
        raise RuntimeError(f"Headless recording produced an empty file on {dev}")

    return {
        "path": os.path.abspath(out_path),
        "bytes": out_size,
        "encoder": chosen.name,
        "container": chosen.container_ext,
    }


def run_headless_hub(
    device: str | None = None,
    mode: str = "1080p30",
    virtual_cam: bool = True,
    test_pattern: bool = False,
) -> int:
    """Run a 24/7 headless PipeWire Virtual Camera + Mic Hub daemon inside GLib.MainLoop."""
    glib, gst = gi_env.ensure_gst()
    if virtual_cam and not gst.ElementFactory.find("pipewiresink"):
        config.log_event("Headless hub requires gstreamer1.0-pipewire")
        return 1

    dev, w, h, fps, fmt = _resolve_source(device, mode, test_pattern)
    _check_not_busy(dev)
    src_chain = _build_source_bgra_chain(dev, w, h, fps, fmt)
    vloop = find_v4l2loopback_device()
    vloop_branch = ""
    if vloop and gst.ElementFactory.find("v4l2sink") and not find_device_holder(vloop):
        vloop_branch = f" ct. ! queue leaky=downstream max-size-buffers=2 ! v4l2sink device={vloop} sync=false async=false"

    desc = (
        f"{src_chain} ! queue leaky=downstream max-size-buffers=2 ! "
        f"videoconvert ! video/x-raw,format=YUY2 ! tee name=ct "
        f'ct. ! queue leaky=downstream max-size-buffers=2 ! '
        f'pipewiresink name=pwvcam mode=provide sync=false async=false client-name="BoringCapture Video" '
        f'stream-properties="props,media.class=Video/Source,media.role=Camera,node.driver=true,node.group=boringcapture-vcam,node.name=boringcapture_cam,node.description=BoringCapture-Camera"'
        f"{vloop_branch}"
    )
    pipe = gst.parse_launch(desc)
    loop = glib.MainLoop()
    rc = [0]

    def _on_err(_bus, msg):
        err, _dbg = msg.parse_error()
        config.log_event(f"Headless Hub stream error: {err.message}")
        rc[0] = 1
        loop.quit()

    bus = pipe.get_bus()
    bus.add_signal_watch()
    bus.connect("message::error", _on_err)

    def _quit(*_a):
        glib.idle_add(loop.quit)

    signal.signal(signal.SIGTERM, _quit)
    signal.signal(signal.SIGINT, _quit)
    if pipe.set_state(gst.State.PLAYING) == gst.StateChangeReturn.FAILURE:
        safe_teardown_gst(pipe)
        return 1
    config.log_event(f"Headless Hub active ({dev} {w}x{h}@{fps} -> BoringCapture Camera)")
    try:
        loop.run()
    finally:
        safe_teardown_gst(pipe)
    return rc[0]


class CaptureSession:
    """Embeddable MIT Python SDK context manager for headless HDMI capture automation."""

    def __init__(
        self,
        device: str | None = None,
        mode: str = "1080p30",
        codec_policy: str = "auto",
        test_pattern: bool = False,
        profile: str | None = None,
    ):
        self.device = device
        self.mode = mode
        self.codec_policy = codec_policy
        self.test_pattern = test_pattern
        self.profile = profile
        self._active = False

    def start(self) -> "CaptureSession":
        gi_env.ensure_gst()
        self._active = True
        return self

    def stop(self) -> None:
        self._active = False

    def __enter__(self) -> "CaptureSession":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()

    def snapshot_png(self, path: str | None = None, timeout_s: float = 4.0) -> tuple[bytes, int, int]:
        png_bytes, w, h = grab_frame_png(
            device=self.device, mode=self.mode, test_pattern=self.test_pattern,
            profile=self.profile, timeout_s=timeout_s,
        )
        if path:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "wb") as f:
                f.write(png_bytes)
        return (png_bytes, w, h)

    def scan_qr(self, timeout_s: float = 4.0) -> list[tuple[str, str]]:
        return scan_qr(device=self.device, mode=self.mode, test_pattern=self.test_pattern, timeout_s=timeout_s)

    def record(self, path: str, duration_s: float = 5.0, include_audio: bool = True) -> dict:
        return record_headless(
            out_path=path, duration_s=duration_s, device=self.device, mode=self.mode,
            codec_policy=self.codec_policy, test_pattern=self.test_pattern, include_audio=include_audio,
        )
