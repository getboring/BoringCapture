# Security Policy

## Attack Surface

BoringCapture is a **100% local Linux desktop & CLI application**:
- **Zero network listeners** and **zero outbound telemetry or update checks**.
- **Zero `pip` third-party packages** in the supply chain.
- Optional integrations (`adb`, `notify-send`) are invoked strictly with explicit argument lists (`shell=False`) and gracefully disabled when not installed.

## Reporting a Vulnerability

If you discover a security issue (for example, in `udev` rules, CLI argument handling, or GStreamer pipeline string construction), please open a private security advisory on GitHub at `https://github.com/getboring/BoringCapture/security/advisories/new` or open an issue if non-sensitive.
