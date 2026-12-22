import json
import math
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Literal, NamedTuple

import cv2
import numpy as np

from pocketmagpie.colour import FROM_709
from pocketmagpie.compose import OUT
from pocketmagpie.effects.base import Canvas, looped_still
from pocketmagpie.effects.overlay import picture_over
from pocketmagpie.library import digest
from pocketmagpie.state import Seconds, replace_file

VERSION = 1

CONTOUR_BOX_WIDTH = 4000
SUPERSAMPLING = 4
SHADOW_SIGMA_OF_WIDTH = 0.01
SHADOW_OPACITY = 0.6

CORNER_WIDTH_OF_WIDE = 0.2
CORNER_WIDTH_OF_TALL = 0.3
CORNER_OPACITY = 0.7
CORNER_FADE_SECONDS = 0.5
CORNER_MARGIN_OF_SHORT_EDGE = 0.05
# Reels covers the top 14% of a 9:16 video with its own controls.
REELS_COVERED_TOP = 0.14
AS_TALL_AS_REELS = 1.75

CARD_WIDTH_OF_WIDE = 0.3
CARD_WIDTH_OF_TALL = 0.55
CARD_SOFTENING_SECONDS = 0.4
CARD_SIGMA_OF_HEIGHT = 0.02
CARD_BRIGHTNESS = 0.3
CARD_MARK_AT_SECONDS = 0.3
CARD_MARK_FADE_SECONDS = 0.4
CARD_TO_BLACK_SECONDS = 0.3
LAST_FRAME_SEARCH_SECONDS = 0.5

Name = Literal["card", "corner"]


@cache
def _contours(name: Name) -> list[np.ndarray]:
    drawn = json.loads(files("pocketmagpie").joinpath("signoff.json").read_bytes())
    return [np.array(points, np.float64) for points in drawn[name]]


def _mark_height(name: Name, width: int) -> int:
    lowest = max(float(points[:, 1].max()) for points in _contours(name))
    return max(1, round(width * lowest / CONTOUR_BOX_WIDTH))


def _shadow_padding(width: int) -> int:
    return math.ceil(3 * SHADOW_SIGMA_OF_WIDTH * width)


def _coverage(name: Name, width: int) -> np.ndarray:
    height = _mark_height(name, width)
    large = np.zeros((height * SUPERSAMPLING, width * SUPERSAMPLING), np.uint8)
    scale = width * SUPERSAMPLING / CONTOUR_BOX_WIDTH
    # One call for all of them, so that a contour inside another is a hole.
    cv2.fillPoly(
        large, [np.rint(each * scale).astype(np.int32) for each in _contours(name)], 255
    )
    small = cv2.resize(large, (width, height), interpolation=cv2.INTER_AREA)
    return small.astype(np.float32) / 255


def _white_on_soft_shadow(name: Name, width: int) -> np.ndarray:
    padding = _shadow_padding(width)
    white = np.pad(_coverage(name, width), padding)
    blurred = cv2.GaussianBlur(white, (0, 0), SHADOW_SIGMA_OF_WIDTH * width)
    alpha = white + blurred * SHADOW_OPACITY * (1 - white)
    grey = np.divide(white, alpha, out=np.zeros_like(white), where=alpha > 0)
    return np.rint(np.dstack([grey, grey, grey, alpha]) * 255).astype(np.uint8)


def mark(name: Name, width: int, cache: Path) -> Path:
    made_from = json.dumps([VERSION, name, width]).encode()
    target = cache / f"{digest(made_from)}.png"
    if not target.exists():
        png = cv2.imencode(".png", _white_on_soft_shadow(name, width))[1]
        replace_file(target, png.tobytes())
    return target


def _mark_over(
    on: Canvas,
    name: Name,
    mark_width: int,
    centre: tuple[float, float],
    opacity: float = 1,
    fade_in: Seconds = 0,
    fade_out: Seconds = 0,
) -> str:
    drawn_width = mark_width + 2 * _shadow_padding(mark_width)
    return picture_over(
        on,
        mark(name, mark_width, on.cache),
        x=centre[0],
        y=centre[1],
        width=drawn_width / on.width,
        opacity=opacity,
        fade_in=fade_in,
        fade_out=fade_out,
    )


class CornerMark(NamedTuple):
    corner: Literal["left", "right"]
    size: tuple[int, int]
    fps: float
    total_frames: int
    cache: Path

    def over(self, first: int, frames: int) -> str:
        width, height = self.size
        wide = width > height
        share = CORNER_WIDTH_OF_WIDE if wide else CORNER_WIDTH_OF_TALL
        mark_width = round(width * share)
        mark_height = _mark_height("corner", mark_width)
        side = CORNER_MARGIN_OF_SHORT_EDGE * min(width, height)
        top = side
        if height / width > AS_TALL_AS_REELS:
            top = REELS_COVERED_TOP * height
        left = side if self.corner == "left" else width - side - mark_width
        centre = (left + mark_width / 2) / width, (top + mark_height / 2) / height
        length = self.total_frames / self.fps
        on = Canvas(
            width, height, self.fps, 0, length, self.cache, first, frames, "signoff"
        )
        fading = CORNER_FADE_SECONDS * self.fps
        fades_in = first < fading
        fades_out = first + frames - 1 > self.total_frames - 1 - fading
        return _mark_over(
            on,
            "corner",
            mark_width,
            centre,
            opacity=CORNER_OPACITY,
            fade_in=CORNER_FADE_SECONDS if fades_in else 0,
            fade_out=CORNER_FADE_SECONDS if fades_out else 0,
        )


def end_card_options(
    size: tuple[int, int], fps: float, frames: int, cache: Path
) -> list[str]:
    width, height = size
    share = CARD_WIDTH_OF_WIDE if width > height else CARD_WIDTH_OF_TALL
    on = Canvas(
        width,
        height,
        fps,
        CARD_MARK_AT_SECONDS,
        frames / fps,
        cache,
        0,
        frames,
        "signoff",
    )
    card_mark = _mark_over(
        on, "card", round(width * share), (0.5, 0.5), fade_in=CARD_MARK_FADE_SECONDS
    )
    dim = f"colorchannelmixer=rr={CARD_BRIGHTNESS}:gg={CARD_BRIGHTNESS}:bb={CARD_BRIGHTNESS}"
    black_from = (frames - 1) / fps - CARD_TO_BLACK_SECONDS
    soften = (
        f"[still]gblur=sigma={CARD_SIGMA_OF_HEIGHT * height:.6f},{dim},format=gbrap"
        f",{looped_still(fps)}"
        f",fade=t=in:st=0:d={CARD_SOFTENING_SECONDS}:alpha=1[soft]"
    )
    finish = (
        f"[held][soft]overlay=format=gbrp,{card_mark}"
        f",fade=t=out:st={black_from:.6f}:d={CARD_TO_BLACK_SECONDS}"
        f",{OUT},fps={fps}[v]"
    )
    graph = ";".join(
        [
            f"[0:V:0]reverse,trim=end_frame=1,{FROM_709},format=gbrp,split[last][still]",
            soften,
            f"[last]{looped_still(fps)}[held]",
            finish,
        ]
    )
    return ["-filter_complex", graph, "-map", "[v]", "-an"]
