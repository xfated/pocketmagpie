from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self

from pydantic import Field, create_model, model_validator

from pocketmagpie.effects.base import Fraction, Mask
from pocketmagpie.keys import EASES_THAT_STAY_LISTED, EaseThatStays, eased
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at
from pocketmagpie.toolkit import Registry
from pocketmagpie.transitions.base import Pace, Window

if TYPE_CHECKING:
    from pocketmagpie.insets import Inset
    from pocketmagpie.song import Beats

MATTES = Registry("matte")
find = MATTES.find


SCATTER_COUNT = 16
STRIP_SHARE = 0.3
PACE = Pace()
PACING = ("ease", "way", "from", "to")
UNSAVED_DEFAULTS: dict[str, Any] = {
    "dilate": 0,
    "grow": False,
    "reverse": False,
    "sequence": [],
    "together": 1,
    "stretch": 1,
    "strips": 1,
    "strip_share": STRIP_SHARE,
    "layout": "grid",
    "count": SCATTER_COUNT,
    "ease": PACE.ease,
    "way": PACE.way,
    "from": PACE.from_,
    "to": PACE.to,
}


class Pacing(State):
    ease: Annotated[
        EaseThatStays,
        Field(
            description=f"How the matte's opening eases over its window: {EASES_THAT_STAY_LISTED}"
        ),
    ] = "linear"
    way: Annotated[
        Literal["open", "close"],
        Field(
            description="open: black to white. close: runs the opening backwards, white to black."
        ),
    ] = PACE.way
    from_: Annotated[
        Fraction,
        Field(
            alias="from",
            description="How far open the matte is when the window starts, 0 to 1. The same as to: it stands still. Tiles: the share of tiles already open.",
        ),
    ] = PACE.from_
    to: Annotated[
        Fraction,
        Field(
            description="How far open it gets by the end of the window, then holds, 0 to 1. Tiles: the share of tiles that open."
        ),
    ] = PACE.to

    @model_validator(mode="after")
    def _starts_before_it_stops(self) -> Self:
        if self.from_ > self.to:
            raise ValueError(
                f"from {self.from_:g} must not be more than to {self.to:g}. "
                "Fix: swap them, and use way close to run backwards"
            )
        return self


def refuse_gone_before_it_lands(lands: Seconds, until: Seconds | None) -> None:
    if until is not None and until <= lands:
        raise ValueError(
            f"until {until:g} must be after lands {lands:g}. "
            "Fix: a later until, or leave it out"
        )


def landing_slots(
    listed: list[dict[str, Any]], starts: Seconds, fps: float
) -> list[int]:
    begins = frame_at(starts, fps)
    return sorted({max(frame_at(each["lands"], fps) - begins, 0) for each in listed})


def landing_problem(
    listed: list[dict[str, Any]], inset: "Inset", fps: float, what: str
) -> str | None:
    for number, each in enumerate(listed, 1):
        if frame_at(each["lands"], fps) >= frame_at(inset.to, fps):
            return (
                f"{what} {number} lands at {each['lands']:g} s, which is not before "
                f"the inset's end ({inset.to:g} s). Fix: land it earlier, or end "
                "the inset later"
            )
        lands = max(frame_at(each["lands"], fps), frame_at(inset.from_, fps))
        if "until" in each and frame_at(each["until"], fps) <= lands:
            return (
                f"{what} {number} goes at {each['until']:g} s, which is not after it "
                "lands. Fix: a later until, or leave it out"
            )
    return None


def refuse_pacing(settings: dict[str, Any], because: str) -> None:
    for name in PACING:
        if settings[name] != UNSAVED_DEFAULTS[name]:
            raise ValueError(
                f"{because}, so {name} would change nothing. Fix: leave the pace out"
            )


def matte[F: Callable[..., str]](
    *,
    examples: list[dict[str, Any]],
    version: int = 1,
    unsaved: dict[str, Any] | None = None,
    **extra: Any,
) -> Callable[[F], F]:
    def add(make: F) -> F:
        MATTES.register(
            examples=examples,
            version=version,
            unsaved=UNSAVED_DEFAULTS | (unsaved or {}),
            **extra,
        )(make)
        registered = MATTES[make.__name__]
        settings = create_model(make.__name__, __base__=(registered.settings, Pacing))

        def paced(on: Window, *given: Any, **named: Any) -> str:
            pace = Pace(
                **{key: named.pop(key) for key in Pacing.model_fields if key in named}
            )
            return make(on._replace(pace=pace), *given, **named)

        MATTES[make.__name__] = registered._replace(settings=settings, make=paced)
        return make

    return add


def check(
    name: str, settings: dict[str, Any], beats: "Beats | None" = None
) -> dict[str, Any]:
    found = find(name)
    checked = found.settings.model_validate(settings, context=beats)
    valid = checked.model_dump(mode="json")
    if settled := found.extra.get("settled"):
        settled(valid)
    unsaved = found.extra["unsaved"]
    return {
        key: value
        for key, value in valid.items()
        if key not in unsaved or unsaved[key] != value
    }


def inset_problem(inset: "Inset", fps: float) -> str | None:
    for mask in inset.mattes:
        check_inset = find(mask.matte).extra.get("for_inset")
        if check_inset and (problem := check_inset(mask.settings, inset, fps)):
            return str(problem)
    return None


def grey_frames(on: Window, lum: str) -> str:
    black = f"color=c=black:s={on.width}x{on.height}:r={on.fps:.6f}"
    return f"{black},format=gray,trim=end_frame={on.frames},geq=lum='{lum}'"


def progress(on: Window) -> str:
    opened = f"N/{on.frames - 1}" if on.frames > 1 else "1"
    if on.pace == PACE:
        return opened
    ease, way, start, stop = on.pace
    along = opened if way == "open" else f"(1-{opened})"
    shaped = eased(ease, along)
    if isinstance(ease, list):
        shaped = f"min(1,max(0,{shaped}))"
    return f"({start:.6f}+({stop - start:.6f})*{shaped})"


def edit_problems(found: "Sequence[Inset]", fps: float) -> list[str]:
    problems = []
    for number, inset in enumerate(found, 1):
        for mask in inset.mattes:
            check_edit = find(mask.matte).extra.get("for_edit")
            if check_edit and (
                problem := check_edit(mask.settings, number, found, fps)
            ):
                problems.append(f"Inset {number}: {problem}")
    return problems


def used_versions(names: Iterable[str]) -> dict[str, str]:
    return {f"mattes/{name}": str(find(name).version) for name in names}


def landing_finder(name: str) -> Callable[..., list[int]] | None:
    finder: Callable[..., list[int]] | None = find(name).extra.get("lands_pieces")
    return finder


def cut_from_the_inset(name: str) -> bool:
    return bool(find(name).extra.get("cut_from_the_inset"))


def made_from_the_picture(name: str) -> bool:
    return bool(find(name).extra.get("made_from_the_picture"))


def made_from_own_clip(name: str) -> bool:
    return cut_from_the_inset(name) or made_from_the_picture(name)


def edge_is_soft(mask: Mask) -> bool:
    soft = find(mask.matte).extra.get("edge_is_soft")
    return bool(soft and soft(mask.settings))


def refuse_outside_an_inset(name: str) -> str:
    if reason := find(name).extra.get("inset_only"):
        raise ValueError(
            f"{name} works only as an inset's matte, because {reason}. Fix: use it "
            "as the matte of an inset, or pick another matte"
        )
    return name


def refuse_following(name: str) -> None:
    if cut_from_the_inset(name):
        raise UserError(
            f"The {name} matte is cut from the inset's own clip, which does not move "
            "with the follow of the framing, so it would land beside the picture. "
            'Fix: set "freeze": true on the inset, or turn framing.follow off'
        )


def used_inputs(folder: Folder, names: Iterable[str]) -> dict[str, str]:
    return {
        f"mattes/{name}/inputs": found(folder)
        for name in names
        if (found := find(name).extra.get("inputs"))
    }
