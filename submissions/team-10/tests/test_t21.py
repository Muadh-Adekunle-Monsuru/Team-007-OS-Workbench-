"""T21. Responsibility: verify the pass condition for T21 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t21(tmp_path):
    """Experiment: Scaling

    Required evidence: Repeat T17 with 1, 2, 4 and 8 workers. Show 12 raw runs and
    four median rows. Explain why eight workers may yield less than eightfold
    speedup.
    """
    check("T21", tmp_path)
