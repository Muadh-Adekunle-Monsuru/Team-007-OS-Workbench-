"""T01. Responsibility: verify the pass condition for T01 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t01(tmp_path):
    """Action: Submit W(250).

    Pass condition: One ID passes through Queued and Running to Completed.
    Timestamps are ordered.
    """
    check("T01", tmp_path)
