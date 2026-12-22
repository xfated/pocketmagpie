from typing import Literal

SAMPLES = 5
# 7 copies showed as repeated edges while playing; 64 steps a black to white edge by 4 of 255.
STRAIGHT_MOVE_SAMPLES = 64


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
    zoom: str,
    width: int,
    height: int,
    x: str,
    y: str,
    spread: str,
    way: Literal["in", "out"] = "in",
    fill: str = "black",
) -> str:
    if way == "out":
        samples = [
            _shrunk(zoom, number, spread, width, height, x, y, fill)
            for number in range(SAMPLES)
        ]
    else:
        samples = [
            _scaled(zoom, number, spread, width, height, x, y)
            for number in range(SAMPLES)
        ]
    return smeared(label, samples)


def _factor(zoom: str, number: int, spread: str) -> str:
    around = number / (SAMPLES - 1) - 0.5
    return f"(1+({zoom}-1)*(1+{spread}*{around:.6f}))"


def _scaled(
    zoom: str, number: int, spread: str, width: int, height: int, x: str, y: str
) -> str:
    factor = _factor(zoom, number, spread)
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"crop=w={width}:h={height}:x='{width}*{x}*({factor}-1)':y='{height}*{y}*({factor}-1)',setsar=1"
    )


def _shrunk(
    zoom: str,
    number: int,
    spread: str,
    width: int,
    height: int,
    x: str,
    y: str,
    fill: str,
) -> str:
    factor = f"1/{_factor(zoom, number, spread)}"
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"pad=w={width}:h={height}:x='(ow-iw)*{x}':y='(oh-ih)*{y}'"
        f":color={fill.replace('#', '0x')}:eval=frame,setsar=1"
    )
