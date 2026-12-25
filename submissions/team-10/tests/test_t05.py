"""T05. Responsibility: verify the pass condition for T05 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t05(tmp_path):
    """Action: Run six W(300) jobs on three workers.

    Pass condition: Peak running count reaches 3 and never exceeds it. All six
    finish.
    """
    check("T05", tmp_path)
