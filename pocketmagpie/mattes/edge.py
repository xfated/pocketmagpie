from math import ceil, floor
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.cutouts import SavedCutouts
from pocketmagpie.state import Seconds

SPECK_WINDOW = 5
ROW_SIGMA_HEIGHT_PART = 0.004
NARROWEST_SIGMA_FRAMES = 0.5
# A cut-out's edge was measured to shake by up to 8 px of 540 between
# frames, so a larger step back is another part of the object, as when a head leaves first.
MOST_SHAKE_BACK_WIDTH_PART = 0.04
NEARLY_OUT = 0.2
CURVE_TERMS = 3
FULL_WIDTH = 0.99
HALFWAY = 0.5
# On a real passer-by, an edge drawn this far inside the coat isn't noticed, while a line of
# the old place left behind the back is.
OVERSHOOT_PERCENTILE = 90
WHITE = 255

Edges = NDArray[np.float32]


class Crossing(NamedTuple):
    first_seen: int
    edges: Edges


def _trailing_edge(seen: NDArray[np.bool_]) -> Edges:
    height, width = seen.shape
    rows = np.flatnonzero(seen.any(axis=1))
    nearest = rows[np.abs(np.arange(height)[:, None] - rows).argmin(axis=1)]
    ends = width - seen[nearest, ::-1].argmax(axis=1)
    return np.asarray(ends / width, np.float32)


def _without_specks(edges: Edges) -> Edges:
    return np.asarray(cv2.medianBlur(edges, SPECK_WINDOW), np.float32)


def _over_the_gaps(numbers: NDArray[np.intp], edges: Edges) -> Edges:
    every = np.arange(numbers[0], numbers[-1] + 1)
    filled = [np.interp(every, numbers, row) for row in edges.T]
    return np.stack(filled, axis=1).astype(np.float32)


def _still_filled(edges: Edges) -> NDArray[np.bool_]:
    least = np.minimum.accumulate(edges, axis=0)
    filled = (edges >= FULL_WIDTH) & (least >= HALFWAY)
    return np.logical_or.accumulate(filled[::-1], axis=0)[::-1]


def _without_leaps_back(edges: Edges) -> Edges:
    least = np.minimum.accumulate(edges, axis=0)
    leapt = edges > least + MOST_SHAKE_BACK_WIDTH_PART
    return np.where(leapt, np.where(least < NEARLY_OUT, 0, least), edges)


def _local_curve_weights(frames: int, sigma: float) -> NDArray[np.float64]:
    times = np.arange(frames, dtype=float)
    fits = []
    for now in times:
        away = times - now
        weights = np.exp(-0.25 * (away / sigma) ** 2)
        powers = np.vander(away, min(frames, CURVE_TERMS), increasing=True)
        fits.append(np.linalg.pinv(powers * weights[:, None])[0] * weights)
    return np.array(fits)


def _steadied(edges: Edges, sigma: float) -> Edges:
    leaving = edges < FULL_WIDTH
    crossing_rows = leaving & (edges > 0)
    if not sigma or not crossing_rows.any():
        return edges
    steady = edges.copy()
    starts = (~leaving).sum(axis=0)
    for start in np.unique(starts[starts < len(edges)]):
        rows = starts == start
        weights = _local_curve_weights(
            len(edges) - start, max(sigma, NARROWEST_SIGMA_FRAMES)
        )
        steady[start:, rows] = weights @ edges[start:, rows]
    overshoot = np.percentile((steady - edges)[crossing_rows], OVERSHOOT_PERCENTILE)
    return np.where(leaving, steady - max(0, overshoot), 1).astype(np.float32)


def _even_over_rows(edges: Edges) -> Edges:
    sigma = ROW_SIGMA_HEIGHT_PART * edges.shape[1]
    window = 2 * int(np.ceil(3 * sigma)) + 1
    blurred = cv2.GaussianBlur(
        edges, (window, 1), sigma, borderType=cv2.BORDER_REPLICATE
    )
    return np.asarray(blurred, np.float32)


def crossing(cut: SavedCutouts, turns: int, smooth: Seconds) -> Crossing | None:
    found = {
        number: _trailing_edge(seen)
        for number in np.flatnonzero(cut.present).tolist()
        if (seen := np.rot90(cut.matte(number), turns) > 0).any()
    }
    if not found:
        return None
    numbers = np.array(list(found))
    raw = _without_specks(np.stack(list(found.values())))
    whole = _over_the_gaps(numbers, raw)
    entered = np.where(_still_filled(whole), 1, whole).astype(np.float32)
    steady = _steadied(_without_leaps_back(entered), smooth / 2 * cut.fps)
    never_back = np.minimum.accumulate(steady, axis=0)
    return Crossing(int(numbers[0]), _even_over_rows(never_back))


def _at_rows(edge: Edges, rows: int) -> Edges:
    return np.asarray(cv2.resize(edge[:, None], (1, rows)), np.float32).ravel()


def _edge_since(edges: Edges, since: float) -> Edges:
    last = len(edges) - 1
    if since < 0:
        return np.asarray(edges[0] + _steady_step(edges[:3]) * since)
    if since > last:
        return np.asarray(edges[last] + _steady_step(edges[-3:]) * (since - last))
    low, high = floor(since), ceil(since)
    return np.asarray(edges[low] + (edges[high] - edges[low]) * (since - low))


def _steady_step(edges: Edges) -> Edges:
    steps = np.diff(edges, axis=0)
    if not len(steps):
        return np.zeros_like(edges[0])
    keeps_on = (np.sign(steps) == np.sign(steps[0])).all(axis=0)
    slowest = np.sign(steps[0]) * np.abs(steps).min(axis=0)
    return np.where(keeps_on, slowest, 0).astype(np.float32)


def shown_up_to(
    crossings: list[Crossing | None],
    numbers: list[float],
    shape: tuple[int, int],
    grown_pixels: int,
) -> NDArray[np.uint8]:
    entered = [
        (each, number - each.first_seen)
        for each, number in zip(crossings, numbers, strict=True)
        if each and (number >= each.first_seen or not each.first_seen)
    ]
    if not entered:
        return np.full(shape, WHITE, np.uint8)
    rows, columns = shape
    still_crossing = [
        _at_rows(_edge_since(each.edges, since), rows)
        for each, since in entered
        if since < len(each.edges)
    ]
    if not still_crossing:
        return np.zeros(shape, np.uint8)
    edge = np.max(still_crossing, axis=0)
    reach = np.where(edge > 0, edge * columns + grown_pixels, 0)
    covered = np.clip(reach[:, None] - np.arange(columns, dtype=np.float32), 0, 1)
    return np.rint(covered * WHITE).astype(np.uint8)
