"""T18. Responsibility: verify the pass condition for T18 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t18(tmp_path):
    """Action: With one worker, hold one job running and queue two. Request graceful
    stop, submit another job, then release.

    Pass condition: Reject the new job. Drain all three accepted jobs, join workers
    and close files. Show zero waiting and running jobs in the final log.
    """
    check("T18", tmp_path)
