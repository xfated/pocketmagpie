from collections.abc import Iterable
from itertools import pairwise
from math import ceil, floor
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import health
from pocketmagpie.analyse import (
    MEASURING_VERSION,
    Features,
    clip_features,
    pictures_per_second,
)
from pocketmagpie.proxies import (
    ProxySetup,
    clips,
    proxy_path,
    proxy_setup,
    ready_proxy,
)
from pocketmagpie.scan import File
from pocketmagpie.state import (
    Folder,
    SceneSettings,
    Seconds,
    State,
    UserError,
    folder_settings,
)
from pocketmagpie.tools import stream_values

SCENES_VERSION = 2
# Chosen on 53 real camera walks.
SPLIT_EDGE_SECONDS = 8
WINDOW_SECONDS = 3
HISTOGRAM_BINS = [16, 4, 4]

Picture = NDArray[np.uint8]
Histogram = NDArray[np.float32]


class Changes(State):
    changes: list[float]
    length: Seconds


class Scene(State):
    start: Seconds
    end: Seconds
    still: Seconds


def clip_scenes(folder: Folder, file: File) -> list[Scene]:
    setup = proxy_setup(folder)
    path = _changes_path(folder, file, setup)
    if not path.exists():
        _measure(folder, file, path)
    return _scenes_of(Changes.load(path), setup.settings.scenes)


def saved_scenes(
    folder: Folder, file: File, setup: ProxySetup | None = None
) -> list[Scene] | None:
    assert file.video
    if file.kind == "photo":
        return [_scene(0, file.video.duration)]
    setup = setup or proxy_setup(folder)
    path = _changes_path(folder, file, setup)
    if not path.exists():
        return None
    return _scenes_of(Changes.load(path), setup.settings.scenes)


def clips_without_scenes(folder: Folder) -> list[File]:
    setup = proxy_setup(folder)
    return [
        file
        for file in clips(folder)
        if file.kind != "photo"
        and proxy_path(folder, file, setup).exists()
        and not _changes_path(folder, file, setup).exists()
    ]


def find_scenes(folder: Folder) -> int:
    health.wait_for_room("finding scenes", folder_settings(folder).health)
    setup = proxy_setup(folder)
    failed = 0
    for file in clips_without_scenes(folder):
        try:
            _measure(folder, file, _changes_path(folder, file, setup))
        except UserError:
            failed += 1
    return failed


def _changes_path(folder: Folder, file: File, setup: ProxySetup) -> Path:
    name = f"{proxy_path(folder, file, setup).stem}-{SCENES_VERSION}"
    if setup.settings.scenes.method == "tones":
        name += f"-tones-{MEASURING_VERSION}"
    return folder.state / "cache/scenes" / f"{name}.json"


def _measure(folder: Folder, file: File, path: Path) -> None:
    assert file.video
    proxy = ready_proxy(folder, file)
    if folder_settings(folder).scenes.method == "tones":
        changes = tone_changes(clip_features(folder, file))
    else:
        changes = colour_changes(pictures_per_second(proxy, file))
    [length] = map(float, stream_values(proxy, "duration"))
    path.parent.mkdir(parents=True, exist_ok=True)
    Changes(changes=changes, length=min(file.video.duration, length)).save(path)


def _scenes_of(found: Changes, settings: SceneSettings) -> list[Scene]:
    return scene_bounds(found.changes, found.length, settings)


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
    for start, end in pairwise(list(edges)):
        edges += split_long(changes, start, end, settings.max_seconds)
    return [_scene(start, end) for start, end in pairwise(sorted(edges))]


def split_long(
    changes: list[float], start: Seconds, end: Seconds, longest: Seconds
) -> list[int]:
    if end - start <= longest:
        return []
    edge = min(SPLIT_EDGE_SECONDS, longest / 2)
    fits = range(ceil(start + edge), min(len(changes), floor(end - edge) + 1))
    if not fits:
        return []
    cut = max(fits, key=lambda second: changes[second])
    return [
        *split_long(changes, start, cut, longest),
        cut,
        *split_long(changes, cut, end, longest),
    ]


def _scene(start: Seconds, end: Seconds) -> Scene:
    return Scene(start=start, end=end, still=round((start + end) / 2, 3))


def colour_histogram(picture: Picture) -> Histogram:
    hsv = cv2.cvtColor(picture, cv2.COLOR_RGB2HSV)
    counts = cv2.calcHist(
        [hsv], [0, 1, 2], None, HISTOGRAM_BINS, [0, 180, 0, 256, 0, 256]
    )
    return (counts / counts.sum()).astype(np.float32)
