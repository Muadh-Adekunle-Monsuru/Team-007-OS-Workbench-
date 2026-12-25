"""T10. Responsibility: verify the pass condition for T10 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t10(tmp_path):
    """Action: Use priority mode. Hold A at priority 3. Queue B, C, D at priorities 2,
    1, 1. Release A.

    Pass condition: A finishes first. Dispatch C, D, B in that order. C precedes D
    because it arrived earlier.
    """
    check("T10", tmp_path)
