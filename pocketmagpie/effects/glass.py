from pathlib import Path
from typing import Any

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import (
    LARGEST_SIGMA,
    LAYER_MIX,
    Canvas,
    colour_channels,
    covered_frames,
    held_frames,
    just_before_each_frame,
    on_reel_time,
    shown_frames,
)
from pocketmagpie.keys import Keyed, on_frames
from pocketmagpie.layers import glass as drawing

LIGHT = Keyed(-720, 720)
# The colour seen through the glass is a little stronger, as in the prototype of the look.
SEEN_SATURATION = 1.18
REC709_LUMA = (0.2126, 0.7152, 0.0722)


def _lights(on: Canvas, settings: dict[str, Any]) -> list[float]:
    at = on_frames(settings["glass_light"], on.fps, LIGHT)
    return [at(frame) for frame in held_frames(on, settings["motion_fps"])]


def _shape(on: Canvas, settings: dict[str, Any]) -> drawing.Shape:
    size_px = settings["size"] * on.height
    return drawing.Shape(
        size_px,
        settings["glass_edge"] * size_px,
        settings["glass_bend"] * size_px,
        settings["glass_fringe"],
    )


def _layers(
    on: Canvas, text: Path, shape: drawing.Shape, settings: dict[str, Any]
) -> tuple[Path, Path]:
    size, frames = (on.width, on.height), len(covered_frames(on))
    shadow = drawing.Shadow(
        settings["shadow"],
        settings["shadow_x"] * on.height,
        settings["shadow_y"] * on.height,
        # A CSS shadow's blur is two sigmas, and the text's shadow is drawn with it.
        settings["shadow_blur"] * on.height / 2,
        colour_channels(settings["shadow_colour"]),
    )
    paint = drawing.Paint(
        shape.size_px,
        shape.edge_px,
        settings["glass_shine"],
        settings["glass_tint"],
        shadow,
    )
    return (
        drawing.shape_layer(text, shape, size, on.fps, frames, on.cache),
        drawing.paint_layer(text, paint, _lights(on, settings), size, on.fps, on.cache),
    )


def _shown_of(on: Canvas, layer: Path, pixels: str) -> str:
    shown, covered = shown_frames(on), covered_frames(on)
    return (
        f"{colours.movie_filter(layer)},trim=start_frame={shown.start - covered.start}"
        f":end_frame={shown.stop - covered.start},format={pixels},{on_reel_time(on, shown)}"
    )


def _seen_through_the_glass(on: Canvas, settings: dict[str, Any]) -> str:
    shown = shown_frames(on)
    start = shown.start - on.shot_first_frame
    filters = [
        f"trim=start_frame={start}:end_frame={start + len(shown)}",
        on_reel_time(on, shown),
    ]
    if settings["glass_frost"]:
        sigma = settings["glass_frost"] * settings["size"] * on.height
        filters.append(f"gblur=sigma={min(sigma, LARGEST_SIGMA):.6f}")
    width, height = (drawing.SHOT_SCALE * side for side in (on.width, on.height))
    return ",".join([*filters, f"scale={width}:{height}:flags=bicubic", "format=gbrp"])


def _stronger_colour() -> str:
    mixes = (
        f"{out}{source}="
        f"{(1 - SEEN_SATURATION) * share + SEEN_SATURATION * (out == source):.6f}"
        for out in "rgb"
        for source, share in zip("rgb", REC709_LUMA, strict=True)
    )
    return f"colorchannelmixer={':'.join(mixes)}"


def _shape_tiles(on: Canvas, layer: Path, shape: drawing.Shape) -> list[str]:
    name = f"{on.instance}_glass"
    tiles = "".join(f"[{name}_tile{n}]" for n in range(shape.tiles))
    return [
        f"{_shown_of(on, layer, 'gray16le')},split={shape.tiles}{tiles}",
        *(
            f"[{name}_tile{n}]crop={on.width}:{on.height}:0:{n * on.height}"
            f"[{name}_part{n}]"
            for n in range(shape.tiles)
        ),
    ]


def _bent(on: Canvas, shape: drawing.Shape) -> list[str]:
    name = f"{on.instance}_glass"
    if len(shape.spreads) == 1:
        return [f"[{name}_seen][{name}_part1][{name}_part2]remap,format=gbrp"]
    # extractplanes orders its outputs red, green, blue, however they are asked.
    split = f"[{name}_seen]extractplanes=r+g+b[{name}_r][{name}_g][{name}_b]"
    shifted = [
        f"[{name}_{plane}][{name}_part{1 + 2 * n}][{name}_part{2 + 2 * n}]"
        f"remap=format=gray[{name}_bent{plane}]"
        for n, plane in enumerate("rgb")
    ]
    # gbrp holds its planes in the order green, blue, red.
    merged = "".join(f"[{name}_bent{plane}]" for plane in "gbr")
    return [split, *shifted, f"{merged}mergeplanes=0x001020:gbrp"]


def over_shot(on: Canvas, text: Path, settings: dict[str, Any]) -> str:
    shape = _shape(on, settings)
    layer, paint = _layers(on, text, shape, settings)
    name = f"{on.instance}_glass"
    *planes, bent = _bent(on, shape)
    return ";".join(
        [
            f"split=2[{name}_keep][{name}_shot]",
            f"[{name}_shot]{_seen_through_the_glass(on, settings)}[{name}_seen]",
            *_shape_tiles(on, layer, shape),
            f"[{name}_part0]format=gray[{name}_alpha]",
            *planes,
            f"{bent},{_stronger_colour()}[{name}_coloured]",
            (
                f"[{name}_coloured][{name}_alpha]alphamerge,{just_before_each_frame(on)}"
                f"[{name}_letters]"
            ),
            f"{_shown_of(on, paint, 'gbrap')},{just_before_each_frame(on)}[{name}_paint]",
            f"[{name}_keep][{name}_letters]{LAYER_MIX}[{name}_under]",
            f"[{name}_under][{name}_paint]{LAYER_MIX}",
        ]
    )
