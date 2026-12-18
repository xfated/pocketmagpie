SAMPLES = 5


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
    """Filters to follow a filter in a chain: the frame zoomed about a point by `zoom` (an ffmpeg expression, 1 or more), blurred outwards by averaging zooms around it."""
    names = [f"{label}{number}" for number in range(SAMPLES)]
    copies = "".join(f"[{name}]" for name in names)
    drawn = ";".join(
        f"[{name}]{_scaled(zoom, number, spread, width, height, x, y)}[{name}z]"
        for number, name in enumerate(names)
    )
    joined = "".join(f"[{name}z]" for name in names)
    return f",split={SAMPLES}{copies};{drawn};{joined}mix=inputs={SAMPLES}"


def _scaled(
    zoom: str, number: int, spread: float, width: int, height: int, x: float, y: float
) -> str:
    around = number / (SAMPLES - 1) - 0.5
    factor = f"(1+({zoom}-1)*{1 + spread * around:.6f})"
    return (
        f"scale=w='iw*{factor}':h='ih*{factor}':eval=frame,"
        f"crop=w={width}:h={height}:x='{width * x:.6f}*({factor}-1)':y='{height * y:.6f}*({factor}-1)'"
    )
