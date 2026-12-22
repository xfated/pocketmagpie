DEEPEST = 65535
SHARPEST_EDGE = 0.002
ROUND_UP_TO_WHITE = 1.001


def opened_through(
    plane: str,
    opened: str,
    *,
    size: tuple[int, int],
    fps: float,
    frames: int,
    edge: float,
    label: str,
    hold: str = "",
) -> str:
    edge = max(edge, SHARPEST_EDGE)
    kept = 1 / (1 + edge)
    gain = ROUND_UP_TO_WHITE / (edge * kept)
    level = (
        f"color=c=black:s=1x1:r={fps:.6f},format=gray16le,trim=end_frame={frames},"
        f"geq=lum='{DEEPEST}*({opened})',scale={size[0]}:{size[1]}:flags=neighbor"
    )
    return (
        f"{plane},lut=c0='val*{kept:.9f}'{hold}[{label}_plane];"
        f"{level}[{label}_level];"
        f"[{label}_level][{label}_plane]blend=all_mode=subtract:shortest=1,"
        f"lut=c0='val*{gain:.6f}',format=gray"
    )
