"""T24. Responsibility: verify the pass condition for T24 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t24(tmp_path):
    """Experiment: Fault injection

    Required evidence: Submit success, error, success twice. Verify four sums of 12
    and two exits with code 2. Resource usage returns to zero.
    """
    check("T24", tmp_path)
