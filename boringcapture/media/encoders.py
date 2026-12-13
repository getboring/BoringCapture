# SPDX-License-Identifier: MIT
"""100% GPL-free and libgstlibav-free GStreamer video & audio encoder selection.

Video ladder (auto policy):
  1. Hardware H.264 (LGPL): vah264enc (kbps) / nvh264enc / v4l2h264enc -> .mp4
  2. Cisco OpenH264 (BSD-2-Clause): openh264enc (bps) -> .mp4
  3. VP8 Realtime (LGPL / BSD-3-Clause libvpx): vp8enc deadline=1 (bps) -> .mkv
  4. Universal Lossless/Low-CPU MJPEG (LGPL / BSD libjpeg-turbo):
     - passthrough jpegparse (0% transcode CPU) for MJPEG ring buffer -> .mkv
     - jpegenc quality=85 ! jpegparse for decoded raw frames -> .mkv

When codec_policy == "royalty-free", H.264 tiers (#1 and #2) are skipped so
recordings use strictly royalty-free VP8/MJPEG + Opus (.mkv).

Audio encoder:
  - opusenc (gstreamer1.0-plugins-base, BSD-3-Clause libopus, zero libavcodec/GPL
    linkage, links directly into both mp4mux and matroskamux without opusparse).
"""

from dataclasses import dataclass

from .. import gi_env


@dataclass(frozen=True)
class EncoderSpec:
    name: str
    label: str
    gst_chain: str
    elements: tuple[str, ...]
    input_caps_kind: str  # "raw" or "jpeg"
    raw_fmt: str          # "NV12", "I420", or "JPEG"
    container_ext: str    # "mp4" or "mkv"
    mux_chain: str        # e.g. "mp4mux name=mux faststart=true"
    license_id: str


@dataclass(frozen=True)
class AudioEncoderSpec:
    name: str
    label: str
    gst_chain: str
    elements: tuple[str, ...]
    license_id: str


def _has_elements(*names: str) -> bool:
    _, gst = gi_env.ensure_gst()
    return all(gst.ElementFactory.find(n) is not None for n in names)


def iter_video_encoder_candidates(
    prefer_hw: bool = True,
    source_is_mjpeg: bool = False,
    codec_policy: str = "auto",
    bitrate_kbps: int = 8000,
    container_hint: str | None = None,
) -> list[EncoderSpec]:
    """Return ordered, verified-installed GPL-free video encoder candidates.

    Callers should iterate and verify `set_state(PLAYING)` succeeds so stub
    packages (e.g. Fedora `noopenh264`) automatically step down to the next tier.
    """
    candidates: list[EncoderSpec] = []
    policy = (codec_policy or "auto").strip().lower()
    want_ext = container_hint.lstrip(".").lower() if container_hint else None
    bps = int(bitrate_kbps) * 1000

    # Tier 1 & 2: H.264 (skipped under royalty-free policy or explicit .mkv request)
    if policy != "royalty-free" and want_ext != "mkv":
        if prefer_hw:
            if source_is_mjpeg and _has_elements("vajpegdec", "vapostproc", "vah264enc", "h264parse", "mp4mux"):
                candidates.append(EncoderSpec(
                    name="vah264enc",
                    label="VA-API H.264",
                    gst_chain="vajpegdec ! vapostproc ! video/x-raw,format=NV12 ! vah264enc bitrate=12000 ! h264parse",
                    elements=("vajpegdec", "vapostproc", "vah264enc", "h264parse", "mp4mux"),
                    input_caps_kind="jpeg",
                    raw_fmt="NV12",
                    container_ext="mp4",
                    mux_chain="mp4mux name=mux faststart=true",
                    license_id="LGPL",
                ))
            elif (not source_is_mjpeg) and _has_elements("vah264enc", "h264parse", "mp4mux"):
                candidates.append(EncoderSpec(
                    name="vah264enc",
                    label="VA-API H.264",
                    gst_chain="videoconvert ! video/x-raw,format=NV12 ! vah264enc bitrate=12000 ! h264parse",
                    elements=("videoconvert", "vah264enc", "h264parse", "mp4mux"),
                    input_caps_kind="raw",
                    raw_fmt="NV12",
                    container_ext="mp4",
                    mux_chain="mp4mux name=mux faststart=true",
                    license_id="LGPL",
                ))
            if (not source_is_mjpeg) and _has_elements("nvh264enc", "h264parse", "mp4mux"):
                candidates.append(EncoderSpec(
                    name="nvh264enc",
                    label="NVENC H.264",
                    gst_chain="videoconvert ! video/x-raw,format=NV12 ! nvh264enc bitrate=12000 ! h264parse",
                    elements=("videoconvert", "nvh264enc", "h264parse", "mp4mux"),
                    input_caps_kind="raw",
                    raw_fmt="NV12",
                    container_ext="mp4",
                    mux_chain="mp4mux name=mux faststart=true",
                    license_id="LGPL",
                ))
            if (not source_is_mjpeg) and _has_elements("v4l2h264enc", "h264parse", "mp4mux"):
                candidates.append(EncoderSpec(
                    name="v4l2h264enc",
                    label="V4L2 H.264",
                    gst_chain="videoconvert ! video/x-raw,format=NV12 ! v4l2h264enc ! h264parse",
                    elements=("videoconvert", "v4l2h264enc", "h264parse", "mp4mux"),
                    input_caps_kind="raw",
                    raw_fmt="NV12",
                    container_ext="mp4",
                    mux_chain="mp4mux name=mux faststart=true",
                    license_id="LGPL",
                ))

        # Tier 2: Cisco OpenH264 (BSD-2-Clause, bitrate in bps)
        if _has_elements("openh264enc", "h264parse", "mp4mux"):
            prefix = "jpegdec ! videoconvert" if source_is_mjpeg else "videoconvert"
            req_els = ("jpegdec", "videoconvert", "openh264enc", "h264parse", "mp4mux") if source_is_mjpeg else ("videoconvert", "openh264enc", "h264parse", "mp4mux")
            if _has_elements(*req_els):
                candidates.append(EncoderSpec(
                    name="openh264enc",
                    label="OpenH264",
                    gst_chain=f"{prefix} ! video/x-raw,format=I420 ! openh264enc bitrate={bps} ! h264parse",
                    elements=req_els,
                    input_caps_kind="jpeg" if source_is_mjpeg else "raw",
                    raw_fmt="I420",
                    container_ext="mp4",
                    mux_chain="mp4mux name=mux faststart=true",
                    license_id="BSD",
                ))

    # Tier 3: VP8 Realtime (LGPL / BSD-3-Clause libvpx, target-bitrate in bps) -> .mkv
    if want_ext != "mp4":
        prefix = "jpegdec ! videoconvert" if source_is_mjpeg else "videoconvert"
        req_els = ("jpegdec", "videoconvert", "vp8enc", "matroskamux") if source_is_mjpeg else ("videoconvert", "vp8enc", "matroskamux")
        if _has_elements(*req_els):
            candidates.append(EncoderSpec(
                name="vp8enc",
                label="VP8 (Royalty-Free)",
                gst_chain=f"{prefix} ! video/x-raw,format=I420 ! vp8enc deadline=1 target-bitrate={bps} threads=4",
                elements=req_els,
                input_caps_kind="jpeg" if source_is_mjpeg else "raw",
                raw_fmt="I420",
                container_ext="mkv",
                mux_chain="matroskamux name=mux",
                license_id="LGPL",
            ))

        # Tier 4: Zero-CPU Lossless MJPEG Passthrough (replay) or jpegenc (raw) -> .mkv
        if source_is_mjpeg and _has_elements("jpegparse", "matroskamux"):
            candidates.append(EncoderSpec(
                name="mjpeg-passthrough",
                label="Lossless MJPEG",
                gst_chain="identity",
                elements=("jpegparse", "matroskamux"),
                input_caps_kind="jpeg",
                raw_fmt="JPEG",
                container_ext="mkv",
                mux_chain="matroskamux name=mux",
                license_id="LGPL",
            ))
        elif (not source_is_mjpeg) and _has_elements("jpegenc", "jpegparse", "matroskamux"):
            candidates.append(EncoderSpec(
                name="jpegenc",
                label="MJPEG",
                gst_chain="videoconvert ! jpegenc quality=85 ! jpegparse",
                elements=("videoconvert", "jpegenc", "jpegparse", "matroskamux"),
                input_caps_kind="raw",
                raw_fmt="I420",
                container_ext="mkv",
                mux_chain="matroskamux name=mux",
                license_id="LGPL",
            ))

    return candidates


def select_audio_encoder() -> AudioEncoderSpec | None:
    """Return universal royalty-free Opus audio encoder (zero libgstlibav/GPL linkage)."""
    if _has_elements("audioconvert", "opusenc"):
        return AudioEncoderSpec(
            name="opusenc",
            label="Opus",
            gst_chain="audioconvert ! opusenc bitrate=128000",
            elements=("audioconvert", "opusenc"),
            license_id="LGPL",
        )
    return None
