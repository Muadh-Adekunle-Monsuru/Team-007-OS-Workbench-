"""Builds the single engine instance shared by the web server and the CLI."""

from .engine import Engine
from .resources import HANDLERS, RES, VALIDATORS
from .testcenter import TestCenter


def build():
    eng = Engine(HANDLERS, VALIDATORS)
    eng.on_stop.append(RES.close_files)
    return eng, TestCenter(eng)
