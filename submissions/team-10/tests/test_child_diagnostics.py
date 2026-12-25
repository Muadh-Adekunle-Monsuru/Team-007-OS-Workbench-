"""Child process startup and timeout diagnostics."""

import subprocess

from src.jobs_model import JobState
from src.platform import Platform


def test_helper_start_failure_is_recorded(monkeypatch, tmp_path):
    platform = Platform("startup-error", tmp_path / "startup.jsonl")

    def fail_start(*_args, **_kwargs):
        raise FileNotFoundError("helper executable unavailable")

    monkeypatch.setattr("src.jobs.subprocess.Popen", fail_start)
    job = platform.scheduler.submit("child", {"a": 7, "b": 5})
    assert platform.scheduler.wait_idle(timeout=5)

    event = next(
        item for item in platform.log.read_all()
        if item["event"] == "child_start_failed" and item["job"] == job.id
    )
    assert job.state is JobState.FAILED
    assert "helper executable unavailable" in event["error"]
    assert "helper executable unavailable" in job.error
    platform.close()


def test_child_timeout_is_logged_and_reaped(monkeypatch, tmp_path):
    class TimedOutChild:
        pid = 123456

        def __init__(self):
            self.returncode = None
            self.killed = False
            self.reaped = False

        def communicate(self, _input=None, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired("child_sum.py", timeout)
            self.reaped = True
            return "", "x" * 700

        def kill(self):
            self.killed = True
            self.returncode = -9

        def poll(self):
            return self.returncode

    platform = Platform("timeout", tmp_path / "timeout.jsonl")
    child = TimedOutChild()
    monkeypatch.setattr("src.jobs.subprocess.Popen", lambda *_args, **_kwargs: child)
    job = platform.scheduler.submit("child", {"a": 7, "b": 5})
    assert platform.scheduler.wait_idle(timeout=5)

    event = next(
        item for item in platform.log.read_all()
        if item["event"] == "child_exited" and item["job"] == job.id
    )
    assert job.state is JobState.FAILED
    assert "timed out" in job.error
    assert child.killed and child.reaped
    assert event["timed_out"] is True
    assert event["exit_code"] == -9
    assert event["stderr"] == "x" * 500
    platform.close()
