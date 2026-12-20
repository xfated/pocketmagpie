from typing import Literal

SAMPLES = 5

Plain = float | str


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
    x: Plain,
    y: Plain,
    spread: Plain,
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


def _text(value: Plain) -> str:
    return f"{value:.6f}" if isinstance(value, float) else f"({value})"


def _times(extent: int, value: Plain) -> str:
    return (
        f"{extent * value:.6f}" if isinstance(value, float) else f"{extent}*({value})"
    )


def _factor(zoom: str, number: int, spread: Plain) -> str:
    around = number / (SAMPLES - 1) - 0.5
    if isinstance(spread, float):
        return f"(1+({zoom}-1)*{1 + spread * around:.6f})"
    return f"(1+({zoom}-1)*(1+{spread}*{around:.6f}))"


def _scaled(
    zoom: str, number: int, spread: Plain, width: int, height: int, x: Plain, y: Plain
) -> str:
    factor = _factor(zoom, number, spread)
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"crop=w={width}:h={height}:x='{_times(width, x)}*({factor}-1)':y='{_times(height, y)}*({factor}-1)',setsar=1"
    )


def _shrunk(
    zoom: str,
    number: int,
    spread: Plain,
    width: int,
    height: int,
    x: Plain,
    y: Plain,
    fill: str,
) -> str:
    factor = f"1/{_factor(zoom, number, spread)}"
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"pad=w={width}:h={height}:x='(ow-iw)*{_text(x)}':y='(oh-ih)*{_text(y)}'"
        f":color={fill.replace('#', '0x')}:eval=frame,setsar=1"
    )
