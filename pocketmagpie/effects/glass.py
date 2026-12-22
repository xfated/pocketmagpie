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


def _lights(on: Canvas, settings: dict[str, Any]) -> list[float]:
    at = on_frames(settings["glass_light"], on.fps, LIGHT)
    return [at(frame) for frame in held_frames(on, settings["motion_fps"])]


def _layers(on: Canvas, text: Path, settings: dict[str, Any]) -> tuple[Path, Path]:
    size, frames = (on.width, on.height), len(covered_frames(on))
    size_px = settings["size"] * on.height
    edge_px = settings["glass_edge"] * size_px
    shape = drawing.Shape(size_px, edge_px, settings["glass_bend"] * size_px)
    shadow = drawing.Shadow(
        settings["shadow"],
        settings["shadow_x"] * on.height,
        settings["shadow_y"] * on.height,
        # A CSS shadow's blur is two sigmas, and the text's shadow is drawn with it.
        settings["shadow_blur"] * on.height / 2,
        colour_channels(settings["shadow_colour"]),
    )
    paint = drawing.Paint(
        size_px, edge_px, settings["glass_shine"], settings["glass_tint"], shadow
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


def over_shot(on: Canvas, text: Path, settings: dict[str, Any]) -> str:
    shape, paint = _layers(on, text, settings)
    name = f"{on.instance}_glass"
    return ";".join(
        [
            f"split=2[{name}_keep][{name}_shot]",
            f"[{name}_shot]{_seen_through_the_glass(on, settings)}[{name}_seen]",
            # extractplanes orders its outputs red, green, blue, however they are asked.
            (
                f"{_shown_of(on, shape, 'gbrp16le')},extractplanes=r+g+b"
                f"[{name}_cover][{name}_x][{name}_y]"
            ),
            f"[{name}_cover]format=gray[{name}_alpha]",
            f"[{name}_seen][{name}_x][{name}_y]remap,format=gbrp[{name}_bent]",
            (
                f"[{name}_bent][{name}_alpha]alphamerge,{just_before_each_frame(on)}"
                f"[{name}_letters]"
            ),
            f"{_shown_of(on, paint, 'gbrap')},{just_before_each_frame(on)}[{name}_paint]",
            f"[{name}_keep][{name}_letters]{LAYER_MIX}[{name}_under]",
            f"[{name}_under][{name}_paint]{LAYER_MIX}",
        ]
    )
