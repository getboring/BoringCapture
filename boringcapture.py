#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Development entrypoint wrapper for BoringCapture (delegates to boringcapture.cli:main)."""

import sys

from boringcapture.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
