"""Shared helper. Responsibility: run one Test Center case and assert it passed."""

from src.testcases import register_all
from src.testcenter import TestCenter


def check(test_id, out_dir):
    result = register_all(TestCenter(out_dir)).run([test_id])[0]
    assert result["passed"], result["observed"]
