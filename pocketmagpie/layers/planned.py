import cv2
import numpy as np
from numpy.typing import NDArray

Picture = NDArray[np.uint8]
Plane = NDArray[np.float32]
Share = float

PLAN_LINES = 960
MOST_ACROSS, FEWEST_ACROSS = 1920, 48


def smooth_step(low: float, high: float, values: np.ndarray) -> Plane:
    risen = np.clip((values - low) / (high - low), 0, 1)
    return np.asarray(risen * risen * (3 - 2 * risen), np.float32)


def planned_picture(picture: Picture) -> Picture:
    height, width = picture.shape[:2]
    scale = min(PLAN_LINES / height, MOST_ACROSS / width)
    size = [max(FEWEST_ACROSS, round(side * scale)) for side in (width, height)]
    way = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    return np.asarray(cv2.resize(picture, size, interpolation=way), np.uint8)
