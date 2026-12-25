"""T02. Responsibility: verify the pass condition for T02 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t02(tmp_path):
    """Action: Submit W(−1), then W(100).

    Pass condition: Reject the negative value with a reason. Only the valid job
    enters the queue and completes.
    """
    check("T02", tmp_path)
