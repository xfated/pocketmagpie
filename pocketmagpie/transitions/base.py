from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie.toolkit import Registry, Tool


class Window(NamedTuple):
    width: int
    height: int
    fps: float
    frames: int
    cache: Path


TRANSITIONS = Registry("transition")


def transition(
    *, examples: list[dict[str, Any]], needs_overlap: bool, version: int = 1
) -> Callable[[Callable[..., str]], Callable[..., str]]:
    return TRANSITIONS.register(
        examples=examples, version=version, needs_overlap=needs_overlap
    )


def find(name: str) -> Tool:
    return TRANSITIONS.find(name)
