# SPDX-License-Identifier: MIT
"""Bounded recovery backoff and safe process instance management."""

import os
import signal
import time


class RecoveryBackoff:
    """Bounded retry burst adapted from SaltedByte/TackleCast (MIT).

    Delays 3s -> 6s -> 12s, then waits for explicit retry or USB replug.
    A continuous 60s healthy run earns a fresh retry budget.
    """

    DELAYS = (3.0, 6.0, 12.0)

    def __init__(self):
        self.attempts = 0
        self.next_attempt = None
        self.healthy_since = None

    def failed(self, now: float):
        self.healthy_since = None
        if self.next_attempt is None and self.attempts < len(self.DELAYS):
            self.next_attempt = now + self.DELAYS[self.attempts]

    def take_ready(self, now: float) -> bool:
        if self.next_attempt is not None and now >= self.next_attempt:
            self.next_attempt = None
            self.attempts += 1
            return True
        return False

    def healthy(self, now: float):
        self.next_attempt = None
        if self.healthy_since is None:
            self.healthy_since = now
        elif (now - self.healthy_since) >= 60.0:
            self.attempts = 0

    def exhausted(self) -> bool:
        return self.attempts >= len(self.DELAYS) and self.next_attempt is None

    def reset(self):
        self.attempts = 0
        self.next_attempt = None
        self.healthy_since = None


def _ancestor_pids() -> set[int]:
    anc = set()
    cur = os.getpid()
    while cur > 1 and cur not in anc:
        anc.add(cur)
        try:
            stat = open(f"/proc/{cur}/stat", encoding="utf-8").read()
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
            cur = ppid
        except Exception:
            break
    return anc


def _matches_boringcapture_cmdline(parts: list[str]) -> bool:
    if not parts:
        return False
    target_names = {"boringcapture", "boringcapture.py", "hdmi_capture.py", "hdmi-capture.py", "hdmi-view"}
    b0 = os.path.basename(parts[0])
    b1 = os.path.basename(parts[1]) if len(parts) > 1 else ""
    if b0 in target_names:
        return True
    if b0.startswith("python"):
        if b1 in target_names:
            return True
        if b1 == "-m" and len(parts) > 2 and parts[2].split(".")[0] == "boringcapture":
            return True
    return False


def stop_existing_instances() -> int:
    """Gracefully stop running BoringCapture instances (SIGTERM -> SIGKILL) without touching ancestors."""
    skip = _ancestor_pids()
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid in skip:
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            raw = open(f"/proc/{pid}/cmdline", "rb").read()
            parts = [p.decode("utf-8", errors="ignore") for p in raw.split(b"\0") if p]
            if _matches_boringcapture_cmdline(parts):
                pids.append(pid)
        except OSError:
            continue
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + 4.5
    alive = list(pids)
    while time.time() < deadline and alive:
        still = []
        for pid in alive:
            try:
                os.kill(pid, 0)
                still.append(pid)
            except OSError:
                pass
        alive = still
        if alive:
            time.sleep(0.1)
    for pid in alive:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if alive:
        time.sleep(0.2)
    return len(pids)
