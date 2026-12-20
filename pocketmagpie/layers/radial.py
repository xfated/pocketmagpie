from typing import Literal

SAMPLES = 5


def smeared(label: str, samples: list[str], prefix: str = "") -> str:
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
    x: float,
    y: float,
    spread: float,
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


def _factor(zoom: str, number: int, spread: float) -> str:
    around = number / (SAMPLES - 1) - 0.5
    return f"(1+({zoom}-1)*{1 + spread * around:.6f})"


def _scaled(
    zoom: str, number: int, spread: float, width: int, height: int, x: float, y: float
) -> str:
    factor = _factor(zoom, number, spread)
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"crop=w={width}:h={height}:x='{width * x:.6f}*({factor}-1)':y='{height * y:.6f}*({factor}-1)',setsar=1"
    )


def _shrunk(
    zoom: str,
    number: int,
    spread: float,
    width: int,
    height: int,
    x: float,
    y: float,
    fill: str,
) -> str:
    factor = f"1/{_factor(zoom, number, spread)}"
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"pad=w={width}:h={height}:x='(ow-iw)*{x:.6f}':y='(oh-ih)*{y:.6f}'"
        f":color={fill.replace('#', '0x')}:eval=frame,setsar=1"
    )
