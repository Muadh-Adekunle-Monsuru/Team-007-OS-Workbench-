"""E26. Responsibility: check that every individual experiment can be measured."""

import pytest

from src.experiments import EXPERIMENTS, run

VALUES = {"T19": 10, "T20": 50, "T21": 8, "T22": 4, "T23": 10, "T24": 2, "T25": 2}


@pytest.mark.parametrize("experiment", sorted(EXPERIMENTS))
def test_e26(experiment, tmp_path):
    """Individual notes are private and must not be committed.

    Brief: Each member chooses a different case from T19–T25. Change one factor and
    take two measurements. Submit a personal note with your name, prediction,
    controlled conditions, two values with units, trace location, interpretation and
    one limitation. Include it in the team package and explain your finding in 30
    seconds during the demo.
    """
    result = run(experiment, VALUES[experiment], tmp_path)
    assert result["measured"] and result["trace"]
