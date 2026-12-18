from collections.abc import Iterable
from itertools import pairwise

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import Features, clip_features, pictures_per_second
from pocketmagpie.proxies import proxy_path, ready_proxy
from pocketmagpie.scan import File
from pocketmagpie.state import (
    Folder,
    SceneSettings,
    Seconds,
    State,
    folder_settings,
)

SCENES_VERSION = 1
WINDOW_SECONDS = 3
HISTOGRAM_BINS = [16, 4, 4]

Picture = NDArray[np.uint8]
Histogram = NDArray[np.float32]


class Changes(State):
    changes: list[float]


class Scene(State):
    start: Seconds
    end: Seconds
    still: Seconds


def clip_scenes(folder: Folder, file: File) -> list[Scene]:
    assert file.video
    length = min(file.video.duration, clip_features(folder, file).length)
    return scene_bounds(
        change_curve(folder, file), length, folder_settings(folder).scenes
    )


def change_curve(folder: Folder, file: File) -> list[float]:
    method = folder_settings(folder).scenes.method
    if method == "tones":
        return tone_changes(clip_features(folder, file))
    path = folder.state / "cache/scenes"
    path /= f"{proxy_path(folder, file).stem}-{SCENES_VERSION}.json"
    if path.exists():
        return Changes.load(path).changes
    pictures = pictures_per_second(ready_proxy(folder, file), file)
    changes = colour_changes(pictures)
    path.parent.mkdir(parents=True, exist_ok=True)
    Changes(changes=changes).save(path)
    return changes


def tone_changes(features: Features) -> list[float]:
    names = ("light", "black", "white", "red", "blue")
    rows = [[getattr(tone, name) for name in names] for tone in features.tones]
    jumps = [
        sum(
            abs(x - y) for x, y in zip(before, after) if x is not None and y is not None
        )
        for before, after in pairwise(rows)
    ]
    return [0.0] + [round(jump, 4) for jump in jumps]


def colour_changes(pictures: Iterable[Picture]) -> list[float]:
    histograms = [colour_histogram(picture) for picture in pictures]
    changes = []
    for second in range(len(histograms)):
        before = histograms[max(0, second - WINDOW_SECONDS) : second]
        after = histograms[second : second + WINDOW_SECONDS]
        if before and after:
            far = cv2.compareHist(
                np.mean(before, 0), np.mean(after, 0), cv2.HISTCMP_BHATTACHARYYA
            )
            changes.append(round(float(far), 4))
        else:
            changes.append(0.0)
    return changes


def scene_bounds(
    changes: list[float], length: Seconds, settings: SceneSettings
) -> list[Scene]:
    shortest = settings.min_seconds
    cuts: list[int] = []
    for second in sorted(range(len(changes)), key=lambda s: (-changes[s], s)):
        if changes[second] < settings.threshold:
            break
        fits = shortest <= second <= length - shortest
        if fits and all(abs(second - other) >= shortest for other in cuts):
            cuts.append(second)
    edges = [0, *sorted(cuts), length]
    return [
        Scene(start=start, end=end, still=round((start + end) / 2, 3))
        for start, end in pairwise(edges)
    ]


def colour_histogram(picture: Picture) -> Histogram:
    hsv = cv2.cvtColor(picture, cv2.COLOR_RGB2HSV)
    counts = cv2.calcHist(
        [hsv], [0, 1, 2], None, HISTOGRAM_BINS, [0, 180, 0, 256, 0, 256]
    )
    return (counts / counts.sum()).astype(np.float32)
