#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a standalone single-file executable `dist/boringcapture` using Python stdlib zipapp."""

import os
import shutil
import stat
import tempfile
import zipapp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG_SRC = os.path.join(ROOT, "boringcapture")
DIST_DIR = os.path.join(ROOT, "dist")
OUT_BIN = os.path.join(DIST_DIR, "boringcapture")


def build() -> str:
    os.makedirs(DIST_DIR, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="boringcapture_zipapp_") as stage:
        dst_pkg = os.path.join(stage, "boringcapture")
        shutil.copytree(
            PKG_SRC,
            dst_pkg,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.tmp"),
        )
        zipapp.create_archive(
            stage,
            target=OUT_BIN,
            interpreter="/usr/bin/env python3",
            main="boringcapture.cli:main",
            compressed=True,
        )
    st = os.stat(OUT_BIN)
    os.chmod(OUT_BIN, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return OUT_BIN


if __name__ == "__main__":
    out = build()
    print(f"[build_single_file] Built standalone executable: {out} ({os.path.getsize(out)} bytes)")
