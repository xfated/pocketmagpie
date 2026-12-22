from pathlib import Path
from typing import Any

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import (
    LARGEST_SIGMA,
    LAYER_MIX,
    Canvas,
    colour_channels,
    held_frames,
    just_before_each_frame,
    layer_source,
    on_reel_time,
    shown_frames,
)
from pocketmagpie.keys import Keyed, on_frames
from pocketmagpie.layers import glass as drawing

LIGHT = Keyed(-720, 720)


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
        max(settings["from_blur"], settings["to_blur"]) * on.height,
    )


def _layers(
    on: Canvas, text: Path, shape: drawing.Shape, settings: dict[str, Any]
) -> tuple[Path, Path]:
    size = (on.width, on.height)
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
        shape.blur_px,
        settings["glass_shine"],
        settings["glass_tint"],
        shadow,
    )
    return (
        drawing.shape_layer(text, shape, size, on.fps, on.cache),
        drawing.paint_layer(text, paint, _lights(on, settings), size, on.fps, on.cache),
    )


def _seen_through_the_glass(on: Canvas, settings: dict[str, Any]) -> str:
    filters = [on_reel_time(on, shown_frames(on))]
    if settings["glass_frost"]:
        sigma = settings["glass_frost"] * settings["size"] * on.height
        filters.append(f"gblur=sigma={min(sigma, LARGEST_SIGMA):.6f}")
    width, height = (drawing.SHOT_SCALE * side for side in (on.width, on.height))
    return ",".join([*filters, f"scale={width}:{height}:flags=bicubic", "format=gbrp"])


def _saturated(saturation: float) -> str:
    if saturation == 1:
        return ""
    mixes = (
        f"{out}{source}={(1 - saturation) * share + saturation * (out == source):.6f}"
        for out in "rgb"
        for source, share in zip("rgb", colours.LUMA, strict=True)
    )
    return f",colorchannelmixer={':'.join(mixes)}"


def _shape_tiles(on: Canvas, layer: Path, shape: drawing.Shape) -> list[str]:
    name = f"{on.instance}_glass"
    tiles = "".join(f"[{name}_tile{n}]" for n in range(shape.tiles))
    return [
        f"{layer_source(on, layer, pixels='gray16le')},split={shape.tiles}{tiles}",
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


def _on_the_covered_part(on: Canvas, text: Path, settings: dict[str, Any]) -> str:
    shape = _shape(on, settings)
    shapes, paint = _layers(on, text, shape, settings)
    name = f"{on.instance}_glass"
    *planes, bent = _bent(on, shape)
    chains = [
        f"split=2[{name}_keep][{name}_shot]",
        f"[{name}_shot]{_seen_through_the_glass(on, settings)}[{name}_seen]",
        *_shape_tiles(on, shapes, shape),
        f"[{name}_part0]format=gray[{name}_alpha]",
        *planes,
        f"{bent}{_saturated(settings['glass_saturation'])}[{name}_coloured]",
        (
            f"[{name}_coloured][{name}_alpha]alphamerge,{just_before_each_frame(on)}"
            f"[{name}_letters]"
        ),
        f"{layer_source(on, paint)}[{name}_paint]",
        f"[{name}_keep][{name}_letters]{LAYER_MIX}[{name}_under]",
        f"[{name}_under][{name}_paint]{LAYER_MIX}",
    ]
    return ";".join(chains)


def _only_on_the_shown_frames(on: Canvas, chain: str) -> str:
    name = f"{on.instance}_glass"
    shot = range(on.shot_first_frame, on.shot_first_frame + on.shot_frames)
    shown = shown_frames(on)
    first, stop = shown.start - shot.start, shown.stop - shot.start
    spans = {
        "before": (0, first),
        "during": (first, stop),
        "after": (stop, len(shot)),
    }
    parts = {part: span for part, span in spans.items() if span[0] < span[1]}
    if list(parts) == ["during"]:
        return chain
    split = "".join(f"[{name}_{part}]" for part in parts)
    graph = [f"format=gbrp,split={len(parts)}{split}"]
    for part, (start, end) in parts.items():
        until = "" if part == "after" else f":end_frame={end}"
        trimmed = f"[{name}_{part}]trim=start_frame={start}{until}"
        if part != "during":
            graph.append(f"{trimmed}[{name}_{part}_done]")
            continue
        graph.append(f"{trimmed},{chain}[{name}_during_done]")
    done = "".join(f"[{name}_{part}_done]" for part in parts)
    # concat leaves the frame rate unset, and xfade and the encoder read it.
    rejoined = f"concat=n={len(parts)}:v=1:a=0,{on_reel_time(on, shot)}"
    graph.append(f"{done}{rejoined},fps={on.fps}:eof_action=pass")
    return ";".join(graph)


def over_shot(on: Canvas, text: Path, settings: dict[str, Any]) -> str:
    return _only_on_the_shown_frames(on, _on_the_covered_part(on, text, settings))
