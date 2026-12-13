# SPDX-License-Identifier: MIT
"""GTK-free GStreamer media pipelines, GPL-free encoder ladder, and native snapshots/QR."""

from .encoders import (
    AudioEncoderSpec,
    EncoderSpec,
    iter_video_encoder_candidates,
    select_audio_encoder,
)
from .pipelines import safe_teardown_gst
from .snapshot import encode_bgra_to_png_native, extract_sample_bgra, scan_qr_from_bgra

__all__ = [
    "AudioEncoderSpec",
    "EncoderSpec",
    "encode_bgra_to_png_native",
    "extract_sample_bgra",
    "iter_video_encoder_candidates",
    "safe_teardown_gst",
    "scan_qr_from_bgra",
    "select_audio_encoder",
]
