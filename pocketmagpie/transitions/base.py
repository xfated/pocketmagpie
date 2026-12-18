from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import Field

from pocketmagpie.state import Seconds, State
from pocketmagpie.toolkit import Registry

CUT = "cut"
type Align = Literal["centre", "before", "after"]


class Window(NamedTuple):
    width: int
    height: int
    fps: float
    frames: int
    cache: Path


class Then(State):
    transition: str = CUT
    length: Seconds | None = Field(default=None, gt=0)
    align: Align = "centre"
    settings: dict[str, Any] = Field(default_factory=dict)


TRANSITIONS = Registry("transition")
find = TRANSITIONS.find


def transition[F: Callable[..., str]](
    *, examples: list[dict[str, Any]], version: int = 1, needs_overlap: bool = True
) -> Callable[[F], F]:
    def add(make: F) -> F:
        return TRANSITIONS.register(
            examples=examples, version=version, needs_overlap=needs_overlap
        )(make)

    return add


def needs_overlap(name: str) -> bool:
    return bool(find(name).extra["needs_overlap"])


def cut_frame(frames: int) -> int:
    return frames // 2


def check(name: str, settings: dict[str, Any]) -> dict[str, Any]:
    return find(name).settings.model_validate(settings).model_dump(mode="json")


def graph(then: Then, on: Window) -> str:
    found = find(then.transition)
    return str(found.make(on, **dict(found.settings.model_validate(then.settings))))
