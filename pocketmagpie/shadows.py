import math
from collections.abc import Sequence
from typing import NamedTuple

from pocketmagpie.effects.base import flat_colour, looped_still
from pocketmagpie.insets import Shadow

REDUCED_SIGMA = 3
BLUR_REACH_IN_SIGMAS = 3


class Cast(NamedTuple):
    sigma: float
    right: int
    down: int
    margins: tuple[int, int]


def cast(shadow: Shadow, frame_height: int, largest_scale: float) -> Cast:
    grown = frame_height * largest_scale
    sigma = shadow.size * grown / 2
    right, down = round(shadow.x * grown), round(shadow.y * grown)
    reach = sigma * BLUR_REACH_IN_SIGMAS + max(abs(right), abs(down))
    margin = math.ceil(reach / 2 + 1) * 2
    return Cast(sigma, right, down, (margin, margin))


def canvas(size: tuple[int, int], shape: Cast) -> tuple[int, int]:
    across, down = shape.margins
    return size[0] + 2 * across, size[1] + 2 * down


def reduced(size: Sequence[int], sigma: float) -> list[int]:
    reduction = max(1, int(sigma // REDUCED_SIGMA))
    return [max(2, round(edge / reduction / 2) * 2) for edge in size]


def _blurred(size: tuple[int, int], sigma: float) -> str:
    if not sigma:
        return ""
    small = reduced(size, sigma)
    return (
        f",scale={small[0]}:{small[1]}:flags=area,"
        f"gblur=sigma={sigma * small[0] / size[0]:.3f}:steps=2,"
        f"scale={size[0]}:{size[1]}:flags=bilinear"
    )


def alpha(
    outline: str,
    shadow: Shadow,
    shape: Cast,
    size: tuple[int, int],
    label: str,
    loose: bool,
) -> str:
    right, down = shape.margins[0] + shape.right, shape.margins[1] + shape.down
    return (
        f"{outline},format=gbrp,split[{label}_cast][{label}_under];"
        f"[{label}_cast]{_padded(size, shape, right, down)}"
        f"{_blurred(canvas(size, shape), shape.sigma)}[{label}_soft];"
        f"{_beside(f'[{label}_under]null', shadow, shape, size, label, loose)}"
    )


def alpha_on_the_ground(
    outline: str,
    laid: str,
    shadow: Shadow,
    shape: Cast,
    size: tuple[int, int],
    label: str,
    loose: bool,
) -> str:
    wide, high = canvas(size, shape)
    return (
        f"{laid},scale={wide}:{high}:flags=bilinear,format=gray[{label}_soft];"
        f"{_beside(f'{outline},format=gbrp', shadow, shape, size, label, loose)}"
    )


def _padded(size: tuple[int, int], shape: Cast, left: int, top: int) -> str:
    wide, high = canvas(size, shape)
    return f"pad={wide}:{high}:{left}:{top}:black,format=gray"


# A shadow and its inset that are scaled frame by frame round their sizes apart, so the
# hole is made a pixel smaller and no gap shows between the two.
def _beside(
    under: str,
    shadow: Shadow,
    shape: Cast,
    size: tuple[int, int],
    label: str,
    loose: bool,
) -> str:
    smaller = "erosion," if loose else ""
    return (
        f"{under},{_padded(size, shape, *shape.margins)},"
        f"{smaller}negate[{label}_hole];"
        f"[{label}_soft][{label}_hole]blend=all_mode=multiply,"
        f"lut=c0=val*{shadow.opacity:.6f}"
    )


# geq works out its expression for every pixel, so it does so on four.
def faded(share: str, size: tuple[int, int], label: str) -> str:
    return (
        f"split[{label}_full][{label}_dot];"
        f"[{label}_dot]scale=2:2,geq=lum='255*{share}',"
        f"scale={size[0]}:{size[1]}:flags=neighbor,format=gray[{label}_share];"
        f"[{label}_full][{label}_share]blend=all_mode=multiply"
    )


def inked(shadow: Shadow, label: str) -> str:
    return (
        f"split[{label}_alpha][{label}_ink];"
        f"[{label}_ink]format=gbrp,{flat_colour(shadow.colour)}[{label}_flat];"
        f"[{label}_flat][{label}_alpha]alphamerge"
    )


def held(fps: float, frames: int) -> str:
    return f"{looped_still(fps)},trim=end_frame={frames}"
