"""CPU and memory use of this process."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

import psutil


class ResourceMonitor:
    """Samples the process on its own thread until stopped.

    CPU percent is CPU time used divided by wall time since the previous sample,
    so 100 means one logical CPU was fully busy. The operating system updates CPU
    time in steps (about 15.6 ms on Windows), so single samples are coarse; use
    cpu_seconds over a whole phase for a steadier number.
    """

    def __init__(self, clock_ms, interval_s=0.05):
        self.samples = []
        self._clock_ms = clock_ms
        self._interval = interval_s
        self._process = psutil.Process()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="resource-monitor", daemon=True)

    def _cpu_seconds(self):
        times = self._process.cpu_times()
        return times.user + times.system

    def _run(self):
        last_cpu, last_wall = self._cpu_seconds(), time.perf_counter()
        while not self._stop.is_set():
            time.sleep(self._interval)
            cpu, wall = self._cpu_seconds(), time.perf_counter()
            self.samples.append({
                "utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "t_ms": self._clock_ms(),
                "cpu_percent": round(100 * (cpu - last_cpu) / (wall - last_wall), 1),
                "cpu_seconds": round(cpu, 4),
                "rss_mib": round(self._process.memory_info().rss / 2**20, 2)})
            last_cpu, last_wall = cpu, wall

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()
