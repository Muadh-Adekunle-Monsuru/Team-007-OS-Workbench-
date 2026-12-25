"""T13. Responsibility: verify the pass condition for T13 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t13(tmp_path):
    """Action: Launch two jobs together. One requests resources A then B, the other B
    then A. Hold both for 50 ms. Repeat 10 times.

    Pass condition: Always acquire locks in the same global order. Log acquisition
    and release. Both jobs finish in every round within 5 seconds per round.
    """
    check("T13", tmp_path)
