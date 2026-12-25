"""T09. Responsibility: verify the pass condition for T09 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t09(tmp_path):
    """Action: Hold dispatch. Queue A, B, C in order with priorities 3, 1, 2. Release.

    Pass condition: FCFS starts A, B, C. Show the dispatch log, including
    priorities.
    """
    check("T09", tmp_path)
