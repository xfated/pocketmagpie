from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import colour, tilt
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
from pocketmagpie.keys import (
    TURN,
    UNIT,
    WIDTH,
    Key,
    expression,
    first_value,
    sendcmd_prefix,
)
from pocketmagpie.library import digest
from pocketmagpie.pictures import PICTURE_NAME, pictures, read_picture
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
        f",rotate=a='({degrees})*PI/180':c=black@0"
        f":ow='{_DIAGONAL}+mod(iw,2)':oh='{_DIAGONAL}+mod(ih,2)'"
    )


def _rounding(tilted: bool, turned_by_keys: bool) -> str:
    if tilted:
        return "floor({}+0.5)"
    return "floor({})" if turned_by_keys else "{}"


def _translucent(on: Canvas, opacity: float | list[Key]) -> str:
    if isinstance(opacity, list):
        name = f"colorchannelmixer@{on.instance}"
        sent = sendcmd_prefix(opacity, on.fps, shown_frames(on), name, ["aa"], UNIT)
        return f",{sent}{name}=aa={first_value(opacity):.6f}"
    return f",colorchannelmixer=aa={opacity:.6f}" if opacity < 1 else ""


def _resized(on: Canvas, width: float | list[Key], flags: str = "") -> str:
    if not isinstance(width, list):
        return ""
    wide = tilt.pixels_wide_expression(on.width, expression(width, on.fps, WIDTH))
    return f",scale=w='max(1,trunc(iw*{wide}/{on.width}))':h=-1:eval=frame{flags}"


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


def _tilt_filters_before_and_after_the_loop(
    on: Canvas, shown: range, card: tilt.Card, picture: Path, perspective: float
) -> tuple[str, str]:
    found = read_picture(picture)
    first_width = tilt.pixels_wide(
        on.width, WIDTH.high if isinstance(card.width, list) else card.width
    )
    size = (first_width, max(1, round(found.height * first_width / found.width)))
    frame = (on.width, on.height)
    distance = perspective * on.height
    width, height = tilt.canvas_size(card, size, frame, distance, on.fps, shown)
    before = (
        f",format=gbrap,premultiply=inplace=1,scale={size[0]}:{size[1]}"
        f",pad={width}:{height}:{(width - size[0]) // 2}:{(height - size[1]) // 2}"
        ":color=black@0"
    )
    turned = tilt.perspective_filter(
        card, (width, height), frame, distance, on.fps, shown
    )
    # unpremultiply needs frames of one size.
    resized = _resized(on, card.width, ":flags=bicubic+full_chroma_inp+full_chroma_int")
    middle = f",pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black@0:eval=frame"
    return (
        before,
        f",{turned}{resized}{middle if resized else ''},unpremultiply=inplace=1",
    )


def _ever_tilted(angle: float | list[Key]) -> bool:
    return any(key.value for key in angle) if isinstance(angle, list) else angle != 0


def _flat(
    on: Canvas, width: float | list[Key], rotation: float | list[Key]
) -> tuple[str, str]:
    first_width = WIDTH.high if isinstance(width, list) else width
    before = f",scale={tilt.pixels_wide(on.width, first_width)}:-1,format=gbrap"
    if isinstance(rotation, list):
        return before, _turning(on, rotation)
    return before + _turned(rotation), ""


def _whole_if_a_tilted_card_moves(settings: Any, fps: float) -> int | None:
    # The tilted card is drawn on a canvas as large as its largest frame in the piece, and
    # another canvas resamples the picture a level or more differently.
    card = [settings.x, settings.y, settings.width, settings.rotation]
    card += [settings.tilt_x, settings.tilt_y]
    tilted = _ever_tilted(settings.tilt_x) or _ever_tilted(settings.tilt_y)
    return None if tilted and any(isinstance(each, list) for each in card) else 0


@effect(
    version=2,
    run_up=_whole_if_a_tilted_card_moves,
    examples=[
        {"picture": "logo"},
        {"picture": "logo", "x": 0.2, "opacity": 0.5},
        {"picture": "logo", "width": 0.5, "rotation": 45},
        {"picture": "logo", "width": 0.5, "tilt_x": 8, "tilt_y": 15},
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
    tilt_x: Annotated[
        float | list[Key],
        TURN,
        Field(
            description="Degrees the picture, a flat card, turns round the level axis "
            "through its middle: positive leans the top away. rotation turns it "
            "afterwards."
        ),
    ] = 0,
    tilt_y: Annotated[
        float | list[Key],
        TURN,
        Field(
            description="Degrees round the upright axis through its middle: positive "
            "brings the left edge nearer. Past 90 it shows mirrored."
        ),
    ] = 0,
    perspective: Annotated[
        tilt.ViewerDistance,
        Field(
            description="The viewer's distance from the video in its heights, for "
            "tilt. Smaller is stronger."
        ),
    ] = 1.5,
) -> str:
    """Put a picture from `pmag pictures` over the video, in its own shape and colours."""
    copy = _cached_copy(picture, on.cache)
    path = colour.movie_filter(copy)
    shown = shown_frames(on)
    if not shown:
        return "null"
    tilted = _ever_tilted(tilt_x) or _ever_tilted(tilt_y)
    if tilted:
        card = tilt.Card(x, y, width, tilt_x, tilt_y, rotation)
        before_loop, each_frame = _tilt_filters_before_and_after_the_loop(
            on, shown, card, copy, perspective
        )
    else:
        before_loop, each_frame = _flat(on, width, rotation)
    rounding = _rounding(tilted, bool(each_frame))
    source = (
        f"{path}:f=png_pipe{before_loop},loop=loop={len(shown) - 1}:size=1"
        f",{on_reel_time(on, shown)}{each_frame}"
        f"{_faded(on, fade_in, fade_out)}{_translucent(on, opacity)}"
        f"{'' if tilted else _resized(on, width)}"
        f",{just_before_each_frame(on)}"
    )
    where_x = expression(x, on.fps, UNIT)
    where_y = expression(y, on.fps, UNIT)
    place = (
        f"overlay=x='{rounding.format(f'main_w*{where_x}-overlay_w/2')}'"
        f":y='{rounding.format(f'main_h*{where_y}-overlay_h/2')}'"
        ":format=gbrp:eof_action=pass:repeatlast=0"
    )
    return over_the_shot(source, "picture", place)
