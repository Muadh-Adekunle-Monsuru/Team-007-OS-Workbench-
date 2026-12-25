import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench.engine import STOPPED, Config, Engine  # noqa: E402


@pytest.fixture
def make(tmp_path):
    made = []

    def build(**cfg):
        e = Engine(tmp_path, Config(**cfg))
        made.append(e)
        return e

    yield build
    for e in made:
        e.release_all()
        e.request_stop()
        assert e.wait_stopped(10) and e.state == STOPPED
