import re
import sys
from collections.abc import Iterable
from statistics import median
from typing import Annotated, Any, Literal, Self, get_args

import numpy as np
from numpy.typing import NDArray
from pydantic import (
    AfterValidator,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from pocketmagpie import subjects
from pocketmagpie.scan import Video
from pocketmagpie.state import HealthSettings, Seconds, State

type Box = tuple[float, float, float, float]
Mode = Literal["fill", "fit"]

MOST_ZOOM = 10


def _a_place_to_look(value: str) -> str:
    if not re.fullmatch("black|blur|#[0-9a-fA-F]{6}", value):
        raise ValueError(
            f"{value!r} is not what can show behind a clip. "
            "Fix: use black, blur or a colour such as #1a1a1a"
        )
    return value


Behind = Annotated[str, AfterValidator(_a_place_to_look)]

# On nine real clips, people who were smaller than this were passers-by, and objects
# that were less sure were patches of sky or water.
SMALLEST = 0.06
SUREST = 0.5
HEADROOM = 0.1


Kind = Literal["person", "object"]


class Subject(State):
    kind: Kind
    box: Box


class TrackPoint(State):
    at: Seconds
    box: Box


OPTIONAL_CHOICES = ("mode", "behind")


class Crop(State):
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    zoom: float = Field(default=1, ge=1, le=MOST_ZOOM)
    mode: Mode | None = Field(
        default=None,
        description="fit or fill for this clip in this format. Left out: the format's.",
    )
    behind: Behind | None = Field(
        default=None,
        description=(
            "What shows around a fitted clip: black, blur (a blurred, filled copy of "
            "the clip) or a colour such as #1a1a1a. Left out: the project's "
            "framing.behind."
        ),
    )

    @property
    def is_placed(self) -> bool:
        return self.x is not None or self.y is not None or self.zoom != 1

    @model_validator(mode="after")
    def _fitted_clips_are_not_placed(self) -> Self:
        if self.mode == "fit" and self.is_placed:
            raise ValueError(
                "a fitted clip shows the whole picture. Fix: leave out x, y and zoom, "
                "or use mode fill"
            )
        return self

    @model_serializer(mode="wrap")
    def _leave_out_what_is_not_chosen(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        shown: dict[str, Any] = handler(self)
        return {
            name: value
            for name, value in shown.items()
            if name not in OPTIONAL_CHOICES or value is not None
        }


def fits_whole(crop: Crop | None, mode: Mode) -> bool:
    if crop is None:
        return mode == "fit"
    if crop.mode:
        return crop.mode == "fit"
    return mode == "fit" and crop.behind is not None and not crop.is_placed


def can_find_subjects() -> bool:
    return sys.platform == "darwin" or subjects.installed()


def find_subjects_in(
    pictures: Iterable[NDArray[np.uint8]], limits: HealthSettings
) -> list[list[Subject]]:
    if sys.platform == "darwin" or not subjects.installed():
        return [find_subjects(picture) for picture in pictures]
    taken = list(pictures)
    return [
        _as_subjects(found, picture.shape[1], picture.shape[0])
        for found, picture in zip(subjects.find_in(taken, limits), taken, strict=True)
    ]


def _as_subjects(found: list[subjects.Found], width: int, height: int) -> list[Subject]:
    made = []
    for each in found:
        left, top, right, bottom = each.corners
        box = (
            round(left / width, 3),
            round(top / height, 3),
            round((right - left) / width, 3),
            round((bottom - top) / height, 3),
        )
        if not each.person:
            made.append(Subject(kind="object", box=box))
        elif box[3] >= SMALLEST:
            made.append(Subject(kind="person", box=box))
    return made


def find_subjects(picture: NDArray[np.uint8]) -> list[Subject]:
    if sys.platform != "darwin":
        return []
    # Imported here because they take long to load.
    import objc
    import Vision

    with objc.autorelease_pool():
        image = cg_image(picture)
        faces = Vision.VNDetectFaceRectanglesRequest.alloc().init()
        bodies = Vision.VNDetectHumanRectanglesRequest.alloc().init()
        bodies.setUpperBodyOnly_(False)
        salient = Vision.VNGenerateObjectnessBasedSaliencyImageRequest.alloc().init()
        handler = Vision.VNImageRequestHandler.alloc()
        handler = handler.initWithCGImage_options_(image, None)
        done, error = handler.performRequests_error_([faces, bodies, salient], None)
        if not done:
            raise RuntimeError(f"Apple Vision failed: {error}")
        people = map(vision_box, [*faces.results(), *bodies.results()])
        objects = [
            vision_box(each)
            for heat in salient.results()
            for each in heat.salientObjects() or []
            if each.confidence() >= SUREST
        ]
        return [
            *(Subject(kind="person", box=box) for box in people if box[3] >= SMALLEST),
            *(Subject(kind="object", box=box) for box in objects),
        ]


def cg_image(picture: NDArray[np.uint8]) -> Any:
    import Quartz

    height, width, _ = picture.shape
    data = Quartz.CGDataProviderCreateWithCFData(picture.tobytes())
    colours = Quartz.CGColorSpaceCreateDeviceRGB()
    layout = (width, height, 8, 24, width * 3, colours, 0, data, None, False, 0)
    return Quartz.CGImageCreate(*layout)


def vision_box(found: Any) -> Box:
    box = found.boundingBox()
    # Vision counts from the bottom, and a face can be partly outside the picture.
    edges = (
        *(box.origin.x, 1 - box.origin.y - box.size.height),
        *(box.origin.x + box.size.width, 1 - box.origin.y),
    )
    left, top, right, bottom = (min(max(0.0, edge), 1.0) for edge in edges)
    return round(left, 3), round(top, 3), round(right - left, 3), round(bottom - top, 3)


def _union(boxes: list[Box]) -> Box:
    left = min(left for left, _, _, _ in boxes)
    top = min(top for _, top, _, _ in boxes)
    right = max(left + width for left, _, width, _ in boxes)
    bottom = max(top + height for _, top, _, height in boxes)
    return left, top, right - left, bottom - top


def _around(seconds: list[list[Subject]], kind: Kind) -> list[Box | None]:
    found = [[s.box for s in second if s.kind == kind] for second in seconds]
    return [_union(boxes) if boxes else None for boxes in found]


def subject_kind(seconds: list[list[Subject]]) -> Kind | None:
    kinds: tuple[Kind, ...] = get_args(Kind)
    for kind in kinds:
        seen = sum(box is not None for box in _around(seconds, kind))
        if seen and seen * 2 >= len(seconds):
            return kind
    return None


def main_subject(seconds: list[list[Subject]]) -> Box | None:
    kind = subject_kind(seconds)
    if kind is None:
        return None
    edges = [
        (left, top, left + width, top + height)
        for left, top, width, height in filter(None, _around(seconds, kind))
    ]
    left, top, right, bottom = map(median, zip(*edges, strict=True))
    return left, top, right - left, bottom - top


def subject_track(
    seconds: list[list[Subject]], first: int, kind: Kind
) -> list[TrackPoint]:
    return [
        TrackPoint(at=number + 0.5, box=box)
        for number, box in enumerate(_around(seconds, kind), first)
        if box
    ]


def view(
    video: Video, shape: float, subject: Box | None, crop: Crop | None, mode: Mode
) -> Box:
    if fits_whole(crop, mode):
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
