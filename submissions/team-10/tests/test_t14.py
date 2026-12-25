"""T14. Responsibility: verify the pass condition for T14 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t14(tmp_path):
    """Action: Send the integers 7 and 5 to a child process and read its sum over IPC.

    Pass condition: Show distinct parent and child PIDs, reply 12 and exit code 0.
    The parent collects the child’s status.
    """
    check("T14", tmp_path)
