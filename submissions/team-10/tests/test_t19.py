"""T19. Responsibility: verify the pass condition for T19 only.

The scenario is in src/testcases.py, which the Test Center uses too.
"""

from .support import check


def test_t19(tmp_path):
    """Experiment: Race condition

    Required evidence: Two threads increment a counter 100 times each. Use barriers
    to force both to read the same old value in the unlocked run. Show lost updates.
    Repeat with a lock and obtain 200.
    """
    check("T19", tmp_path)
