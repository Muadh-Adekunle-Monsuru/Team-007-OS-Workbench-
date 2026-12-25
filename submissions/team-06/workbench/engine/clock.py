"""One monotonic clock for every measurement in the system."""
import time

_T0 = time.monotonic_ns()


def now_ms() -> float:
    """Milliseconds since the process started, from a monotonic clock."""
    return (time.monotonic_ns() - _T0) / 1e6
