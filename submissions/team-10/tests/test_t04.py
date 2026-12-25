"""T04. Responsibility: verify the pass condition for T04 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t04(tmp_path):
    """Action: Run six W(300) jobs on one worker.

    Pass condition: All six finish. Peak running count is 1 and no execution
    intervals overlap.
    """
    check("T04", tmp_path)
