from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.state import UserError

type Gray = NDArray[np.uint8]
type Similarity = NDArray[np.float64]

TRACKED_LONG_EDGE = 960
MOST_POINTS = 4000
# Lowe's ratio for SIFT, and what a handheld phone clip needed to stay below one pixel.
CLEAR_MATCH = 0.75
MOST_PIXELS_OFF = 3.0
# On a handheld clip of a walking person, moments up to 7 s apart kept 70 or more.
FEWEST_POINTS = 25


class Scene:
    def __init__(self, held: Gray) -> None:
        self.finder = cv2.SIFT.create(MOST_POINTS)
        self.matcher = cv2.BFMatcher()
        self.points, self.descriptors = self.finder.detectAndCompute(held, None)

    def seen_in(self, picture: Gray) -> Similarity | None:
        points, descriptors = self.finder.detectAndCompute(picture, None)
        if any(
            each is None or len(each) < 2 for each in (descriptors, self.descriptors)
        ):
            return None
        clear = [
            best
            for best, second in self.matcher.knnMatch(
                descriptors, self.descriptors, k=2
            )
            if best.distance < CLEAR_MATCH * second.distance
        ]
        if len(clear) < FEWEST_POINTS:
            return None
        held = np.array([self.points[each.trainIdx].pt for each in clear])
        now = np.array([points[each.queryIdx].pt for each in clear])
        moved, agreeing = cv2.estimateAffinePartial2D(
            held, now, ransacReprojThreshold=MOST_PIXELS_OFF
        )
        if moved is None or int(agreeing.sum()) < FEWEST_POINTS:
            return None
        return np.asarray(moved, dtype=np.float64)


def held_points_in_the_picture(
    moved: Similarity, size: tuple[int, int], enlarge: float
) -> Similarity:
    middle = np.array(size) / 2
    turned = moved[:, :2] / enlarge
    start = moved[:, :2] @ middle + moved[:, 2] - turned @ middle
    return np.column_stack([turned, start])


def moves_from(held: Gray, pictures: Gray) -> NDArray[np.float64]:
    scene = Scene(held)
    height, width = held.shape
    middle = np.array([width / 2, height / 2])
    found = []
    for number, picture in enumerate(pictures):
        moved = scene.seen_in(picture)
        if moved is None:
            raise UserError(
                f"Picture {number + 1} of {len(pictures)} shows too little of what the "
                "camera sees at `hold`. Fix: hold a moment closer to this one, or a "
                "shorter part"
            )
        shift = moved[:, :2] @ middle + moved[:, 2] - middle
        size = np.hypot(moved[0, 0], moved[1, 0])
        found.append([*shift, np.arctan2(moved[1, 0], moved[0, 0]), size])
    return np.array(found)


def write_moves(
    path: Path, moves: NDArray[np.float64], scale: float, enlarge: float
) -> None:
    # vidstabtransform still reads its first file format: frame, shift right and down in
    # pixels, turn, percent of zoom. The newer one drops zoom and parts of a pixel.
    path.write_text(
        "".join(
            f"{number} {-right * scale:.4f} {-down * scale:.4f} {turn:.7f} "
            f"{100 * (1 - size / enlarge):.5f} 0\n"
            for number, (right, down, turn, size) in enumerate(moves, 1)
        )
    )
