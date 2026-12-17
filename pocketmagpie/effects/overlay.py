from pathlib import Path
from typing import Annotated

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import (
    Canvas,
    Fraction,
    covered_frames,
    effect,
    shown_frames,
)
from pocketmagpie.library import digest
from pocketmagpie.pictures import PICTURE_NAME, pictures
from pocketmagpie.state import replace_file

FINE_TIME_BASE = "settb=AVTB"


def _cached_copy(name: str, cache: Path) -> Path:
    content = pictures.check(name).read_bytes()
    target = cache / f"{digest(content)}.png"
    if not target.exists():
        replace_file(target, content)
    return target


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


@effect(
    examples=[{"picture": "logo"}, {"picture": "logo", "x": 0.2, "opacity": 0.5}],
)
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
    shown = shown_frames(on)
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
