"""The published test cases T01-T25 and the E26 lab."""
from . import experiments, recovery, scheduling  # noqa: F401  (importing registers the cases)
from .base import CASES

ALL = dict(sorted(CASES.items()))
