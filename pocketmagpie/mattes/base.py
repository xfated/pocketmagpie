from collections.abc import Callable, Iterable
from typing import Annotated, Any, Literal, Self

from pydantic import Field, create_model, model_validator

from pocketmagpie.effects.base import Fraction
from pocketmagpie.keys import EASES_LISTED, Ease, eased
from pocketmagpie.state import State
from pocketmagpie.toolkit import Registry
from pocketmagpie.transitions.base import Pace, Window

MATTES = Registry("matte")
find = MATTES.find


SCATTER_COUNT = 16
UNSAVED_DEFAULTS: dict[str, Any] = {
    "reverse": False,
    "sequence": [],
    "together": 1,
    "layout": "grid",
    "count": SCATTER_COUNT,
    "ease": "linear",
    "way": "open",
    "from": 0,
    "to": 1,
}


class Pacing(State):
    ease: Annotated[
        Ease,
        Field(
            description=f"How the matte's opening eases over its window: {EASES_LISTED}"
        ),
    ] = "linear"
    way: Annotated[
        Literal["open", "close"],
        Field(
            description="open: black to white. close: runs the opening backwards, white to black."
        ),
    ] = "open"
    from_: Annotated[
        Fraction,
        Field(
            alias="from",
            description="Where in its opening the matte starts, 0 to 1: 0.5 starts half open.",
        ),
    ] = 0
    to: Annotated[
        Fraction,
        Field(
            description="Where in its opening the matte stops and holds, 0 to 1: 0.3 on a shape circle grows to 30% and stays."
        ),
    ] = 1

    @model_validator(mode="after")
    def _starts_before_it_stops(self) -> Self:
        if self.from_ >= self.to:
            raise ValueError(
                f"from {self.from_:g} must be less than to {self.to:g}. "
                "Fix: set from below to, and use way close to run backwards"
            )
        return self


def matte[F: Callable[..., str]](
    *, examples: list[dict[str, Any]], version: int = 1, **extra: Any
) -> Callable[[F], F]:
    def add(make: F) -> F:
        MATTES.register(examples=examples, version=version, **extra)(make)
        registered = MATTES[make.__name__]
        settings = create_model(make.__name__, __base__=(registered.settings, Pacing))

        def paced(
            on: Window,
            *given: Any,
            ease: Ease = "linear",
            way: Literal["open", "close"] = "open",
            from_: float = 0,
            to: float = 1,
            **named: Any,
        ) -> str:
            return make(on._replace(pace=Pace(ease, way, from_, to)), *given, **named)

        MATTES[make.__name__] = registered._replace(settings=settings, make=paced)
        return make

    return add


def check(name: str, settings: dict[str, Any]) -> dict[str, Any]:
    found = find(name)
    valid = found.settings.model_validate(settings).model_dump(mode="json")
    if settled := found.extra.get("settled"):
        settled(valid)
    return {
        key: value
        for key, value in valid.items()
        if key not in UNSAVED_DEFAULTS or UNSAVED_DEFAULTS[key] != value
    }


def grey_frames(on: Window, lum: str) -> str:
    black = f"color=c=black:s={on.width}x{on.height}:r={on.fps:.6f}"
    return f"{black},format=gray,trim=end_frame={on.frames},geq=lum='{lum}'"


def progress(on: Window) -> str:
    opened = f"N/{on.frames - 1}" if on.frames > 1 else "1"
    if on.pace == Pace():
        return opened
    ease, way, start, stop = on.pace
    along = opened if way == "open" else f"(1-{opened})"
    shaped = eased(ease, along)
    if isinstance(ease, list):
        shaped = f"min(1,max(0,{shaped}))"
    return f"({start:.6f}+({stop - start:.6f})*{shaped})"


def used_versions(names: Iterable[str]) -> dict[str, str]:
    return {f"mattes/{name}": str(find(name).version) for name in names}
