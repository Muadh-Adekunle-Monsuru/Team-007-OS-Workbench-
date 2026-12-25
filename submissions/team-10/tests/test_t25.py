"""T25. Responsibility: verify the pass condition for T25 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t25(tmp_path):
    """Experiment: Resource monitor

    Required evidence: Run 90 CPU jobs of 10,000 increments with three workers.
    Sample process CPU percentage and resident memory (RSS) in MiB before, during
    and after the workload. Include timestamps.
    """
    check("T25", tmp_path)
