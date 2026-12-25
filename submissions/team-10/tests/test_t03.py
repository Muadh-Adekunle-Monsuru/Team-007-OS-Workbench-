"""T03. Responsibility: verify the pass condition for T03 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t03(tmp_path):
    """Action: Submit 20 jobs of type W(50).

    Pass condition: All 20 accepted IDs are distinct and each has one terminal
    record.
    """
    check("T03", tmp_path)
