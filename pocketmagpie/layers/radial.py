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
) -> str:
    return smeared(
        label,
        [
            _scaled(zoom, number, spread, width, height, x, y)
            for number in range(SAMPLES)
        ],
    )


def _scaled(
    zoom: str, number: int, spread: float, width: int, height: int, x: float, y: float
) -> str:
    around = number / (SAMPLES - 1) - 0.5
    factor = f"(1+({zoom}-1)*{1 + spread * around:.6f})"
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"crop=w={width}:h={height}:x='{width * x:.6f}*({factor}-1)':y='{height * y:.6f}*({factor}-1)'"
    )
