import sys
from statistics import median
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.scan import Video
from pocketmagpie.state import Seconds, State

type Box = tuple[float, float, float, float]
Mode = Literal["fill", "fit"]

# On nine real clips, people who were smaller than this were passers-by, and objects
# that were less sure were patches of sky or water.
SMALLEST = 0.06
SUREST = 0.5
HEADROOM = 0.1


type Kind = Literal["person", "object"]
KINDS: tuple[Kind, ...] = ("person", "object")


class Subject(State):
    kind: Kind
    box: Box


class TrackPoint(State):
    at: Seconds
    box: Box


class Crop(State):
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    zoom: float = Field(default=1, ge=1, le=10)


def find_subjects(picture: NDArray[np.uint8]) -> list[Subject]:
    if sys.platform != "darwin":
        return []
    # Imported here because they take long to load.
    import objc
    import Quartz
    import Vision

    height, width, _ = picture.shape
    with objc.autorelease_pool():
        data = Quartz.CGDataProviderCreateWithCFData(picture.tobytes())
        colours = Quartz.CGColorSpaceCreateDeviceRGB()
        layout = (width, height, 8, 24, width * 3, colours, 0, data, None, False, 0)
        image = Quartz.CGImageCreate(*layout)
        faces = Vision.VNDetectFaceRectanglesRequest.alloc().init()
        bodies = Vision.VNDetectHumanRectanglesRequest.alloc().init()
        bodies.setUpperBodyOnly_(False)
        salient = Vision.VNGenerateObjectnessBasedSaliencyImageRequest.alloc().init()
        handler = Vision.VNImageRequestHandler.alloc()
        handler = handler.initWithCGImage_options_(image, None)
        done, error = handler.performRequests_error_([faces, bodies, salient], None)
        if not done:
            raise RuntimeError(f"Apple Vision failed: {error}")
        people = map(_box, [*faces.results(), *bodies.results()])
        objects = [
            _box(each)
            for heat in salient.results()
            for each in heat.salientObjects() or []
            if each.confidence() >= SUREST
        ]
        return [
            *(Subject(kind="person", box=box) for box in people if box[3] >= SMALLEST),
            *(Subject(kind="object", box=box) for box in objects),
        ]


def _box(found: Any) -> Box:
    box = found.boundingBox()
    # Vision counts from the bottom, and a face can be partly outside the picture.
    edges = (
        *(box.origin.x, 1 - box.origin.y - box.size.height),
        *(box.origin.x + box.size.width, 1 - box.origin.y),
    )
    left, top, right, bottom = (min(max(0.0, edge), 1.0) for edge in edges)
    return round(left, 3), round(top, 3), round(right - left, 3), round(bottom - top, 3)


def _around(seconds: list[list[Subject]], kind: Kind) -> list[tuple[float, ...]]:
    found = [[s.box for s in second if s.kind == kind] for second in seconds]
    return [
        (
            min(left for left, _, _, _ in boxes),
            min(top for _, top, _, _ in boxes),
            max(left + width for left, _, width, _ in boxes),
            max(top + height for _, top, _, height in boxes),
        )
        for boxes in found
        if boxes
    ]


def _as_box(left: float, top: float, right: float, bottom: float) -> Box:
    return left, top, right - left, bottom - top


def subject_kind(seconds: list[list[Subject]]) -> Kind | None:
    for kind in KINDS:
        around = _around(seconds, kind)
        if around and len(around) * 2 >= len(seconds):
            return kind
    return None


def main_subject(seconds: list[list[Subject]]) -> Box | None:
    kind = subject_kind(seconds)
    if kind is None:
        return None
    left, top, right, bottom = map(median, zip(*_around(seconds, kind), strict=True))
    return _as_box(left, top, right, bottom)


def subject_track(
    seconds: list[list[Subject]], first: int, kind: Kind
) -> list[TrackPoint]:
    points = []
    for number, second in enumerate(seconds, first):
        if around := _around([second], kind):
            points.append(TrackPoint(at=number + 0.5, box=_as_box(*around[0])))
    return points


def view(
    video: Video, shape: float, subject: Box | None, crop: Crop | None, mode: Mode
) -> Box:
    if mode == "fit" and not crop:
        return 0, 0, 1, 1
    crop = crop or Crop()
    ratio = shape / (video.width / video.height)
    width, height = min(1.0, ratio) / crop.zoom, min(1.0, 1 / ratio) / crop.zoom
    left, top, across, down = subject or (0, 0, 1, 1)
    x = left + across / 2 if crop.x is None else crop.x
    y = top + down / 2 if crop.y is None else crop.y
    if crop.y is None and subject and down > height:
        y = top + height * (0.5 - HEADROOM)
    return (
        min(max(0, x - width / 2), 1 - width),
        min(max(0, y - height / 2), 1 - height),
        width,
        height,
    )


def _average(values: list[float], reach: int) -> list[float]:
    return [
        sum(values[max(0, n - reach) : n + reach + 1])
        / len(values[max(0, n - reach) : n + reach + 1])
        for n in range(len(values))
    ]


def _limited(values: list[float], times: list[Seconds], speed: float) -> list[float]:
    limited = values[:1]
    for before, now, value in zip(times, times[1:], values[1:], strict=False):
        reach = speed * (now - before)
        limited.append(min(max(value, limited[-1] - reach), limited[-1] + reach))
    return limited


def follow_path(
    video: Video,
    shape: float,
    track: list[TrackPoint],
    crop: Crop | None,
    mode: Mode,
    smoothing: Seconds,
    speed: float,
) -> list[tuple[Seconds, float, float]]:
    if len(track) < 2 or (mode == "fit" and not crop):
        return []
    boxes = [view(video, shape, point.box, crop, mode) for point in track]
    width, height = boxes[0][2:]
    times = [point.at for point in track]
    reach = round(smoothing)
    lefts = _limited(_average([box[0] for box in boxes], reach), times, speed)
    tops = _limited(_average([box[1] for box in boxes], reach), times, speed)
    return [
        (at, min(max(0, left), 1 - width), min(max(0, top), 1 - height))
        for at, left, top in zip(times, lefts, tops, strict=True)
    ]
