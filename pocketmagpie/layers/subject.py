from collections.abc import Sequence
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers.planned import Picture, Plane, Share, smooth_step

TRACE_LINES = 320
BAND = 0.03
STANDS_OUT = 0.5


class Subject(NamedTuple):
    mask: Plane
    away: Plane


def _filled(points: Sequence[tuple[Share, Share]], size: tuple[int, int]) -> Picture:
    mask = np.zeros(size[::-1], np.uint8)
    placed = np.round(np.array(points, float) * size).astype(np.int32)
    cv2.fillPoly(mask, [placed], 1)
    outer, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return np.asarray(cv2.drawContours(mask, outer, -1, 1, cv2.FILLED), np.uint8)


def _fitted_to_its_edges(picture: Picture, rough: Picture) -> Picture:
    deepest = float(cv2.distanceTransform(rough, cv2.DIST_L2, 5).max())
    reach = max(2, round(min(BAND * rough.shape[0], 0.4 * deepest)))
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1,) * 2)
    labels = np.where(rough > 0, cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
    labels[cv2.dilate(rough, disc) == 0] = cv2.GC_BGD
    labels[cv2.erode(rough, disc) > 0] = cv2.GC_FGD
    if not ((labels == cv2.GC_BGD).any() and (labels == cv2.GC_FGD).any()):
        return rough
    cv2.setRNGSeed(1)
    models = np.zeros((1, 65)), np.zeros((1, 65))
    bgr = cv2.cvtColor(picture, cv2.COLOR_RGB2BGR)
    cv2.grabCut(bgr, labels, (0, 0, 1, 1), *models, 5, cv2.GC_INIT_WITH_MASK)
    inside = np.isin(labels, (cv2.GC_FGD, cv2.GC_PR_FGD)).astype(np.uint8)
    tidy = cv2.morphologyEx(inside, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    if not 0.6 < tidy.sum() / rough.sum() < 1.35:
        return rough
    return np.asarray(cv2.medianBlur(tidy, 5), np.uint8)


def _what_stands_out(picture: Picture) -> Picture:
    height, width = picture.shape[:2]
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    away = np.hypot((x / width - 0.5) * width / height, y / height - 0.52)
    lab = cv2.cvtColor(picture, cv2.COLOR_RGB2LAB).astype(np.float32)
    odd = np.linalg.norm(lab - lab.mean(axis=(0, 1)), axis=2)
    busy = cv2.absdiff(picture, cv2.GaussianBlur(picture, (0, 0), 2)).max(axis=2)
    reach = height / 30
    drawn_to = cv2.GaussianBlur(odd / 60 + busy.astype(np.float32) / 40, (0, 0), reach)
    drawn_to = drawn_to * np.exp(-((away / 0.32) ** 2))
    return np.asarray(drawn_to > STANDS_OUT * drawn_to.max(), np.uint8)


def subject_of(
    picture: Picture, points: Sequence[tuple[Share, Share]] | None
) -> Subject:
    height, width = picture.shape[:2]
    scale = min(1.0, TRACE_LINES / height)
    size = max(8, round(width * scale)), max(8, round(height * scale))
    small = np.asarray(
        cv2.resize(picture, size, interpolation=cv2.INTER_AREA), np.uint8
    )
    if points:
        inside = _fitted_to_its_edges(small, _filled(points, size))
    else:
        inside = _what_stands_out(small)
    if not inside.any():
        inside[:] = 1
    away = cv2.distanceTransform(1 - inside, cv2.DIST_L2, 5) / size[1]
    soft = cv2.GaussianBlur(
        cv2.resize(inside.astype(np.float32), (width, height)), (0, 0), height / 400
    )
    furthest = max(float(away.max()), 1e-6)
    return Subject(
        smooth_step(0.35, 0.65, soft),
        np.asarray(cv2.resize(away / furthest, (width, height)), np.float32),
    )
