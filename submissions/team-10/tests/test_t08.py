"""T08. Responsibility: verify the pass condition for T08 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t08(tmp_path):
    """Action: Use 100 slots. Two clients each send 50 tagged W(10) jobs concurrently.

    Pass condition: Match all 100 distinct client tags to 100 completions. No job is
    lost or executed twice.
    """
    check("T08", tmp_path)
