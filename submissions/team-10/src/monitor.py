"""Process CPU and memory sampling, using the standard library only.

Owner: OBSERVABILIDAD.
Responsibility: sample process CPU percentage and resident memory (RSS).
Tests served: T25.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

from .jobs_model import clock


class _MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage")
    ]


def rss_mib() -> float:
    """Return the resident memory of this process in MiB."""
    if sys.platform == "win32":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.K32GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_MemoryCounters), ctypes.c_uint32]
        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        if not kernel.K32GetProcessMemoryInfo(
                kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return counters.WorkingSetSize / 2**20
    if sys.platform.startswith("linux"):
        with open("/proc/self/statm", encoding="ascii") as statm:
            return int(statm.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20
    output = subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())])
    return int(output) / 1024


class Monitor:
    """Samples in a background thread. 100 % CPU means one fully used core."""

    def __init__(self, interval: float = 0.1):
        self.phase = "before"
        self.samples: list[dict] = []
        self._interval = interval
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._last = (clock(), time.process_time())
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._done.wait(self._interval):
            self.sample()

    def sample(self) -> None:
        with self._lock:
            now, cpu = clock(), time.process_time()
            elapsed = now - self._last[0]
            if elapsed < self._interval / 2:
                return  # Too short for the CPU clock resolution.
            percent = 100 * (cpu - self._last[1]) / elapsed
            self._last = (now, cpu)
            self.samples.append({
                "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "phase": self.phase, "cpu_percent": round(percent, 1),
                "rss_mib": round(rss_mib(), 2)})

    def enter(self, phase: str) -> None:
        self.sample()
        self.phase = phase

    def stop(self) -> list[dict]:
        self._done.set()
        self._thread.join()
        self.sample()
        return self.samples
