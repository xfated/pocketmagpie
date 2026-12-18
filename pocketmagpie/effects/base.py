from pathlib import Path
from typing import Annotated, Any, NamedTuple

from pydantic import Field

from pocketmagpie import colour as colours
from pocketmagpie.keys import UNIT, Key, check_within, frame_at
from pocketmagpie.pictures import pictures
from pocketmagpie.song import Beats
from pocketmagpie.state import Seconds, State
from pocketmagpie.toolkit import Registry

FINE_TIME_BASE = "settb=AVTB"
Colour = Annotated[str, Field(pattern="^(black|white|#[0-9a-fA-F]{6})$")]
NAMED_COLOURS = {"black": "#000000", "white": "#ffffff"}
Fraction = Annotated[float, Field(ge=0, le=1)]
CellCount = Annotated[int, Field(ge=1, le=24)]
KeyedFraction = Annotated[float | list[Key], UNIT]


def colour_channels(colour: str) -> list[int]:
    hexed = NAMED_COLOURS.get(colour, colour).removeprefix("#")
    return [int(hexed[n : n + 2], 16) for n in (0, 2, 4)]


class Canvas(NamedTuple):
    width: int
    height: int
    fps: float
    start: Seconds
    end: Seconds
    cache: Path
    shot_first_frame: int
    shot_frames: int
    instance: str


class Use(State):
    effect: str
    from_: Seconds = Field(alias="from", ge=0)
    to: Seconds
    settings: dict[str, Any]


EFFECTS = Registry("effect")
effect = EFFECTS.register


find = EFFECTS.find


def picture_of(name: str, settings: dict[str, Any]) -> str | None:
    if "picture" not in find(name).settings.model_fields:
        return None
    return str(settings["picture"])


def check(
    name: str,
    settings: dict[str, Any],
    *,
    beats: Beats | None = None,
    within: tuple[Seconds, Seconds, float] | None = None,
) -> dict[str, Any]:
    """The settings with the defaults filled in. Raises `ValidationError`."""
    valid = find(name).settings.model_validate(settings, context=beats)
    found = valid.model_dump(mode="json")
    if within:
        check_within(found, *within)
    if picture := picture_of(name, found):
        pictures.check(picture)
    return found


def used_hashes(uses: list[Use]) -> dict[str, str]:
    named = (picture_of(use.effect, use.settings) for use in uses)
    versions = {f"effects/{use.effect}": str(find(use.effect).version) for use in uses}
    return versions | pictures.hashes({name for name in named if name})


def filters(use: Use, on: Canvas) -> str:
    found = find(use.effect)
    return str(found.make(on, **dict(found.settings.model_validate(use.settings))))


def frames_between(start: Seconds, end: Seconds, fps: float) -> range:
    return range(frame_at(start, fps), frame_at(end, fps))


def covered_frames(on: Canvas) -> range:
    return frames_between(on.start, on.end, on.fps)


def touches(on: Canvas) -> bool:
    return bool(shown_frames(on))


def enabled_on(frames: range, fps: float) -> str:
    first, stop = ((edge - 0.5) / fps for edge in (frames.start, frames.stop))
    return f"enable='gte(t,{first:.6f})*lt(t,{stop:.6f})'"


def shown_frames(on: Canvas) -> range:
    covered = covered_frames(on)
    first = max(covered.start, on.shot_first_frame)
    stop = min(covered.stop, on.shot_first_frame + on.shot_frames)
    return range(first, max(first, stop))


def on_reel_time(on: Canvas, shown: range) -> str:
    return f"{FINE_TIME_BASE},setpts=(N+{shown.start})/{on.fps}/TB"


def just_before_each_frame(on: Canvas) -> str:
    return f"setpts=PTS-{0.01 / on.fps:.9f}/TB"


def over_the_shot(layer: str, label: str, mix: str) -> str:
    return f"null[shot];{layer}[{label}];[shot][{label}]{mix}"


def layer_over_shot(on: Canvas, made: Path, label: str, recolour: str = "") -> str:
    shown, covered = shown_frames(on), covered_frames(on)
    start, stop = shown.start - covered.start, shown.stop - covered.start
    source = (
        f"{colours.movie_filter(made)},trim=start_frame={start}:end_frame={stop}"
        f",format=gbrap{recolour},{on_reel_time(on, shown)},{just_before_each_frame(on)}"
    )
    mix = "overlay=format=gbrp:eof_action=pass:repeatlast=0"
    return over_the_shot(source, label, mix)
