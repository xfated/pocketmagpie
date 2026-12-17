"""Effects: each is one function that returns ffmpeg filter text.

The renderer adds it to each shot under the effect. It gets a `Canvas` and the settings,
which are its other parameters. In the filter, `t` is the time in the reel and the
picture is full-range RGB (`gbrp`). The filter must keep its size and its number of
frames, and change nothing outside the effect's time (`enable='between(t,...)'`).
Outside its time, a shot under an effect may differ by rounding from one without,
because it goes through RGB. Sizes and places are parts of the picture, never pixels,
so that drafts and finals look the same. An effect that needs a picture made by
another tool makes it in `on.cache`, named by a hash of everything in it, and reads it
with `movie=`, quoted by `colour.quote`. Settings and names never name that tool. This
depends on what README section 1.3 still lists as open.
"""

import inspect
import math
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import Field, create_model

from pocketmagpie import colour
from pocketmagpie.library import digest
from pocketmagpie.pictures import PICTURE_NAME, pictures
from pocketmagpie.state import Seconds, State, UserError, replace_file

Colour = Annotated[str, Field(pattern="^(black|white|#[0-9a-fA-F]{6})$")]
Fraction = Annotated[float, Field(ge=0, le=1)]
FLOAT_NOISE = 1e-9
FINE_TIME_BASE = "settb=AVTB"


class Canvas(NamedTuple):
    width: int
    height: int
    fps: float
    start: Seconds
    end: Seconds
    cache: Path
    shot_first_frame: int
    shot_frames: int


class Effect(NamedTuple):
    description: str
    settings: type[State]
    make: Callable[..., str]


class Use(State):
    """An effect in a revision. Times are in seconds of the reel."""

    effect: str
    from_: float = Field(alias="from", ge=0)
    to: float
    settings: dict[str, Any]  # With the defaults, so that old revisions stay the same.


EFFECTS: dict[str, Effect] = {}


def effect[F: Callable[..., str]](make: F) -> F:
    """Register a function as an effect, under its name and with its docstring."""
    parameters = list(inspect.signature(make).parameters.values())[1:]
    fields: dict[str, Any] = {
        p.name: (p.annotation, ... if p.default is p.empty else p.default)
        for p in parameters
    }
    settings = create_model(make.__name__, __base__=State, **fields)
    description = " ".join((make.__doc__ or "").split())
    EFFECTS[make.__name__] = Effect(description, settings, make)
    return make


def find(name: str) -> Effect:
    if name not in EFFECTS:
        names = ", ".join(EFFECTS)
        raise UserError(f"There is no effect {name!r}. Choose from: {names}")
    return EFFECTS[name]


def picture_of(name: str, settings: dict[str, Any]) -> str | None:
    if "picture" not in find(name).settings.model_fields:
        return None
    return str(settings["picture"])


def check(name: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The settings with the defaults filled in. Raises `ValidationError`."""
    found = find(name).settings.model_validate(settings).model_dump(mode="json")
    if picture := picture_of(name, found):
        pictures.check(picture)
    return found


def used_hashes(uses: list[Use]) -> dict[str, str]:
    named = (picture_of(use.effect, use.settings) for use in uses)
    return pictures.hashes({name for name in named if name})


def filters(use: Use, on: Canvas) -> str:
    found = find(use.effect)
    return found.make(on, **dict(found.settings.model_validate(use.settings)))


def _frame_at(seconds: Seconds, fps: float) -> int:
    return math.ceil(seconds * fps - 0.5 - FLOAT_NOISE)


def frames_between(start: Seconds, end: Seconds, fps: float) -> range:
    return range(_frame_at(start, fps), _frame_at(end, fps))


def covered_frames(on: Canvas) -> range:
    return frames_between(on.start, on.end, on.fps)


def touches(on: Canvas) -> bool:
    return bool(_shown_frames(on))


def _enabled_on(frames: range, fps: float) -> str:
    first, stop = ((edge - 0.5) / fps for edge in (frames.start, frames.stop))
    return f"enable='gte(t,{first:.6f})*lt(t,{stop:.6f})'"


@effect
def fade(
    on: Canvas,
    way: Annotated[Literal["in", "out"], Field(description="In or out.")],
    colour: Annotated[Colour, Field(description="black, white or #rrggbb.")] = "black",
) -> str:
    """Fade in from a colour, or out to it."""
    frame = 1 / on.fps
    colour_only_on_last_frame = frame if way == "out" else 0
    length = max(on.end - on.start - colour_only_on_last_frame, frame)
    return (
        f"fade=t={way}:st={on.start:.6f}:d={length:.6f}"
        f":color={colour.replace('#', '0x')}"
        f":{_enabled_on(covered_frames(on), on.fps)}"
    )


def _cached_copy(name: str, cache: Path) -> Path:
    content = pictures.check(name).read_bytes()
    target = cache / f"{digest(content)}.png"
    if not target.exists():
        replace_file(target, content)
    return target


def _shown_frames(on: Canvas) -> range:
    covered = covered_frames(on)
    first = max(covered.start, on.shot_first_frame)
    stop = min(covered.stop, on.shot_first_frame + on.shot_frames)
    return range(first, max(first, stop))


def _turned(rotation: float) -> str:
    turn = f"{rotation:.6f}*PI/180"
    return (
        f",rotate=a={turn}:c=none:ow=rotw({turn}):oh=roth({turn})" if rotation else ""
    )


def _faded(on: Canvas, fade_in: float, fade_out: float) -> str:
    covered = covered_frames(on)
    fades = ""
    if fade_in:
        first = covered.start / on.fps
        fades += f",fade=t=in:st={first:.6f}:d={fade_in:.6f}:alpha=1"
    if fade_out:
        last = covered[-1] / on.fps
        fades += f",fade=t=out:st={last - fade_out:.6f}:d={fade_out:.6f}:alpha=1"
    return fades


@effect
def overlay(
    on: Canvas,
    picture: Annotated[
        str, Field(pattern=PICTURE_NAME, description="A name from `pmag pictures`.")
    ],
    x: Annotated[Fraction, Field(description="Centre, from the left edge.")] = 0.5,
    y: Annotated[Fraction, Field(description="Centre, from the top edge.")] = 0.5,
    width: Annotated[
        float, Field(ge=0.01, le=1, description="Of the video's width.")
    ] = 0.25,
    opacity: Annotated[Fraction, Field(description="0 is clear, 1 is solid.")] = 1,
    fade_in: Annotated[float, Field(ge=0, description="Seconds.")] = 0,
    fade_out: Annotated[float, Field(ge=0, description="Seconds.")] = 0,
    rotation: Annotated[
        float, Field(ge=-360, le=360, description="Degrees, clockwise.")
    ] = 0,
) -> str:
    """Put a picture from `pmag pictures` over the video, in its own shape and colours."""
    path = colour.quote(_cached_copy(picture, on.cache))
    shown = _shown_frames(on)
    if not shown:
        return "null"
    just_before_each_frame = 0.01 / on.fps
    translucent = f",colorchannelmixer=aa={opacity:.6f}" if opacity < 1 else ""
    source = (
        f"movie={path}:f=png_pipe,scale={max(1, round(on.width * width))}:-1"
        f",format=gbrap{_turned(rotation)},loop=loop={len(shown) - 1}:size=1"
        f",{FINE_TIME_BASE},setpts=(N+{shown.start})/{on.fps}/TB"
        f"{_faded(on, fade_in, fade_out)}{translucent}"
        f",setpts=PTS-{just_before_each_frame:.9f}/TB[picture]"
    )
    place = (
        f"overlay=x='main_w*{x:.6f}-overlay_w/2':y='main_h*{y:.6f}-overlay_h/2'"
        ":format=gbrp:eof_action=pass:repeatlast=0"
    )
    return f"null[shot];{source};[shot][picture]{place}"
