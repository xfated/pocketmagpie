import json
import math
from abc import ABC, abstractmethod
from collections.abc import Iterator
from functools import cache, cached_property
from importlib.resources import files
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.colour import FROM_709, LUMA
from pocketmagpie.compose import OUT
from pocketmagpie.keys import eased_value
from pocketmagpie.presets import CardBackground, CardLook, Signoff
from pocketmagpie.state import Seconds
from pocketmagpie.tools import encode_frames, run_tool

VERSION = 2

type Picture = NDArray[np.uint8]
type Contours = list[NDArray[np.float64]]
type Colour = tuple[int, int, int]
type Point = tuple[float, float]

WHITE: Colour = (255, 255, 255)
WARM_WHITE: Colour = (245, 240, 232)
DARK_INK: Colour = (21, 24, 30)
BLACK_PAPER: Colour = (9, 10, 13)
LIGHTEST_FILM_ON_WARM_WHITE = 195

LOCKUP_DESIGN_WIDTH = 1080
WIDEST_LOCKUP_OF_HEIGHT = 0.62
LOCKUP_MIDDLE_OF_HEIGHT = 0.45

BIRD_ANCHOR = np.array((133.6, 54.5))
# Chosen by eye: half way between the middle of the bird's box and the middle of its area,
# because the thin tail makes a bird centred by its box look off centre.
BIRD_CENTRE = np.array((95.8, 106.0))
BIRD_SCALE = 1.219
NAME_SCALE = 0.346
NAME_LINE_BELOW_BASE = 21.5
LETTER_DROP = 77.4
MADE_SCALE = 0.45
MADE_ABOVE_NAME = 81
MADE_LINE_HEIGHT = 62
BIRD_ABOVE_MADE = 59
MADE_DROP = 6
MADE_OPACITY = 0.72

SHRINK_FROM: Seconds = 0
SHRINK_TO: Seconds = 0.74
MAGPIE_NAME_FROM: Seconds = 0.4
SOFT_NAME_FROM: Seconds = 0.2
LETTER_DELAY: Seconds = 0.018
LETTER_RISE: Seconds = 0.42
MADE_AFTER_NAME: Seconds = 0.12
MADE_FADE: Seconds = 0.4
COLOURS_FROM: Seconds = 0.5
COLOURS_TO: Seconds = 1.0
COLOURS_BLUR_OF_BIRD = 0.11
COLOURS_SATURATION = 1.35
COLOURS_CONTRAST = 4.5
COLOURS_HALVINGS = 8
LIGHTENING_GAIN = 7
DARKENING_SHARE = 0.8
EVENING_OF_BLUR = 0.35
MELT_SECONDS: Seconds = 0.45
PUSH_SECONDS: Seconds = 1.5
PUSH_ZOOM = 0.06
DARKENING = 0.5
BIRD_FROM: Seconds = 0.08
BIRD_DRAW: Seconds = 0.5
BIRD_DRAW_REACH = 1.35
BIRD_DRAW_EDGE = 0.18
BIRD_DRAW_SPAN = 260
BLUR_SHORT_SIDE = 270
BLUR_SIGMA = 12

SUPERSAMPLING = 2
SUBPIXEL_BITS = 4
# OpenCV takes points as 32-bit fixed point, which the first, huge bird would overflow.
FARTHEST_POINT = 2**28

LAST_FRAME_SEARCH_SECONDS = 0.5
FROM_RGB_FRAMES = (
    "format=gbrp,setparams=range=pc:colorspace=gbr"
    f":color_primaries=bt709:color_trc=bt709,{OUT}"
)


class Shapes(NamedTuple):
    bird: Contours
    made: Contours
    name: list[Contours]


@cache
def shapes() -> Shapes:
    drawn = json.loads(files("pocketmagpie").joinpath("signoff.json").read_bytes())

    def contours(listed: list[list[Point]]) -> Contours:
        return [np.array(points, np.float64) for points in listed]

    return Shapes(
        contours(drawn["bird"]),
        contours([each for letter in drawn["made"] for each in letter]),
        [contours(letter) for letter in drawn["name"]],
    )


class Patch(NamedTuple):
    left: int
    top: int
    mask: Picture

    def of(self, frame: Picture) -> Picture:
        height, width = self.mask.shape
        return frame[self.top : self.top + height, self.left : self.left + width]


def _patch(
    contours: Contours, size: tuple[int, int], bottom: int | None = None
) -> Patch | None:
    width, height = size
    points = np.concatenate(contours)
    left, top = np.maximum(np.floor(points.min(0)), 0).astype(int)
    limit = (width, height if bottom is None else min(bottom, height))
    right, under = np.minimum(np.ceil(points.max(0)) + 1, limit).astype(int)
    if right <= left or under <= top:
        return None
    large = np.zeros(
        ((under - top) * SUPERSAMPLING, (right - left) * SUPERSAMPLING), np.uint8
    )
    fixed = SUPERSAMPLING * 2**SUBPIXEL_BITS
    # One call for all of them, so that a contour inside another is a hole.
    cv2.fillPoly(
        large,
        [
            np.round((each - (left, top)) * fixed)
            .clip(-FARTHEST_POINT, FARTHEST_POINT)
            .astype(np.int32)
            for each in contours
        ],
        255,
        cv2.LINE_8,
        SUBPIXEL_BITS,
    )
    small = cv2.resize(large, (right - left, under - top), interpolation=cv2.INTER_AREA)
    return Patch(int(left), int(top), np.asarray(small, np.uint8))


def _blend(
    frame: Picture, patch: Patch | None, paint: Picture | Colour, opacity: float = 1
) -> None:
    if patch is None:
        return
    under = patch.of(frame)
    share = (patch.mask[..., None].astype(np.uint16) * int(opacity * 256)) >> 8
    under[:] = (under * (255 - share) + np.asarray(paint, np.uint16) * share) // 255


def _progress(at: Seconds, start: Seconds, end: Seconds) -> float:
    return min(max((at - start) / (end - start), 0.0), 1.0)


def _slow_fast_soft(p: float) -> float:
    if not 0 < p < 1:
        return float(p >= 1)
    return float(p**2.2 / (p**2.2 + (1 - p) ** 3.2))


def _ease_out(p: float) -> float:
    return 1 - (1 - p) ** 4


def _clear_radius() -> float:
    anchor = (float(BIRD_ANCHOR[0]), float(BIRD_ANCHOR[1]))
    return min(
        abs(cv2.pointPolygonTest(each.astype(np.float32), anchor, True))
        for each in shapes().bird
    )


def _bird_above_name() -> float:
    lowest = max(float(each[:, 1].max()) for each in shapes().bird)
    made_top = MADE_ABOVE_NAME + MADE_LINE_HEIGHT * MADE_SCALE
    return made_top + BIRD_ABOVE_MADE + (lowest - float(BIRD_CENTRE[1])) * BIRD_SCALE


def _luminance(colours: NDArray[np.generic] | Colour) -> NDArray[np.float64]:
    encoded = np.asarray(colours, np.float64) / 255
    linear = np.where(
        encoded <= 0.04045, encoded / 12.92, ((encoded + 0.055) / 1.055) ** 2.4
    )
    return np.asarray(linear @ LUMA, np.float64)


def _contrast(colours: NDArray[np.generic], paper: Colour) -> NDArray[np.float64]:
    one, other = _luminance(colours), _luminance(paper)
    return (np.maximum(one, other) + 0.05) / (np.minimum(one, other) + 0.05)


def _moved_from_paper(
    colours: NDArray[np.float32],
    amount: NDArray[np.float32],
    paper: Colour,
    ink: Colour,
) -> Picture:
    each = amount[..., None]
    if _luminance(paper) < _luminance(ink):
        lit = colours * (1 + each * LIGHTENING_GAIN)
    else:
        lit = colours * (1 - each * DARKENING_SHARE)
    lit = lit / np.maximum(lit.max(axis=-1, keepdims=True) / 255, 1)
    mixed = lit + (np.asarray(ink, np.float32) - lit) * np.clip(2 * each - 1, 0, 1)
    return np.rint(mixed).astype(np.uint8)


def _standing_out(colours: NDArray[np.float32], paper: Colour, ink: Colour) -> Picture:
    too_little = np.zeros(colours.shape[:2], np.float32)
    enough = np.ones(colours.shape[:2], np.float32)
    for _ in range(COLOURS_HALVINGS):
        amount = np.asarray((too_little + enough) / 2, np.float32)
        moved = _moved_from_paper(colours, amount, paper, ink)
        stands_out = _contrast(moved, paper) >= COLOURS_CONTRAST
        enough = np.where(stands_out, amount, enough)
        too_little = np.where(stands_out, too_little, amount)
    return _moved_from_paper(colours, enough, paper, ink)


def _blurred_by(picture: NDArray[np.float32], sigma: float) -> NDArray[np.float32]:
    blurred = cv2.GaussianBlur(
        picture, (0, 0), sigma, borderType=cv2.BORDER_REFLECT_101
    )
    return np.asarray(blurred, np.float32)


def _melted_colours(film: Picture, paper: Colour, ink: Colour) -> Picture:
    sigma = COLOURS_BLUR_OF_BIRD * film.shape[1]
    soft = _blurred_by(film.astype(np.float32), sigma)
    grey = (soft @ LUMA.astype(np.float32))[..., None]
    richer = np.clip(grey + (soft - grey) * COLOURS_SATURATION, 0, 255)
    moved = _standing_out(richer.astype(np.float32), paper, ink)
    even = _blurred_by(moved.astype(np.float32), EVENING_OF_BLUR * sigma)
    return _standing_out(even, paper, ink)


class EndCard(ABC):
    name_from: Seconds
    ink: Colour

    def __init__(self, last: Picture) -> None:
        self.last = last
        height, width = (int(side) for side in last.shape[:2])
        self.size = (width, height)
        self.unit = min(width, WIDEST_LOCKUP_OF_HEIGHT * height) / LOCKUP_DESIGN_WIDTH
        self.name_base = self._name_base()

    @abstractmethod
    def frame(self, at: Seconds) -> Picture: ...

    @property
    def settled_at(self) -> Seconds:
        last_delay = (len(shapes().name) - 1) * LETTER_DELAY
        return max(
            self.made_from + MADE_FADE, self.name_from + last_delay + LETTER_RISE
        )

    @property
    def made_from(self) -> Seconds:
        return self.name_from + MADE_AFTER_NAME

    def _name_base(self) -> float:
        bird_top = min(float(each[:, 1].min()) for each in shapes().bird)
        top = (bird_top - float(BIRD_CENTRE[1])) * BIRD_SCALE
        top -= _bird_above_name()
        bottom = NAME_SCALE * max(
            float(each[:, 1].max()) for letter in shapes().name for each in letter
        )
        middle = LOCKUP_MIDDLE_OF_HEIGHT * self.size[1]
        return middle - (top + bottom) / 2 * self.unit

    def _bird_centre(self) -> NDArray[np.float64]:
        above = _bird_above_name() * self.unit
        return np.array((self.size[0] / 2, self.name_base - above))

    def _placed(self, contours: Contours, scale: float, down: float) -> Contours:
        origin = (self.size[0] / 2, self.name_base + down * self.unit)
        return [each * scale * self.unit + origin for each in contours]

    def _write_words(self, frame: Picture, at: Seconds) -> None:
        self._write_name(frame, at)
        self._write_made_with(frame, at)

    def _write_name(self, frame: Picture, at: Seconds) -> None:
        line = int(self.name_base + NAME_LINE_BELOW_BASE * self.unit)
        for number, letter in enumerate(shapes().name):
            start = self.name_from + number * LETTER_DELAY
            risen = _ease_out(_progress(at, start, start + LETTER_RISE))
            if risen > 0:
                placed = self._placed(letter, NAME_SCALE, (1 - risen) * LETTER_DROP)
                _blend(frame, _patch(placed, self.size, line), self.ink)

    def _write_made_with(self, frame: Picture, at: Seconds) -> None:
        shown = _ease_out(_progress(at, self.made_from, self.made_from + MADE_FADE))
        if shown > 0:
            down = (1 - shown) * MADE_DROP - MADE_ABOVE_NAME
            placed = self._placed(shapes().made, MADE_SCALE, down)
            _blend(frame, _patch(placed, self.size), self.ink, shown * MADE_OPACITY)


class MagpieCard(EndCard):
    name_from = MAGPIE_NAME_FROM

    def __init__(self, last: Picture, background: CardBackground) -> None:
        super().__init__(last)
        self.first_scale = math.hypot(*self.size) / 2 / _clear_radius()
        dark = background == CardBackground.BLACK or (
            background == CardBackground.AUTO
            and self._light_of_settled_film() > LIGHTEST_FILM_ON_WARM_WHITE
        )
        self.paper, self.ink = (
            (BLACK_PAPER, WARM_WHITE) if dark else (WARM_WHITE, DARK_INK)
        )

    @property
    def settled_at(self) -> Seconds:
        return max(SHRINK_TO, COLOURS_TO, super().settled_at)

    def frame(self, at: Seconds) -> Picture:
        width, height = self.size
        frame = np.full((height, width, 3), self.paper, np.uint8)
        shrunk = _slow_fast_soft(_progress(at, SHRINK_FROM, SHRINK_TO))
        patch, film = self._film_in_bird(shrunk)
        melted = eased_value("cubic-in-out", _progress(at, COLOURS_FROM, COLOURS_TO))
        if melted > 0:
            film = self._melted(film, melted)
        _blend(frame, patch, film)
        self._write_words(frame, at)
        return frame

    def _bird(self, shrunk: float) -> Contours:
        first, settled = self.first_scale, BIRD_SCALE * self.unit
        scale = first ** (1 - shrunk) * settled**shrunk
        travelled = (first - scale) / (first - settled)
        start = np.array(self.size) / 2
        end = self._bird_centre() + (BIRD_ANCHOR - BIRD_CENTRE) * settled
        anchor = start * (1 - travelled) + end * travelled
        return [(each - BIRD_ANCHOR) * scale + anchor for each in shapes().bird]

    def _film_in_bird(self, shrunk: float) -> tuple[Patch, Picture]:
        bird = self._bird(shrunk)
        patch = _patch(bird, self.size)
        assert patch
        points = np.concatenate(bird)
        size = np.array(self.size)
        low, high = np.maximum(points.min(0), 0), np.minimum(points.max(0), size)
        zoom = float(((high - low) / size).max())
        shift = (low + high) / 2 - size / 2 * zoom - (patch.left, patch.top)
        height, width = patch.mask.shape
        film = cv2.warpAffine(
            self.last,
            np.array(((zoom, 0, shift[0]), (0, zoom, shift[1])), np.float32),
            (width, height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT_101,
        )
        return patch, np.asarray(film, np.uint8)

    @cached_property
    def _settled_colours(self) -> Picture:
        _, film = self._film_in_bird(1)
        return _melted_colours(film, self.paper, self.ink)

    def _melted(self, film: Picture, melted: float) -> Picture:
        height, width = film.shape[:2]
        colours = cv2.resize(self._settled_colours, (width, height))
        mixed = cv2.addWeighted(film, 1 - melted, colours, melted, 0)
        return np.asarray(mixed, np.uint8)

    def _light_of_settled_film(self) -> float:
        patch, film = self._film_in_bird(1)
        return float(np.average(film @ LUMA, weights=patch.mask))


class SoftCard(EndCard):
    name_from = SOFT_NAME_FROM
    ink = WHITE

    def __init__(self, last: Picture) -> None:
        super().__init__(last)
        self.blurred = self._blurred()

    @property
    def settled_at(self) -> Seconds:
        return max(PUSH_SECONDS, super().settled_at)

    def frame(self, at: Seconds) -> Picture:
        frame = self._melted_film(at)
        drawn = _ease_out(_progress(at, BIRD_FROM, BIRD_FROM + BIRD_DRAW))
        if drawn > 0:
            _blend(frame, self._bird_drawn_from_tail(drawn), WHITE)
        self._write_words(frame, at)
        return frame

    def _blurred(self) -> Picture:
        shrink = BLUR_SHORT_SIDE / min(self.size)
        small_size = (round(self.size[0] * shrink), round(self.size[1] * shrink))
        small = cv2.resize(self.last, small_size, interpolation=cv2.INTER_AREA)
        soft = cv2.GaussianBlur(small, (0, 0), BLUR_SIGMA)
        large = cv2.resize(soft, self.size, interpolation=cv2.INTER_CUBIC)
        return np.asarray(large, np.uint8)

    def _melted_film(self, at: Seconds) -> Picture:
        melted = eased_value("cubic-in-out", _progress(at, 0, MELT_SECONDS))
        zoom = 1 + PUSH_ZOOM * _ease_out(_progress(at, 0, PUSH_SECONDS))
        middle = (self.size[0] / 2, self.size[1] / 2)
        push = cv2.getRotationMatrix2D(middle, 0, zoom)
        film = cv2.warpAffine(self.blurred, push, self.size)
        if melted < 1:
            sharp = cv2.warpAffine(self.last, push, self.size)
            film = cv2.addWeighted(sharp, 1 - melted, film, melted, 0)
        darkened = cv2.convertScaleAbs(film, alpha=1 - DARKENING * melted)
        return np.asarray(darkened, np.uint8)

    def _bird_drawn_from_tail(self, drawn: float) -> Patch:
        centre = self._bird_centre()
        scale = BIRD_SCALE * self.unit
        bird = [(each - BIRD_CENTRE) * scale + centre for each in shapes().bird]
        patch = _patch(bird, self.size)
        assert patch
        height, width = patch.mask.shape
        down, across = np.ogrid[
            patch.top : patch.top + height, patch.left : patch.left + width
        ]
        towards_beak = (across - centre[0]) - (down - centre[1])
        place = towards_beak / (BIRD_DRAW_SPAN * self.unit) + 0.5
        shown = np.clip((drawn * BIRD_DRAW_REACH - place) / BIRD_DRAW_EDGE, 0, 1)
        return patch._replace(mask=np.rint(patch.mask * shown).astype(np.uint8))


def card_frames(
    last: Picture,
    fps: float,
    count: int,
    look: CardLook,
    background: CardBackground,
) -> Iterator[bytes]:
    card = SoftCard(last) if look == CardLook.SOFT else MagpieCard(last, background)
    settled = card.settled_at
    drawn_at, drawn = None, b""
    for number in range(count):
        at = min(number / fps, settled)
        if at != drawn_at:
            drawn_at, drawn = at, card.frame(at).tobytes()
        yield drawn


def _last_frame(video: Path, size: tuple[int, int]) -> Picture:
    width, height = size
    raw = run_tool(
        "ffmpeg",
        *("-sseof", f"-{LAST_FRAME_SEARCH_SECONDS}", "-i", video),
        *("-vf", f"reverse,{FROM_709},format=gbrp,format=rgb24", "-frames:v", "1"),
        *("-f", "rawvideo", "-pix_fmt", "rgb24"),
        timeout=600,
        while_working=True,
    )
    return np.frombuffer(raw, np.uint8).reshape(height, width, 3)


def encode_end_card(
    after: Path,
    output: Path,
    size: tuple[int, int],
    fps: float,
    frames: int,
    encoding: list[str],
    chosen: Signoff,
) -> None:
    last = _last_frame(after, size)
    drawn = card_frames(last, fps, frames, chosen.look, chosen.background)
    codec = ["-vf", FROM_RGB_FRAMES, *encoding]
    encode_frames(drawn, size, fps, output, "rgb24", codec)
