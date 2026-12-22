import math
from collections.abc import Sequence
from itertools import pairwise
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers.planned import Picture, Plane, Share, smooth_step
from pocketmagpie.layers.subject import Subject

TRACED_AT = 2
NEVER = 9.0


class Drawn(NamedTuple):
    colour: Picture | NDArray[np.float32]
    cover: Plane
    arrives: Plane
    settles: Share


def resized(
    plane: np.ndarray, size: tuple[int, int], way: int = cv2.INTER_LINEAR
) -> Plane:
    return np.asarray(
        cv2.resize(plane.astype(np.float32), size, interpolation=way), np.float32
    )


def noise(size: tuple[int, int], blob: float, chance: np.random.Generator) -> Plane:
    width, height = size
    cells = max(2, math.ceil(height / blob)) + 3, max(2, math.ceil(width / blob)) + 3
    coarse = chance.normal(0, 1, cells).astype(np.float32)
    return resized(coarse, size, cv2.INTER_CUBIC)


def _along(plane: Plane, angles: Plane, reach: int) -> Plane:
    height, width = plane.shape
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    cos, sin = np.cos(angles), np.sin(angles)
    total, weights = np.zeros_like(plane), 0.0
    for step in range(-reach, reach + 1, 2):
        weight = math.exp(-((1.5 * step / reach) ** 2))
        total += weight * cv2.remap(
            plane, x + step * cos, y + step * sin, cv2.INTER_LINEAR, None, 1
        )
        weights += weight
    return np.asarray(total / weights, np.float32)


def shares_before(work: NDArray[np.float64]) -> NDArray[np.float64]:
    return (np.cumsum(work) - work) / max(float(work.sum()), 1e-6)


def line_field(
    picture: Picture,
    angles: Plane,
    subject: Subject,
    width: float,
    reach: Share,
    shortest: Share,
) -> Plane:
    grey = cv2.cvtColor(picture, cv2.COLOR_RGB2LAB)[..., 0].astype(np.float32)
    grey = np.asarray(cv2.GaussianBlur(grey, (0, 0), width), np.float32)
    darker = cv2.GaussianBlur(grey, (0, 0), 1.6 * width) - grey
    ridge = _along(np.asarray(darker, np.float32), angles, round(6 + 3 * width))
    usual = float(np.percentile(ridge, 90))
    faded = np.clip(subject.away / max(reach, 1e-3), 0, None)
    least = max(1.1, 0.75 * usual) * (0.8 + 1.6 * faded**2)
    found = ridge - least
    if reach < 1:
        found = np.where(subject.away > reach, -1, found)
    marked = np.asarray(found > 0, np.uint8)
    _, names, boxes, _ = cv2.connectedComponentsWithStats(marked)
    middle = np.minimum(
        boxes[:, :2] + boxes[:, 2:4] // 2, np.array(marked.shape)[::-1] - 1
    )
    away = subject.away[middle[:, 1], middle[:, 0]]
    needed = shortest * (1 + 3 * np.minimum(away / max(reach, 1e-3), 1))
    long = np.hypot(boxes[:, 2], boxes[:, 3]) >= needed * picture.shape[0]
    long[0] = True
    return np.where(long[names], found, -1.0).astype(np.float32)


def outline_field(subject: Subject, width: float) -> Plane:
    inside = (subject.mask > 0.5).astype(np.uint8)
    contours, _ = cv2.findContours(inside, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    field = np.zeros(inside.shape, np.uint8)
    height, across = inside.shape
    largest = max(map(cv2.contourArea, contours), default=0)
    for contour in contours:
        if cv2.contourArea(contour) < 0.02 * largest:
            continue
        points = contour[:, 0].astype(np.float32)
        smooth = np.stack(
            [_ring_smoothed(points[:, axis], height / 260) for axis in (0, 1)], axis=1
        )
        edge = (
            (points[:, 0] < 3)
            | (points[:, 0] > across - 4)
            | (points[:, 1] < 3)
            | (points[:, 1] > height - 4)
        )
        for start, end, off in zip(smooth, np.roll(smooth, -1, 0), edge, strict=True):
            if not off:
                ends = [
                    np.round(each * 16).astype(int).tolist() for each in (start, end)
                ]
                cv2.line(
                    field, ends[0], ends[1], 255, max(1, round(width)), cv2.LINE_AA, 4
                )
    soft = cv2.GaussianBlur(field, (0, 0), 0.8).astype(np.float32) / 255
    return np.asarray(3 * (soft - 0.4), np.float32)


def _ring_smoothed(values: NDArray[np.float32], by: float) -> NDArray[np.float32]:
    reach = math.ceil(3 * by)
    weights = np.exp(-0.5 * (np.arange(-reach, reach + 1) / by) ** 2)
    padded = np.pad(values, reach, "wrap")
    return np.convolve(padded, weights / weights.sum(), "valid").astype(np.float32)


def _traced(
    field: Plane, angles: Plane, order: NDArray[np.int64], longest: int
) -> list[list[tuple[int, int]]]:
    height, width = field.shape
    left = field > 0
    cos, sin = np.cos(angles), np.sin(angles)

    def onward(x: float, y: float, way: int) -> list[tuple[int, int]]:
        path: list[tuple[int, int]] = []
        across, down = cos[int(y), int(x)] * way, sin[int(y), int(x)] * way
        for _ in range(longest):
            column, row = int(x), int(y)
            to_x, to_y = float(cos[row, column]), float(sin[row, column])
            if to_x * across + to_y * down < 0:
                to_x, to_y = -to_x, -to_y
            across, down = to_x, to_y
            x, y = x + 2 * across, y + 2 * down
            if not (0 <= x < width and 0 <= y < height):
                break
            if field[int(y), int(x)] <= 0:
                break
            path.append((int(x), int(y)))
        return path

    paths = []
    for place in order.tolist():
        row, column = divmod(place, width)
        if not left[row, column]:
            continue
        path = [
            *reversed(onward(column, row, -1)),
            (column, row),
            *onward(column, row, 1),
        ]
        for x, y in path:
            left[max(0, y - 2) : y + 3, max(0, x - 2) : x + 3] = False
        paths.append(path)
    return paths


def pen_arrives(
    field: Plane,
    angles: Plane,
    subject: Subject,
    starts: Share,
    ends: Share,
    chance: np.random.Generator,
) -> Plane:
    height, width = field.shape
    size = max(8, width // TRACED_AT), max(8, height // TRACED_AT)
    peak = cv2.dilate(field, np.ones((3, 3), np.uint8))
    small = np.asarray(
        cv2.resize(peak, size, interpolation=cv2.INTER_NEAREST), np.float32
    )
    flow = np.asarray(
        cv2.resize(angles, size, interpolation=cv2.INTER_NEAREST), np.float32
    )
    away = cv2.resize(subject.away, size)
    mask = cv2.resize(subject.mask, size)
    rim = np.abs(cv2.GaussianBlur(mask, (0, 0), size[1] / 120) - 0.5) < 0.3
    turn = away + np.where(rim, 0, 0.12) + 0.10 * chance.random(away.shape)
    marked = np.flatnonzero(small.ravel() > 0)
    order = marked[np.argsort(turn.ravel()[marked], kind="stable")]
    paths = _traced(small, flow, order, max(12, size[1] // 9))
    arrives = np.full(small.shape, NEVER, np.float32)
    if not paths:
        return np.full(field.shape, NEVER, np.float32)
    long_lines_faster = 0.7
    work = np.array([len(path) ** long_lines_faster + 1.5 for path in paths])
    begun = shares_before(work)
    hand = 2.5 * work / work.sum() + 0.03
    times = starts + (ends - starts) * begun / (1 + hand.max())
    lasts = (ends - starts) * hand / (1 + hand.max())
    for path, start, long in reversed(
        list(zip(paths, times.tolist(), lasts.tolist(), strict=True))
    ):
        steps = max(len(path) - 1, 1)
        pieces = list(pairwise(path)) or [(path[0], path[0])]
        for number, (one, two) in enumerate(pieces):
            cv2.line(arrives, one, two, start + long * number / steps, 5)
    known = arrives < NEVER
    near = cv2.erode(arrives, np.ones((9, 9), np.uint8))
    arrives = np.where(known, arrives, np.asarray(near, np.float32))
    return resized(arrives, (width, height), cv2.INTER_NEAREST)


class Patchwork(NamedTuple):
    names: NDArray[np.int32]
    order: list[int]


def _rounded(names: NDArray[np.int32]) -> NDArray[np.int32]:
    height, width = names.shape
    small = width // 3, height // 3
    found = np.unique(names)
    shares = [
        cv2.GaussianBlur(
            cv2.resize((names == name).astype(np.float32), small), (0, 0), height / 200
        )
        for name in found.tolist()
    ]
    whole = [cv2.resize(share, (width, height)) for share in shares]
    return np.asarray(found[np.argmax(whole, axis=0)], np.int32)


def patchwork(names: NDArray[np.int32], subject: Subject) -> Patchwork:
    cut = _rounded(names) * 2 + (subject.mask > 0.5)
    found = np.unique(cut).tolist()
    away = {
        name: float(subject.away[cut == name].mean()) + (0 if name % 2 else 0.05)
        for name in found
    }
    return Patchwork(cut.astype(np.int32), sorted(found, key=lambda n: away[n]))


class Turn(NamedTuple):
    mine: NDArray[np.bool_]
    begins: Share
    lasts: Share


def _in_turn(areas: Patchwork, speed: float, least: Share) -> list[Turn]:
    work = np.array([(areas.names == name).sum() ** 0.5 for name in areas.order])
    hand = speed * work / max(float(work.sum()), 1e-6) + least
    return [
        Turn(areas.names == name, begins, min(lasts, 1 - begins))
        for name, begins, lasts in zip(
            areas.order, shares_before(work).tolist(), hand.tolist(), strict=True
        )
    ]


def swept(
    areas: Patchwork,
    starts: Share,
    ends: Share,
    width: float,
    slants: Sequence[float],
    chance: np.random.Generator,
) -> tuple[Plane, Plane]:
    size = areas.names.shape[::-1]
    y, x = np.mgrid[0 : size[1], 0 : size[0]].astype(np.float32)
    wobble = noise(size, 90, chance) * 0.16 * width
    arrives, across = np.full(areas.names.shape, NEVER, np.float32), np.zeros_like(x)
    for number, (mine, begins, lasts) in enumerate(_in_turn(areas, 1.8, 0.06)):
        slant = slants[number % len(slants)] + chance.normal(0, 0.12)
        along = (x * math.cos(slant) + y * math.sin(slant))[mine]
        beside = (y * math.cos(slant) - x * math.sin(slant) + wobble)[mine]
        along = (along - along.min()) / max(float(np.ptp(along)), 1)
        rows = (beside - beside.min()) / width
        row = np.floor(rows)
        forth = np.where(row % 2 > 0, 1 - along, along)
        done = (row + forth) / (float(row.max()) + 1)
        arrives[mine] = starts + (ends - starts) * (begins + lasts * done)
        across[mine] = rows - row
    return arrives, across


def bloomed(
    areas: Patchwork, starts: Share, ends: Share, chance: np.random.Generator
) -> Plane:
    size = areas.names.shape[::-1]
    height = size[1]
    uneven = 0.10 * noise(size, 70, chance) + 0.04 * noise(size, 18, chance)
    arrives = np.full(areas.names.shape, NEVER, np.float32)
    y, x = np.mgrid[0:height, 0 : size[0]].astype(np.float32) / height
    for mine, begins, lasts in _in_turn(areas, 2.6, 0.12):
        places = np.flatnonzero(mine)
        row, column = divmod(int(chance.choice(places)), size[0])
        far = np.hypot(x[mine] - column / height, y[mine] - row / height)
        spread = far / max(float(far.max()), 1e-6) + uneven[mine]
        low, high = float(spread.min()), float(spread.max())
        done = (spread - low) / max(high - low, 1e-6)
        arrives[mine] = starts + (ends - starts) * (begins + lasts * done)
    return arrives


def kept_near(
    subject: Subject, reach: Share, rough: float, chance: np.random.Generator
) -> Plane:
    if reach >= 1:
        return np.ones_like(subject.away)
    if reach <= 0:
        return subject.mask
    size = subject.away.shape[::-1]
    edge = subject.away + rough * noise(size, 60, chance)
    near = smooth_step(reach + 0.02, reach - 0.02, edge)
    return np.maximum(near, subject.mask)


def patches_over(marked: NDArray[np.bool_], least: Share) -> NDArray[np.bool_]:
    _, names, sizes, _ = cv2.connectedComponentsWithStats(marked.astype(np.uint8))
    large = sizes[:, cv2.CC_STAT_AREA] >= least * marked.size
    large[0] = False
    return np.asarray(large[names], np.bool_)
