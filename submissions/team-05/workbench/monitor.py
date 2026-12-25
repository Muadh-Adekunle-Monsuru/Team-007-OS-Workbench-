"""Cross-platform process CPU % and resident memory (RSS) monitor for T25 and dashboard."""
from __future__ import annotations

import ctypes
import os
import resource
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from .models import utc_now_iso


def get_rss_mib() -> float:
    """Return current process resident set size (RSS) in MiB without spawning subprocesses."""
    if sys.platform == "darwin":
        try:
            libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")

            class _TimeValue(ctypes.Structure):
                _fields_ = [("seconds", ctypes.c_int), ("microseconds", ctypes.c_int)]

            class _MachTaskBasicInfo(ctypes.Structure):
                _fields_ = [
                    ("virtual_size", ctypes.c_uint64),
                    ("resident_size", ctypes.c_uint64),
                    ("resident_size_max", ctypes.c_uint64),
                    ("user_time", _TimeValue),
                    ("system_time", _TimeValue),
                    ("policy", ctypes.c_int),
                    ("suspend_count", ctypes.c_int),
                ]

            MACH_TASK_BASIC_INFO = 20
            task = libc.mach_task_self()
            info = _MachTaskBasicInfo()
            count = ctypes.c_uint(ctypes.sizeof(info) // 4)
            kr = libc.task_info(task, MACH_TASK_BASIC_INFO, ctypes.byref(info), ctypes.byref(count))
            if kr == 0 and info.resident_size > 0:
                return round(info.resident_size / (1024.0 * 1024.0), 3)
        except Exception:
            pass

    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        kib = int(line.split()[1])
                        return round(kib / 1024.0, 3)
        except Exception:
            pass

    # Portable fallback via getrusage (bytes on macOS, KiB on Linux)
    maxrss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return round(maxrss / (1024.0 * 1024.0), 3)
    return round(maxrss / 1024.0, 3)


def get_process_cpu_seconds() -> float:
    """Return cumulative user + system CPU time for the current process in seconds."""
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return ru.ru_utime + ru.ru_stime


class ProcessMonitor:
    """Samples process CPU percentage and RSS (MiB) with timestamps."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._prev_wall = time.monotonic()
        self._prev_cpu = get_process_cpu_seconds()

    def sample(self, phase: str = "live", origin_mono: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            now_wall = time.monotonic()
            now_cpu = get_process_cpu_seconds()
            dt_wall = now_wall - self._prev_wall
            dt_cpu = now_cpu - self._prev_cpu
            self._prev_wall = now_wall
            self._prev_cpu = now_cpu

        cpu_pct = round((dt_cpu / dt_wall) * 100.0, 2) if dt_wall > 1e-6 else 0.0
        rss_mib = get_rss_mib()
        rel_ms = round((now_wall - origin_mono) * 1000.0, 3) if origin_mono is not None else 0.0
        return {
            "timestamp": utc_now_iso(),
            "monotonic_ms": rel_ms,
            "phase": phase,
            "pid": os.getpid(),
            "cpu_percent": max(0.0, cpu_pct),
            "rss_mib": rss_mib,
            "process_cpu_s": round(now_cpu, 6),
        }


class WorkloadSampler:
    """Background sampler thread used during T25 to capture before/during/after snapshots."""

    def __init__(self, interval_s: float = 0.03, origin_mono: Optional[float] = None) -> None:
        self.interval_s = interval_s
        self.origin_mono = origin_mono if origin_mono is not None else time.monotonic()
        self._monitor = ProcessMonitor()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.samples: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    def record(self, phase: str) -> Dict[str, Any]:
        snap = self._monitor.sample(phase=phase, origin_mono=self.origin_mono)
        with self._lock:
            self.samples.append(snap)
        return snap

    def start_during(self) -> None:
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(self.interval_s):
                self.record("during")

        self._thread = threading.Thread(target=_loop, name="resource-sampler", daemon=True)
        self._thread.start()

    def stop_during(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
