"""T16. Responsibility: verify the pass condition for T16 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t16(tmp_path):
    """Action: Set a budget of 4 logical units. Hold a 3-unit job. Submit a 2-unit job
    and a 5-unit job. Release the first job.

    Pass condition: The 2-unit job waits, then runs. Reject the 5-unit request as
    impossible. Usage stays between 0 and 4 and returns to 0.
    """
    check("T16", tmp_path)
