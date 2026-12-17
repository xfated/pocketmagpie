from pathlib import Path
from typing import NamedTuple

from pocketmagpie.toolkit import Registry


class Window(NamedTuple):
    width: int
    height: int
    fps: float
    frames: int
    cache: Path


TRANSITIONS = Registry("transition")
transition = TRANSITIONS.register
find = TRANSITIONS.find
