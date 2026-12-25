"""T23. Responsibility: verify the pass condition for T23 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t23(tmp_path):
    """Experiment: Memory budget

    Required evidence: Hold 6 MiB of an 8 MiB simulated budget. A 4 MiB job waits
    and a 9 MiB request is rejected. Release the first job. The waiting job
    completes and usage returns to zero.
    """
    check("T23", tmp_path)
