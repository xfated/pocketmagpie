from collections.abc import Callable
from typing import Literal, NamedTuple

from pocketmagpie.keys import UNIT, Key, expression

# Each stage doubles the copies averaged: 32. On a black to white edge 5 copies step by 51
# levels, 32 by 8.
STAGES = 5
# On 1080x1920, scaling and cropping took a tenth of the time of a cubic perspective, and the
# larger the zoom the less it saves, because scale draws all of the larger picture.
SCALED_UP_TO_ZOOM = 2
# 7 copies showed as repeated edges while playing; 64 steps a black to white edge by 4 of 255.
STRAIGHT_MOVE_SAMPLES = 64


class Aim(NamedTuple):
    zoom: str
    x: str
    y: str
    spread: str


type Motion = Callable[[str], Aim]


def aim_at(
    seconds: str,
    zoom: str,
    x: float | list[Key],
    y: float | list[Key],
    blur: float | list[Key],
    fps: float,
) -> Aim:
    across, down, spread = (
        f"({expression(keys, fps, UNIT, variable=seconds)})" for keys in (x, y, blur)
    )
    return Aim(zoom=zoom, x=across, y=down, spread=spread)


def straight_move_positions(blur: float) -> list[float]:
    if not blur:
        return [0]
    return [
        number / (STRAIGHT_MOVE_SAMPLES - 1) - 0.5
        for number in range(STRAIGHT_MOVE_SAMPLES)
    ]


def smeared(label: str, samples: list[str], prefix: str = "") -> str:
    if len(samples) == 1:
        return f"{prefix},{samples[0]}"
    names = [f"{label}_s{number}" for number in range(len(samples))]
    copies = "".join(f"[{name}]" for name in names)
    drawn = ";".join(
        f"[{name}]{sample}[{name}z]"
        for name, sample in zip(names, samples, strict=True)
    )
    joined = "".join(f"[{name}z]" for name in names)
    return (
        f"{prefix},split={len(names)}{copies};{drawn};{joined}mix=inputs={len(names)}"
    )


def radial_zoom(
    *,
    label: str,
    motion: Motion,
    width: int,
    height: int,
    fps: float,
    blur: float | list[Key],
    largest_zoom: float,
    first_frame: int = 0,
    way: Literal["in", "out"] = "in",
    fill: str = "black",
    enable: str = "1",
) -> str:
    by_time = motion("t")
    if blur == 0:
        sample = (
            _shrunk(by_time, by_time.zoom, width, height, fill)
            if way == "out"
            else _scaled(by_time, width, height)
        )
        return f",{sample}"
    if way == "out":
        # Shrinking with scale is cheap. perspective for these took 3 times as long as 5
        # copies did, on 1080x1920, and scale 1.6 times.
        return _shrinking(label, by_time, width, height, fill)
    by_frame_count = motion("ld(4)")
    # perspective has no `t`, only `on`, which counts its own frames from 1.
    clock = f"st(4,(on-1+{first_frame})/{fps:.6f});"
    blurred = f"*gt({by_time.spread},0)" if isinstance(blur, list) else ""
    when = f":enable='{enable}{blurred}'"
    if largest_zoom <= SCALED_UP_TO_ZOOM:
        sharp = _scaled_pair(by_time, (width, height))
        return _growing(label, sharp, clock, by_frame_count, when)
    grown = _growing(
        label,
        _magnified_pair(clock, by_frame_count, when),
        clock,
        by_frame_count,
        when,
    )
    if not blurred:
        return grown
    # perspective is softer than scale, so a frame whose keys give no blur is scaled.
    scaled_aim = by_time._replace(
        zoom=f"if(gt({by_time.spread},0),1,{by_time.zoom})"
    )
    return f",{_scaled(scaled_aim, width, height)}{grown}"


def _nearest(zoom: str, spread: str) -> str:
    return f"(1+({zoom}-1)*(1-0.5*{spread}))"


def _scaled(aim: Aim, width: int, height: int) -> str:
    factor = aim.zoom
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"crop=w={width}:h={height}:x='{width}*{aim.x}*({factor}-1)':y='{height}*{aim.y}*({factor}-1)',setsar=1"
    )


def _shrunk(aim: Aim, factor: str, width: int, height: int, fill: str) -> str:
    shrink = f"1/{factor}"
    return (
        # scale drops the fraction, so a curve that ends at 1.000001 lost a pixel in every stage.
        f"scale=w='round(iw*{shrink})':h='round(ih*{shrink})':eval=frame,"
        f"pad=w={width}:h={height}:x='(ow-iw)*{aim.x}':y='(oh-ih)*{aim.y}'"
        f":color={fill.replace('#', '0x')}:eval=frame,setsar=1"
    )


def _step(copies_apart: int) -> str:
    # ffmpeg's expressions share ld() registers, and eases use 0: 1 holds the zoom, 2 the
    # spread, 3 the factor and 4 the time.
    return (
        "pow((1+(ld(1)-1)*(1+0.5*ld(2)))/(1+(ld(1)-1)*(1-0.5*ld(2))),"
        f"{copies_apart}/{2**STAGES - 1})"
    )


def _magnified(
    clock: str,
    aim: Aim,
    factor: str,
    when: str,
    interpolation: Literal["linear", "cubic"] = "linear",
) -> str:
    head = f"{clock}st(1,{aim.zoom});st(2,{aim.spread});st(3,{factor});"
    on_pixel_centres = "{size}*{at}*(1-1/ld(3))+0.5/ld(3)-0.5"
    left = head + on_pixel_centres.format(size="W", at=aim.x)
    top = head + on_pixel_centres.format(size="H", at=aim.y)
    right, bottom = f"{left}+W/ld(3)", f"{top}+H/ld(3)"
    return (
        f"perspective=eval=frame:interpolation={interpolation}:x0='{left}':y0='{top}':x1='{right}':y1='{top}'"
        f":x2='{left}':y2='{bottom}':x3='{right}':y3='{bottom}'{when}"
    )


def _halved_together(name: str, first: str, second: str, joined: str) -> str:
    return (
        f"split=2[{name}a][{name}b];[{name}a]{first}[{name}c];"
        f"[{name}b]{second}[{name}d];[{name}c][{name}d]{joined}"
    )


def _mixed(name: str, first: str, second: str) -> str:
    return _halved_together(name, first, second, "mix=inputs=2")


def _scaled_pair(aim: Aim, size: tuple[int, int]) -> tuple[str, str]:
    near = _nearest("ld(1)", "ld(2)")

    def copy(factor: str) -> str:
        zoom = f"(st(1,{aim.zoom});st(2,{aim.spread});{factor})"
        return _scaled(aim._replace(zoom=zoom), *size)

    return copy(near), copy(f"{near}*{_step(1)}")


def _magnified_pair(clock: str, aim: Aim, when: str) -> tuple[str, str]:
    near = _nearest("ld(1)", "ld(2)")
    return (
        _magnified(clock, aim, near, when, "cubic"),
        _magnified(clock, aim, f"{near}*{_step(1)}", when, "cubic"),
    )


def _growing(
    label: str, sharp: tuple[str, str], clock: str, aim: Aim, when: str
) -> str:
    # Linear, perspective's default, on every stage took a barely blurred fine pattern from
    # 57 to 45 (standard deviation at 540x960). Cubic on the first stage keeps 56. Cubic on
    # every stage keeps 57 and took 1.4 times as long on 1080x1920.
    # blend's average took a tenth of the time of mix. It rounds down, so every other stage
    # averages the negative, which rounds up.
    average = f"blend=all_mode=average{when}"
    turned = f"{average},negate{when.replace(':enable', '=enable', 1)}"
    stages = [_halved_together(f"{label}_s0", *sharp, turned)]
    for stage in range(1, STAGES):
        copy = _magnified(clock, aim, _step(2**stage), when)
        joined = average if stage == STAGES - 1 else turned
        stages.append(_halved_together(f"{label}_s{stage}", "null", copy, joined))
    return "," + ",".join(stages)


def _shrinking(label: str, aim: Aim, width: int, height: int, fill: str) -> str:
    nearest = _nearest(aim.zoom, aim.spread)
    stages = [_shrunk(aim, nearest, width, height, fill)]
    for stage in range(STAGES):
        factor = f"(st(1,{aim.zoom});st(2,{aim.spread});{_step(2**stage)})"
        shrunk_copy = _shrunk(aim, factor, width, height, fill)
        stages.append(_mixed(f"{label}_s{stage}", "null", shrunk_copy))
    return "," + ",".join(stages)
