from collections.abc import Callable
from typing import Literal, NamedTuple

from pocketmagpie.keys import UNIT, Key, expression

# Each stage doubles the copies averaged: 32. On a black to white edge 5 copies step by 51
# levels, 32 by 8.
STAGES = 5
# 7 copies showed as repeated edges while playing; 64 steps a black to white edge by 4 of 255.
STRAIGHT_MOVE_SAMPLES = 64


class Aim(NamedTuple):
    zoom: str
    x: str
    y: str
    spread: str
    turn: str = "0"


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
    first_frame: int = 0,
    way: Literal["in", "out"] = "in",
    fill: str = "black",
    enable: str = "1",
) -> str:
    by_time = motion("t")
    if blur == 0 and (way == "out" or by_time.turn == "0"):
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
    if blur == 0:
        return f",{_magnified(clock, by_frame_count, 'ld(1)', when, 'cubic')}"
    grown = _growing(label, clock, by_frame_count, when)
    if not blurred:
        return grown
    # perspective is softer than scale, so a frame whose keys give no blur is scaled.
    scaled_aim = by_time._replace(zoom=f"if(gt({by_time.spread},0),1,{by_time.zoom})")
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
    # spread, 3 the factor, 4 the time and 5 the angle.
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
    corners = _corners(head, aim) if aim.turn == "0" else _turned_corners(head, aim)
    placed = ":".join(
        f"x{number}='{x}':y{number}='{y}'" for number, (x, y) in enumerate(corners)
    )
    return f"perspective=eval=frame:interpolation={interpolation}:{placed}{when}"


def _corners(head: str, aim: Aim) -> list[tuple[str, str]]:
    on_pixel_centres = "{size}*{at}*(1-1/ld(3))+0.5/ld(3)-0.5"
    left = head + on_pixel_centres.format(size="W", at=aim.x)
    top = head + on_pixel_centres.format(size="H", at=aim.y)
    right, bottom = f"{left}+W/ld(3)", f"{top}+H/ld(3)"
    return [(left, top), (right, top), (left, bottom), (right, bottom)]


def _turned_corners(head: str, aim: Aim) -> list[tuple[str, str]]:
    # ld(5) is the angle in radians. A stage takes the share of it that its factor takes of
    # the zoom's logarithm, so that all stages turn and zoom as one move about one point.
    head_with_angle = (
        f"{head}st(5,({aim.turn})*PI/180*if(gt(ld(1),1),log(ld(3))/log(ld(1)),0));"
    )
    corners = []
    for down_edge in ("0.5", "(H+0.5)"):
        for across_edge in ("0.5", "(W+0.5)"):
            across = f"({across_edge}-W*{aim.x})"
            down = f"({down_edge}-H*{aim.y})"
            x = f"{head_with_angle}W*{aim.x}+(cos(ld(5))*{across}+sin(ld(5))*{down})/ld(3)-0.5"
            y = f"{head_with_angle}H*{aim.y}+(cos(ld(5))*{down}-sin(ld(5))*{across})/ld(3)-0.5"
            corners.append((x, y))
    return corners


def subpixel_zoom(zoom_at_ld4: str, x: float, y: float, first_frame: int) -> str:
    aim = Aim(zoom=zoom_at_ld4, x=f"{x:.6f}", y=f"{y:.6f}", spread="0")
    # perspective has no `n`, only `on`, which counts its own frames from 1.
    clock = f"st(4,on-1+{first_frame});"
    return _magnified(clock, aim, "ld(1)", "", "cubic")


def _halved_together(name: str, first: str, second: str, joined: str) -> str:
    return (
        f"split=2[{name}a][{name}b];[{name}a]{first}[{name}c];"
        f"[{name}b]{second}[{name}d];[{name}c][{name}d]{joined}"
    )


def _growing(label: str, clock: str, aim: Aim, when: str) -> str:
    # Linear, perspective's default, on every stage took a barely blurred fine pattern from
    # 57 to 45 (standard deviation at 540x960). One cubic resize before the stages keeps
    # nearly all of it. Cubic on every stage took 1.4 times as long on 1080x1920.
    # blend's average took a tenth of the time of mix. It rounds down, so stages 2 and 3
    # average the negative, which rounds up.
    average = f"blend=all_mode=average{when}"
    turned = f"{average},negate{when.replace(':enable', '=enable', 1)}"
    sharp = _magnified(clock, aim, _nearest("ld(1)", "ld(2)"), when, "cubic")
    stages = [sharp]
    for stage in range(STAGES):
        copy = _magnified(clock, aim, _step(2**stage), when)
        joined = turned if stage in (1, 3) else average
        stages.append(_halved_together(f"{label}_s{stage}", "null", copy, joined))
    return "," + ",".join(stages)


def _shrinking(label: str, aim: Aim, width: int, height: int, fill: str) -> str:
    nearest = _nearest(aim.zoom, aim.spread)
    stages = [_shrunk(aim, nearest, width, height, fill)]
    for stage in range(STAGES):
        factor = f"(st(1,{aim.zoom});st(2,{aim.spread});{_step(2**stage)})"
        shrunk_copy = _shrunk(aim, factor, width, height, fill)
        stages.append(
            _halved_together(f"{label}_s{stage}", "null", shrunk_copy, "mix=inputs=2")
        )
    return "," + ",".join(stages)
