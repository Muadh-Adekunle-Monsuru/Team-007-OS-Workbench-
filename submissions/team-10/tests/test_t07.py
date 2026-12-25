"""T07. Responsibility: verify the pass condition for T07 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t07(tmp_path):
    """Action: Leave the pool idle for 3 seconds, then submit W(100).

    Pass condition: Show a blocking wait in the trace or debugger and a wake-up on
    arrival. No polling loop.
    """
    check("T07", tmp_path)
