"""T12. Responsibility: verify the pass condition for T12 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t12(tmp_path):
    """Action: Submit 30 file jobs. Each appends one JSON line containing its ID and
    the text “OK” to the same file.

    Pass condition: Parse the file after completion. Exactly 30 valid records match
    the accepted IDs, with no missing, duplicated or mixed lines.
    """
    check("T12", tmp_path)
