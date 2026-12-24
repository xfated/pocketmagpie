from collections.abc import Iterable

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.presets import fit

ROWS_AT_A_TIME = 128
BRIGHTEST = 65535
# On a handheld clip of stepping stones, a mossy rock 25 pictures apart was a smear without
# this, and sharp after two rounds.
ROUNDS = 2
FLOW_LONG_EDGE = 640
LEAST_FLOW_EDGE = 16
SPREAD_PIXELS = 12
SPREAD_FAR_PIXELS = 60
ENOUGH_KNOWN_NEARBY = 0.1
WHOLLY = 0.99

Mask = NDArray[np.bool_]
Deep = NDArray[np.uint16]
Gray = NDArray[np.uint8]
Flow = NDArray[np.float32]


def settle(samples: Deep, covered: Mask, still: Deep, hidden: Mask) -> None:
    small = _flow_size(still)
    still_gray, sample_grays = (
        _gray(still, small),
        [_gray(each, small) for each in samples],
    )
    seen = np.stack([_wholly(~each, small) for each in covered])
    in_still = _wholly(~hidden, small)
    finder = cv2.DISOpticalFlow.create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)

    no_motion = np.zeros((*still_gray.shape, 2), np.float32)

    def flows(target: Gray, known: Iterable[Mask]) -> list[Flow]:
        return [
            _carried_into_the_unknown(
                finder.calc(target, picture, no_motion.copy()), clear
            )
            for picture, clear in zip(sample_grays, known, strict=True)
        ]

    paths = flows(still_gray, seen & in_still)
    for _ in range(ROUNDS):
        background = _background(sample_grays, seen, paths, still_gray)
        paths = flows(np.where(in_still, still_gray, background), seen)
    high, wide = still.shape[1:]
    to_full_size = np.array([wide / small[0], high / small[1]], np.float32)
    for sample, behind, path in zip(samples, covered, paths, strict=True):
        full = cv2.resize(path, (wide, high)) * to_full_size
        for channel in sample:
            channel[:] = _along(channel, full)
        behind[:] = _along(behind.astype(np.uint8), full, cv2.INTER_NEAREST) > 0


def _flow_size(picture: Deep) -> tuple[int, int]:
    high, wide = picture.shape[1:]
    small = fit(wide, high, FLOW_LONG_EDGE)
    return max(LEAST_FLOW_EDGE, small[0]), max(LEAST_FLOW_EDGE, small[1])


def _gray(picture: Deep, size: tuple[int, int]) -> Gray:
    light = picture.mean(axis=0) * (255 / BRIGHTEST)
    small = cv2.resize(light, size, interpolation=cv2.INTER_AREA)
    return np.asarray(small.round(), np.uint8)


def _wholly(mask: Mask, size: tuple[int, int]) -> Mask:
    share = cv2.resize(mask.astype(np.float32), size, interpolation=cv2.INTER_AREA)
    return np.asarray(share > WHOLLY)


def _background(
    sample_grays: list[Gray], seen: Mask, paths: list[Flow], still: Gray
) -> Gray:
    moved = np.stack(
        [_along(each, path) for each, path in zip(sample_grays, paths, strict=True)]
    )
    evenly_lit = np.zeros((len(sample_grays), 1), np.int32)
    usual, unseen = median_of_seen(moved[:, None].astype(np.uint16), ~seen, evenly_lit)
    return np.where(unseen, still, usual[0]).astype(np.uint8)


def _carried_into_the_unknown(path: NDArray[np.generic], known: Mask) -> Flow:
    weight = known.astype(np.float32)
    weighted = np.asarray(path, np.float32) * weight[..., None]

    def around(pixels: int) -> tuple[Flow, Flow]:
        share = cv2.GaussianBlur(weight, (0, 0), pixels)[..., None]
        total = cv2.GaussianBlur(weighted, (0, 0), pixels)
        average = total / np.maximum(share, np.finfo(np.float32).eps)
        return np.asarray(average, np.float32), np.asarray(share, np.float32)

    near, known_nearby = around(SPREAD_PIXELS)
    far, _ = around(SPREAD_FAR_PIXELS)
    trust = np.clip(known_nearby / ENOUGH_KNOWN_NEARBY, 0, 1)
    carried = near * trust + far * (1 - trust)
    return np.where(known[..., None], path, carried).astype(np.float32)


def _along[Kind: (np.uint8, np.uint16)](
    picture: NDArray[Kind], path: Flow, how: int = cv2.INTER_CUBIC
) -> NDArray[Kind]:
    high, wide = path.shape[:2]
    down, across = np.mgrid[:high, :wide].astype(np.float32)
    drawn = cv2.remap(
        picture,
        across + path[..., 0],
        down + path[..., 1],
        how,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return np.asarray(drawn, picture.dtype)


def median_of_seen(
    samples: Deep, covered: Mask, lights: NDArray[np.int32]
) -> tuple[Deep, Mask]:
    background = np.zeros(samples.shape[1:], np.uint16)
    times_seen = (~covered).sum(axis=0)
    for top in range(0, samples.shape[2], ROWS_AT_A_TIME):
        rows = slice(top, top + ROWS_AT_A_TIME)
        lit = samples[:, :, rows] + lights[:, :, None, None]
        lit = np.clip(lit, 0, BRIGHTEST)
        hidden = np.broadcast_to(covered[:, None, rows], lit.shape)
        ordered = np.sort(np.where(hidden, BRIGHTEST + 1, lit), axis=0)
        seen = np.maximum(times_seen[None, None, rows], 1)
        seen = np.broadcast_to(seen, (1, *ordered.shape[1:]))
        low = np.take_along_axis(ordered, (seen - 1) // 2, axis=0)[0]
        high = np.take_along_axis(ordered, seen // 2, axis=0)[0]
        background[:, rows] = np.minimum((low + high) // 2, BRIGHTEST)
    return background, times_seen == 0
