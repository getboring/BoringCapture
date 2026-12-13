# SPDX-License-Identifier: MIT
"""Module entrypoint for `python3 -m boringcapture`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
