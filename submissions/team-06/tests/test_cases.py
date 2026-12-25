"""Every published case, run through the real engine by the real Test Center."""
import json

import pytest

from workbench.testcenter.cases import CASES
from workbench.testcenter.e26 import E26
from workbench.testcenter.runner import TestCenter as Center


@pytest.fixture(scope="module")
def center(tmp_path_factory):
    from workbench.engine import Engine
    folder = tmp_path_factory.mktemp("cases")
    e = Engine(folder)
    yield Center(e, folder)
    e.start_run()
    e.request_stop()
    assert e.wait_stopped(10)


def test_all_25_cases_exist():
    assert list(CASES) == [f"T{i:02d}" for i in range(1, 26)]


@pytest.mark.parametrize("test_id", [*CASES, *E26])
def test_case(center, test_id):
    r = center.run_one(test_id)
    assert r["result"] == "pass", json.dumps([c for c in r["checks"] if not c["ok"]], indent=1)
    name = r["trace"].split("#")[0]
    assert (center.folder / name).stat().st_size > 0
