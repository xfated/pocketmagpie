from pathlib import Path
from typing import Annotated

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    covered_frames,
    effect,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
)
from pocketmagpie.keys import TURN, UNIT, WIDTH, Key, expression
from pocketmagpie.library import digest
from pocketmagpie.pictures import PICTURE_NAME, pictures
from pocketmagpie.state import replace_file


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


_DIAGONAL = "2*ceil(hypot(iw,ih)/2)"


def _turning(on: Canvas, rotation: list[Key]) -> str:
    degrees = expression(rotation, on.fps, TURN)
    return (
        ",pad=iw+2:ih+2:1:1:color=black@0"
        f",rotate=a='({degrees})*PI/180':c=none"
        f":ow='{_DIAGONAL}+mod(iw,2)':oh='{_DIAGONAL}+mod(ih,2)'"
    )


def _corner(position: str, keyed: bool) -> str:
    return f"floor({position})" if keyed else position


def _pixels(on: Canvas, width: float) -> int:
    return max(1, round(on.width * width))


def _translucent(on: Canvas, opacity: float | list[Key]) -> str:
    if isinstance(opacity, list):
        alpha = expression(opacity, on.fps, UNIT, variable="T")
        return f",geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*{alpha}'"
    return f",colorchannelmixer=aa={opacity:.6f}" if opacity < 1 else ""


def _resized(on: Canvas, width: float | list[Key]) -> str:
    if not isinstance(width, list):
        return ""
    wide = expression(width, on.fps, WIDTH)
    return f",scale=w='max(1,trunc(iw*max(1,round({on.width}*{wide}))/{on.width}))':h=-1:eval=frame"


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
    examples=[
        {"picture": "logo"},
        {"picture": "logo", "x": 0.2, "opacity": 0.5},
        {"picture": "logo", "width": 0.5, "rotation": 45},
    ],
    draws=True,
)
def overlay(
    on: Canvas,
    picture: Annotated[
        str, Field(pattern=PICTURE_NAME, description="A name from `pmag pictures`.")
    ],
    x: Annotated[KeyedFraction, Field(description="Centre, from the left edge.")] = 0.5,
    y: Annotated[KeyedFraction, Field(description="Centre, from the top edge.")] = 0.5,
    width: Annotated[
        float | list[Key],
        WIDTH,
        Field(description="Of the video's width."),
    ] = 0.25,
    opacity: Annotated[KeyedFraction, Field(description="0 is clear, 1 is solid.")] = 1,
    fade_in: Annotated[float, Field(ge=0, description="Seconds.")] = 0,
    fade_out: Annotated[float, Field(ge=0, description="Seconds.")] = 0,
    rotation: Annotated[
        float | list[Key], TURN, Field(description="Degrees, clockwise.")
    ] = 0,
) -> str:
    """Put a picture from `pmag pictures` over the video, in its own shape and colours."""
    copy = _cached_copy(picture, on.cache)
    return picture_over(on, copy, x, y, width, opacity, fade_in, fade_out, rotation)


def picture_over(
    on: Canvas,
    picture: Path,
    x: float | list[Key] = 0.5,
    y: float | list[Key] = 0.5,
    width: float | list[Key] = 0.25,
    opacity: float | list[Key] = 1,
    fade_in: float = 0,
    fade_out: float = 0,
    rotation: float | list[Key] = 0,
) -> str:
    path = colour.movie_filter(picture)
    shown = shown_frames(on)
    if not shown:
        return "null"
    turn_by_keys, turn_before_loop = (
        (_turning(on, rotation), "")
        if isinstance(rotation, list)
        else ("", _turned(rotation))
    )
    first_width = WIDTH.high if isinstance(width, list) else width
    first_scale = f",scale={_pixels(on, first_width)}:-1"
    source = (
        f"{path}:f=png_pipe{first_scale}"
        f",format=gbrap{turn_before_loop},loop=loop={len(shown) - 1}:size=1"
        f",{on_reel_time(on, shown)}{turn_by_keys}"
        f"{_faded(on, fade_in, fade_out)}{_translucent(on, opacity)}"
        f"{_resized(on, width)}"
        f",{just_before_each_frame(on)}"
    )
    where_x = expression(x, on.fps, UNIT)
    where_y = expression(y, on.fps, UNIT)
    place = (
        f"overlay=x='{_corner(f'main_w*{where_x}-overlay_w/2', bool(turn_by_keys))}'"
        f":y='{_corner(f'main_h*{where_y}-overlay_h/2', bool(turn_by_keys))}'"
        ":format=gbrp:eof_action=pass:repeatlast=0"
    )
    return over_the_shot(source, "picture", place)
