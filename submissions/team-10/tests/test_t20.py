"""T20. Responsibility: verify the pass condition for T20 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t20(tmp_path):
    """Experiment: Deadlock

    Required evidence: Request A and B in opposite orders. Synchronize after the
    first lock, then use a 200 ms timeout on the second to break circular wait. Show
    both jobs finishing under a common lock order.
    """
    check("T20", tmp_path)
