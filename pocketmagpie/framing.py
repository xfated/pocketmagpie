"""Finding who or what a clip shows, and the part of the picture that shows it."""

import sys
from statistics import median
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.scan import Video
from pocketmagpie.state import State

# Left, top, width and height, as parts of the picture.
type Box = tuple[float, float, float, float]

# On nine real clips, people who were smaller than this were passers-by, and objects
# that were less sure were patches of sky or water.
SMALLEST = 0.06
SUREST = 0.5
HEADROOM = 0.1  # Of the height of the crop.


class Subject(State):
    kind: Literal["person", "object"]
    box: Box


class Crop(State):
    """Your choice for a clip in one format. What you leave out is automatic."""

    x: float | None = Field(default=None, ge=0, le=1)  # The middle of the crop.
    y: float | None = Field(default=None, ge=0, le=1)
    zoom: float = Field(default=1, ge=1, le=10)


def find_subjects(picture: NDArray[np.uint8]) -> list[Subject]:
    """The people and the objects that stand out in an RGB picture.

    Apple Vision finds them. On other systems there are none.
    """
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


def main_subject(seconds: list[list[Subject]]) -> Box | None:
    """Where the people are, or else the objects, if they are there at least half of the
    time. The middle value of each edge, because single boxes jump."""
    for kind in ("person", "object"):
        found = [[s.box for s in second if s.kind == kind] for second in seconds]
        around = [
            (
                min(left for left, _, _, _ in boxes),
                min(top for _, top, _, _ in boxes),
                max(left + width for left, _, width, _ in boxes),
                max(top + height for _, top, _, height in boxes),
            )
            for boxes in found
            if boxes
        ]
        if around and len(around) * 2 >= len(seconds):
            left, top, right, bottom = map(median, zip(*around, strict=True))
            return left, top, right - left, bottom - top
    return None


def view(
    video: Video, shape: float, subject: Box | None, crop: Crop | None, mode: str
) -> Box:
    """The part of the picture that a format of this shape (width ÷ height) shows."""
    if mode == "fit" and not crop:
        return 0, 0, 1, 1
    crop = crop or Crop()
    ratio = shape / (video.width / video.height)
    width, height = min(1.0, ratio) / crop.zoom, min(1.0, 1 / ratio) / crop.zoom
    left, top, across, down = subject or (0, 0, 1, 1)
    x = left + across / 2 if crop.x is None else crop.x
    y = top + down / 2 if crop.y is None else crop.y
    if crop.y is None and subject and down > height:
        # People who are too tall: their heads, with some room above.
        y = top + height * (0.5 - HEADROOM)
    return (
        min(max(0, x - width / 2), 1 - width),
        min(max(0, y - height / 2), 1 - height),
        width,
        height,
    )
