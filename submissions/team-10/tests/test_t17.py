"""T17. Responsibility: verify the pass condition for T17 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t17(tmp_path):
    """Action: Run the benchmark below with 1, 2 and 4 workers. Repeat each setting
    three times.

    Pass condition: Export nine raw runs and one summary row per setting. Each run
    completes the same 12 jobs. Explain one measured difference.
    """
    check("T17", tmp_path)
