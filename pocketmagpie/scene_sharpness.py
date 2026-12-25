import math
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise, starmap
from statistics import median
from typing import Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import scopes
from pocketmagpie.assemble import Revision, load_revision
from pocketmagpie.edit import inset_numbered
from pocketmagpie.insets import SOFT, Inset
from pocketmagpie.presets import presets
from pocketmagpie.render import PlannedSize, reel_frames
from pocketmagpie.scene_light import moments_over_shots
from pocketmagpie.sheets import still_picture
from pocketmagpie.state import Folder, State, UserError

# On 11 frames of a real edit, blurred by 0 to 6 pixels and encoded as a draft, two
# blurs read a picture of leaves half as soft as one of a boat. With three, every
# steady frame gave 1.1 to 1.9, and 3 to 4.4 with 4 pixels of blur.
BLURS = 1.0, 2.0, 4.0
EDGE_POWER, LINE_POWER = 0.5, 1.2
LARGEST_READ_AT_FULL_SIZE = 6
SPREADS = np.arange(0, 12, 0.05)
STRONGEST_PERCENT = 5
STEEPEST_PERCENT = 0.1
SHARE_OF_THE_STEEPEST = 0.5
LINES_ACROSS = 1.2
LEAST_SEEN_PIXELS = 1.5
LEAST_CONTRAST = 8
LEAST_STEEPNESS = 1e-3
FEWEST_EDGE_PIXELS = 50
SOLID = 0.95
CLEAR_OF_THE_EDGE_PIXELS = 5
AROUND = 0.5
FILLS = "white", "black"

Gray = NDArray[np.uint8]
Mask = NDArray[np.bool_]
Verdict = Literal["alike", "too sharp", "too soft"]


class SceneSharpness(State):
    inset: int
    clip: str
    over: list[int]
    verdict: Verdict
    inset_spread: float
    scene_spread: float
    soft: float


class _Seen(NamedTuple):
    laid: Gray
    white: Gray
    black: Gray
    bare: Gray


def scene_sharpness(folder: Folder, number: int) -> SceneSharpness:
    cut = load_revision(folder)
    inset = inset_numbered(cut.insets, number)
    if inset.fill or inset.paint:
        raise UserError(
            f"Inset {number} shows a flat colour or a painting and not its footage. "
            "Fix: name an inset without fill or paint"
        )
    if inset.window or inset.matte_over == "frame":
        raise UserError(
            f"Inset {number} has window or matte_over frame, where soft is not allowed. "
            "Fix: give the inset a box of its own"
        )
    laid, moments = moments_over_shots(folder, cut, number)
    size = scopes.size_of_whole_pictures(folder)
    spreads = [
        (own, scene)
        for seen in _drawn(folder, cut, inset, [slot for _, slot in moments], size)
        if (own := _spread(seen.laid, _solid(seen))) is not None
        and (scene := _spread(seen.bare, _around(_solid(seen)))) is not None
    ]
    if not spreads:
        raise UserError(
            f"Inset {number}, or the shot under it, has too few clear edges to "
            "measure. Fix: compare the two on a still, zoomed in"
        )
    own, scene = (median(each) for each in zip(*spreads, strict=True))
    missing = math.sqrt(max(0, scene**2 - own**2))
    spare = math.sqrt(max(0, own**2 - scene**2))
    verdict: Verdict = "alike"
    if max(missing, spare) >= LEAST_SEEN_PIXELS:
        verdict = "too sharp" if missing else "too soft"
    return SceneSharpness(
        inset=number,
        clip=laid.file.clip or "",
        over=sorted({shot.number for shot, _ in moments}),
        verdict=verdict,
        inset_spread=round(own / size.height, 5),
        scene_spread=round(scene / size.height, 5),
        soft=min(SOFT.high, round(missing / size.height, 5))
        if verdict == "too sharp"
        else 0,
    )


def _drawn(
    folder: Folder, cut: Revision, inset: Inset, frames: list[int], size: PlannedSize
) -> list[_Seen]:
    crisp_box = inset.box.model_copy(update={"soft": 0, "opacity": 1})
    plain = {"flash": None, "shadow": None, "outline": None, "blend": "normal"}
    shown = inset.model_copy(update={"box": crisp_box, **plain})
    white, black = (
        shown.model_copy(update={"fill": each, "print": None}) for each in FILLS
    )
    fps = presets(folder).formats[size.format].fps

    def seen(this: Inset) -> list[Gray]:
        others_in_place = [
            this if each is inset else _clear(each) for each in cut.insets
        ]
        alone = cut.model_copy(
            update={"insets": others_in_place, "effects": [], "collages": []}
        )
        stills = reel_frames(folder, alone, size.format, frames)
        with ThreadPoolExecutor() as threads:
            pictures = threads.map(
                lambda frame: still_picture(stills[frame], size, fps), frames
            )
            return [
                np.asarray(cv2.cvtColor(each, cv2.COLOR_BGR2GRAY), np.uint8)
                for each in pictures
            ]

    drawn = map(seen, (shown, white, black, _clear(inset)))
    return list(starmap(_Seen, zip(*drawn, strict=True)))


def _clear(inset: Inset) -> Inset:
    box = inset.box.model_copy(update={"opacity": 0})
    return inset.model_copy(update={"box": box})


def _solid(seen: _Seen) -> Mask:
    shown = seen.white.astype(np.float32) - seen.black > SOLID * 255
    clear = 2 * CLEAR_OF_THE_EDGE_PIXELS + 1
    inside = cv2.erode(
        shown.astype(np.uint8), np.ones((clear, clear), np.uint8), borderValue=0
    )
    return np.asarray(inside > 0)


def _around(solid: Mask) -> Mask:
    around = np.zeros_like(solid)
    if solid.any():
        rows, columns = (np.flatnonzero(solid.any(axis=axis)) for axis in (1, 0))
        spans = []
        for places in (rows, columns):
            first, last = int(places[0]), int(places[-1])
            more = round(AROUND * (last - first + 1))
            spans.append(slice(max(0, first - more), last + more + 1))
        around[tuple(spans)] = True
    return around


def _spread(picture: Gray, where: Mask) -> float | None:
    if not where.any():
        return None
    steepness = [_steepness(picture, blur) for blur in BLURS]
    edges = _clearest_edges(steepness[0], where)
    if np.count_nonzero(edges) < FEWEST_EDGE_PIXELS:
        return None
    logs = [np.log(np.maximum(each[edges], LEAST_STEEPNESS)) for each in steepness]
    lost = [float(np.median(finer - coarser)) for finer, coarser in pairwise(logs)]
    # After a blur of b, an edge of spread s is (s^2 + b^2) ^ -0.5 as steep, and a thin
    # line (s^2 + b^2) ^ -1. Leaves and faces lie in between, so the power is fitted too.
    first, second = (
        np.log((SPREADS**2 + coarser**2) / (SPREADS**2 + finer**2))
        for finer, coarser in pairwise(BLURS)
    )
    power = (lost[0] * first + lost[1] * second) / (first**2 + second**2)
    power = np.clip(power, EDGE_POWER, LINE_POWER)
    misses = (power * first - lost[0]) ** 2 + (power * second - lost[1]) ** 2
    spread = float(SPREADS[np.argmin(misses)])
    if spread < LARGEST_READ_AT_FULL_SIZE:
        return spread
    half = picture.shape[1] // 2, picture.shape[0] // 2
    smaller = np.asarray(
        cv2.resize(picture, half, interpolation=cv2.INTER_AREA), np.uint8
    )
    there = cv2.resize(where.astype(np.uint8), half, interpolation=cv2.INTER_NEAREST)
    read_there = _spread(smaller, np.asarray(there > 0))
    return spread if read_there is None else 2 * read_there


def _clearest_edges(steepness: NDArray[np.float32], where: Mask) -> Mask:
    strong, steepest = np.percentile(
        steepness[where], (100 - STRONGEST_PERCENT, 100 - STEEPEST_PERCENT)
    )
    edges = where & (steepness > max(strong, LEAST_CONTRAST))
    steep = edges & (steepness > SHARE_OF_THE_STEEPEST * steepest)
    across_the_place = LINES_ACROSS * math.sqrt(np.count_nonzero(where))
    return np.asarray(steep if np.count_nonzero(steep) > across_the_place else edges)


def _steepness(picture: Gray, blur: float) -> NDArray[np.float32]:
    blurred = cv2.GaussianBlur(picture.astype(np.float32), (0, 0), blur)
    across, down = (cv2.Sobel(blurred, cv2.CV_32F, *way) for way in ((1, 0), (0, 1)))
    return np.asarray(np.hypot(across, down), np.float32)
