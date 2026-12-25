"""T06. Responsibility: verify the pass condition for T06 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t06(tmp_path):
    """Action: Set capacity to 2. Hold one running job, then submit three more waits.

    Pass condition: Two jobs queue. Reject the third with a queue-full reason.
    Release the gate and finish all three accepted jobs.
    """
    check("T06", tmp_path)
