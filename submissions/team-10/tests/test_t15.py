"""T15. Responsibility: verify the pass condition for T15 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t15(tmp_path):
    """Action: Make the helper exit with code 2. Then run the T14 request again.

    Pass condition: Only the first job fails. Record its exit code, release its
    resources and return 12 for the next job without restarting the service.
    """
    check("T15", tmp_path)
