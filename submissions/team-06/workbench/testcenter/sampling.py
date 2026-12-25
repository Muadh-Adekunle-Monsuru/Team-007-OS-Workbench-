"""Measure this process's CPU use and resident memory with psutil."""
import threading
import time

import psutil

from ..engine import now_ms

_PROC = psutil.Process()


def process_cpu_s():
    """User + system CPU seconds used by this process (all threads)."""
    return time.process_time()


class Meter:
    """CPU percentage between two calls. 100% means one full CPU core."""

    def __init__(self):
        self._cpu, self._t = process_cpu_s(), now_ms()

    def read(self):
        cpu, t = process_cpu_s(), now_ms()
        span = t - self._t
        percent = 100 * (cpu - self._cpu) * 1000 / span if span > 0 else 0.0
        self._cpu, self._t = cpu, t
        return {"t_ms": round(t, 3), "wall": round(time.time(), 3), "interval_ms": round(span, 3),
                "cpu_percent": round(percent, 1), "rss_mib": round(_PROC.memory_info().rss / 1048576, 2)}


class ProcessSampler:
    """Samples at a fixed interval on its own thread until stopped."""

    def __init__(self, interval_s, on_sample=None):
        self._interval, self._on_sample = interval_s, on_sample
        self._stop = threading.Event()
        self._samples = []
        self._thread = threading.Thread(target=self._loop, name="sampler", daemon=True)

    def start(self):
        self._thread.start()

    def _loop(self):
        meter = Meter()
        while not self._stop.wait(self._interval):
            sample = meter.read()
            if self._on_sample:
                self._on_sample(sample)
            else:
                self._samples.append(sample)

    def stop(self):
        self._stop.set()
        self._thread.join()
        return self._samples
