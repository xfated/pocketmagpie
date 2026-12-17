"""Effects: each is one function that returns ffmpeg filter text.

The renderer adds it to each shot under the effect. It gets a `Canvas` and the settings,
which are its other parameters. In the filter, `t` is the time in the reel and the
picture is full-range RGB (`gbrp`). The filter must keep its size and its number of
frames, and change nothing outside the effect's time (`enable='between(t,...)'`).
Outside its time, a shot under an effect may differ by rounding from one without,
because it goes through RGB. Sizes and places are parts of the picture, never pixels,
so that drafts and finals look the same. An effect that needs a picture made by
another tool makes it in `on.cache`, named by a hash of everything in it, and reads it
with `movie=`, quoted by `colour.quote`. Settings and names never name that tool. This depends on what
README section 1.3 still lists as open.
"""

import inspect
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import Field, create_model

from pocketmagpie import colour
from pocketmagpie.library import hash_of
from pocketmagpie.pictures import PICTURE_NAME, check_picture, picture_hashes
from pocketmagpie.state import State, UserError, refuse_links

Colour = Annotated[str, Field(pattern="^(black|white|#[0-9a-fA-F]{6})$")]


class Canvas(NamedTuple):
    width: int  # Of the video, in pixels.
    height: int
    fps: float
    start: float  # When the effect starts and ends, in seconds of the reel.
    end: float
    cache: Path  # For files that it makes, named by a hash of everything in them.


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


def check(name: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The settings with the defaults filled in. Raises `ValidationError`."""
    found = find(name).settings.model_validate(settings)
    if picture := getattr(found, "picture", None):
        check_picture(picture)
    return found.model_dump(mode="json")


def used_hashes(uses: list[Use]) -> dict[str, str]:
    names = {
        use.settings["picture"]
        for use in uses
        if "picture" in find(use.effect).settings.model_fields
    }
    return picture_hashes(names)


def filters(use: Use, on: Canvas) -> str:
    found = find(use.effect)
    return found.make(on, **dict(found.settings.model_validate(use.settings)))


@effect
def fade(
    on: Canvas,
    way: Annotated[Literal["in", "out"], Field(description="In or out.")],
    colour: Annotated[Colour, Field(description="black, white or #rrggbb.")] = "black",
) -> str:
    """Fade in from a colour, or out to it."""
    frame = 1 / on.fps
    # The last frame before the end of a fade out shows only the colour.
    length = max(on.end - on.start - (frame if way == "out" else 0), frame)
    return (
        f"fade=t={way}:st={on.start:.6f}:d={length:.6f}"
        f":color={colour.replace('#', '0x')}"
        f":enable='gte(t,{on.start - frame / 2:.6f})*lt(t,{on.end - frame / 2:.6f})'"
    )


Fraction = Annotated[float, Field(ge=0, le=1)]


def _picture_in_cache(name: str, cache: Path) -> Path:
    source = check_picture(name)
    target = cache / f"{hash_of(source).removeprefix('b2:')}{source.suffix.lower()}"
    if not target.exists():
        refuse_links(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    return target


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
    path = colour.quote(_picture_in_cache(picture, on.cache))
    frames = round((on.end - on.start) * on.fps) + 2
    half = 0.5 / on.fps
    turn = f"{rotation:.6f}*PI/180"
    spin = (
        f",rotate=a={turn}:c=none:ow=rotw({turn}):oh=roth({turn})" if rotation else ""
    )
    fades = ""
    if fade_in:
        fades += f",fade=t=in:st={on.start:.6f}:d={fade_in:.6f}:alpha=1"
    if fade_out:
        fades += f",fade=t=out:st={on.end - fade_out:.6f}:d={fade_out:.6f}:alpha=1"
    see = f",colorchannelmixer=aa={opacity:.6f}" if opacity < 1 else ""
    # Half a frame early, so that rounding never shows the picture one frame late.
    first = on.start - half
    # A still has the time base 1/25, which rounds the times of the frames.
    source = (
        f"movie={path},scale={max(1, round(on.width * width))}:-1,format=gbrap{spin}"
        f",loop=loop={frames}:size=1,settb=AVTB,setpts=(N/{on.fps}+{first:.6f})/TB"
        f"{fades}{see}[picture]"
    )
    place = (
        f"overlay=x='main_w*{x:.6f}-overlay_w/2':y='main_h*{y:.6f}-overlay_h/2'"
        f":format=gbrp:enable='gte(t,{first:.6f})*lt(t,{on.end - half:.6f})'"
    )
    return f"null[shot];{source};[shot][picture]{place}"
