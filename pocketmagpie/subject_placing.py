import json
import math
from typing import Any, NamedTuple

from pydantic import Field, ValidationError

from pocketmagpie.cutouts import (
    Point,
    exact_box,
    frame_at_or_before,
    last_picture,
    load_saved,
    proxy_rate,
    saved_cutouts,
    span_of_picture,
)
from pocketmagpie.edit import wrong_fields
from pocketmagpie.framing import MOST_ZOOM, Box, Crop, view
from pocketmagpie.insets import LONGEST_EDGE, POSITION
from pocketmagpie.moves.frame import ZOOM as MOVE_ZOOM
from pocketmagpie.pointed import PointedObject
from pocketmagpie.presets import check_formats, presets
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import clips
from pocketmagpie.scan import File, Video
from pocketmagpie.state import (
    Folder,
    Fraction,
    Seconds,
    State,
    UserError,
    clip_fix,
)

DIGITS = 4
OFF_WORTH_SAYING = 0.005
AT_THE_EDGE = 0.002
OUTSIDE_FROM_ROUNDING = 1e-4
NO_TURN_DEGREES = 0.05
UPRIGHT_DEGREES = 10
SIDES = ("left", "top", "right", "bottom")

Line = tuple[tuple[Fraction, Fraction], tuple[Fraction, Fraction]]


class Entry(State):
    clip: str
    box: Box | None = None
    cut_out: PointedObject | None = Field(default=None, alias="object")
    time: Seconds | None = Field(default=None, ge=0)
    line: Line | None = None
    height: float | None = Field(default=None, gt=0)
    x: float | None = Field(default=None, ge=0, le=1)
    y: float = Field(default=0.5, ge=0, le=1)
    level: float | None = None
    across: Fraction | None = None
    inset: bool = False


class InsetPlace(State):
    x: float
    y: float
    width: float
    height: float


class Shown(State):
    x: float | None = Field(default=None, exclude_if=lambda value: value is None)
    y: float
    height: float | None = Field(default=None, exclude_if=lambda value: value is None)
    level: float | None = Field(default=None, exclude_if=lambda value: value is None)


class Placed(State):
    crops: Crop | None = Field(default=None, exclude_if=lambda value: value is None)
    opening: dict[str, Any] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    box: InsetPlace | None = Field(default=None, exclude_if=lambda value: value is None)
    shown: Shown
    pixels: tuple[int, int]
    warnings: list[str]


class PlacedShot(State):
    clip: str
    formats: dict[str, Placed]


class Placing(State):
    shots: list[PlacedShot]


class Frame(NamedTuple):
    video: Video
    shape: float

    @property
    def unzoomed_size(self) -> Point:
        _, _, width, height = view(self.video, self.shape, None, None, "fill")
        return width, height


def place_shots(folder: Folder, text: str) -> Placing:
    files = {str(file.clip): file for file in clips(folder)}
    problems: list[str] = []
    entries = _parsed(text, files, problems)
    _refuse(problems)
    styles = presets(folder)
    names = project_settings(folder).formats or styles.defaults.formats
    check_formats(styles, names)
    shapes = {}
    for name in names:
        across, down = styles.formats[name].shape()
        shapes[name] = across / down
    shots = []
    for number, entry in enumerate(entries, 1):
        file = files[entry.clip]
        assert file.video
        subject = entry.box
        if entry.cut_out:
            try:
                subject = _box_of_cut_out(folder, file, entry)
            except UserError as error:
                problems.append(f"entry {number} ({entry.clip}): {error}")
                continue
            if subject is None:
                problems.append(
                    f"entry {number} ({entry.clip}): the cut-out is empty at "
                    f"{entry.time:g} s. Fix: give a time at which the object is seen"
                )
                continue
        formats = {}
        for name, shape in shapes.items():
            try:
                formats[name] = placed(Frame(file.video, shape), entry, subject)
            except UserError as error:
                problems.append(f"entry {number} ({entry.clip}), {name}: {error}")
        shots.append(PlacedShot(clip=entry.clip, formats=formats))
    _refuse(problems)
    return Placing(shots=shots)


def _refuse(problems: list[str]) -> None:
    if problems:
        said = "\n".join(problems)
        raise UserError(
            f"{said}\nNothing was placed. Fix: correct these and give all again, "
            "see pmag place --help"
        )


def _parsed(text: str, files: dict[str, File], problems: list[str]) -> list[Entry]:
    example = 'Fix: give [{"clip": "c001", "box": [...], "height": 0.3}], see --help'
    try:
        given = json.loads(text)
    except json.JSONDecodeError as error:
        raise UserError(f"That isn't JSON: {error}. {example}") from None
    if not isinstance(given, list) or not given:
        raise UserError(f"That isn't a list of entries. {example}")
    found = []
    for number, value in enumerate(given, 1):
        try:
            entry = Entry.model_validate(value)
        except ValidationError as error:
            problems += [
                f"{each}. {example}"
                for each in wrong_fields(error, [f"entry {number}"])
            ]
            continue
        problems += [
            f"entry {number} ({entry.clip}): {each}" for each in _wrong_in(entry, files)
        ]
        found.append(entry)
    return found


def _wrong_in(entry: Entry, files: dict[str, File]) -> list[str]:
    found = []
    file = files.get(entry.clip)
    if file is None:
        found.append(f"isn't a clip. Fix: {clip_fix(files)}")
    subjects = [entry.box, entry.cut_out, entry.line]
    if sum(each is not None for each in subjects) != 1:
        found.append("Fix: give exactly one of box, object and line")
    if entry.box and not _inside_the_picture(entry.box):
        found.append(
            "the box is empty or reaches outside the picture. Fix: give left, top, "
            "width and height as parts from 0 to 1"
        )
    if (entry.box or entry.cut_out) and entry.height is None:
        found.append("height is missing. Fix: give the subject's height in the frame")
    if entry.cut_out and entry.time is None:
        found.append("time is missing. Fix: give the second of the clip for object")
    if entry.time is not None and not entry.cut_out:
        found.append("time is only for object. Fix: leave it out")
    if file and file.video and entry.cut_out:
        if file.kind == "photo":
            found.append("object needs a video, and this is a photo. Fix: give box")
        elif entry.time is not None and entry.time > file.video.duration:
            found.append(
                f"time {entry.time:g} is past the clip's end at "
                f"{file.video.duration:.2f} s. Fix: give an earlier time"
            )
    if entry.line:
        found += _wrong_with_line(entry, entry.line)
    elif entry.level is not None or entry.across is not None:
        found.append("level and across are only for line. Fix: leave them out")
    return found


def _wrong_with_line(entry: Entry, line: Line) -> list[str]:
    found = []
    if line[0][0] == line[1][0]:
        found.append("the line stands upright or is one point. Fix: give a level line")
    if entry.height is not None or entry.x is not None:
        found.append("height and x are not for a line. Fix: leave them out")
    if entry.inset:
        found.append("inset is not for a line. Fix: leave inset out")
    if abs(_within_a_quarter_turn(entry.level or 0)) > 90 - UPRIGHT_DEGREES:
        found.append(
            "a line that ends up nearly upright has no clear place where it crosses "
            f"the middle. Fix: give a level {UPRIGHT_DEGREES} or more away from 90"
        )
    return found


def _inside_the_picture(box: Box) -> bool:
    left, top, width, height = box
    return (
        min(left, top) >= 0
        and min(width, height) > 0
        and max(left + width, top + height) <= 1 + 1e-9
    )


def _box_of_cut_out(folder: Folder, file: File, entry: Entry) -> Box | None:
    assert entry.cut_out and entry.time is not None and file.video
    rate = proxy_rate(folder, entry.clip)
    first = min(frame_at_or_before(entry.time, rate), last_picture(file.video, rate))
    saved = load_saved(
        saved_cutouts(
            folder,
            entry.clip,
            *span_of_picture(first, rate),
            entry.cut_out.target,
            afterwards="run this again",
        )
    )
    matte = saved.matte_at(first)
    return exact_box(matte > 0) if matte.any() else None


def placed(frame: Frame, entry: Entry, subject: Box | None) -> Placed:
    if entry.line:
        return _placed_line(frame, entry.line, entry)
    assert subject and entry.height
    wanted = _or_middle(entry.x), entry.y
    if entry.inset:
        return _placed_inset(frame, subject, entry.height, wanted)
    return _placed_box(frame, subject, entry.height, wanted)


def _or_middle(part: float | None) -> float:
    return 0.5 if part is None else part


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _middle(box: Box) -> Point:
    left, top, width, height = box
    return left + width / 2, top + height / 2


def _gaps(box: Box) -> tuple[float, float, float, float]:
    left, top, width, height = box
    return left, top, 1 - left - width, 1 - top - height


def _round(value: float) -> float:
    return round(value, DIGITS)


def _crop_view(frame: Frame, crop: Crop) -> Box:
    return view(frame.video, frame.shape, None, crop, "fill")


def _opening(
    frame: Frame,
    centre: Point,
    zoom: float,
    half: Point,
    rotation: float,
) -> dict[str, Any]:
    window_zoom = _round(max(1.0, zoom / MOVE_ZOOM.high))
    move_zoom = _round(min(zoom, MOVE_ZOOM.high))
    wide, high = (side / window_zoom for side in frame.unzoomed_size)
    crop = Crop(
        x=_round(_clamp(centre[0], wide / 2, 1 - wide / 2)),
        y=_round(_clamp(centre[1], high / 2, 1 - high / 2)),
        zoom=window_zoom,
    )
    left, top, wide, high = _crop_view(frame, crop)
    x, y = (
        _round(_clamp((at - start) / side, reach / side, 1 - reach / side))
        for at, start, side, reach in zip(
            centre, (left, top), (wide, high), half, strict=True
        )
    )
    settings = {"zoom": move_zoom, "x": x, "y": y, "rotation": rotation}
    return {
        "crop": crop.model_dump(),
        "move": {"move": "frame", "settings": settings},
    }


def _pixels(video: Video, width: float, height: float) -> tuple[int, int]:
    return round(width * video.width), round(height * video.height)


def _cut_off(subject: Box, shown: Box) -> list[str]:
    left, top, width, height = subject
    start_x, start_y, wide, high = shown
    shares = (
        (start_x - left) / width,
        (start_y - top) / height,
        (left + width - start_x - wide) / width,
        (top + height - start_y - high) / height,
    )
    return [
        f"{share:.0%} of the subject's {length} is past the frame's {side} edge."
        for side, length, share in zip(
            SIDES, ("width", "height") * 2, shares, strict=True
        )
        if share >= OFF_WORTH_SAYING
    ]


def _touches(subject: Box) -> list[str]:
    return [
        f"The subject touches the clip's {side} edge, so a part may not have been "
        "filmed."
        for side, gap in zip(SIDES, _gaps(subject), strict=True)
        if gap <= AT_THE_EDGE
    ]


def _placed_box(frame: Frame, subject: Box, height: float, wanted: Point) -> Placed:
    tall = subject[3]
    centre = _middle(subject)
    base_w, base_h = frame.unzoomed_size
    exact = height * base_h / tall
    zoom = _round(_clamp(exact, 1, MOST_ZOOM))
    warnings = []
    if exact < 1 - 1e-6:
        warnings.append(
            f"The clip is too narrow: the subject can't be smaller than "
            f"{tall / base_h:.3f} of the frame's height (asked {height:g}). Use an "
            "inset or a smaller subject."
        )
    if exact > MOST_ZOOM:
        warnings.append(
            f"Zoom stops at {MOST_ZOOM}: the subject can't be larger than "
            f"{tall * MOST_ZOOM / base_h:.3f} of the frame's height (asked "
            f"{height:g})."
        )
    sides = base_w / zoom, base_h / zoom
    x, y = (
        _round(_clamp(at - want * side, 0, 1 - side) + side / 2)
        for at, want, side in zip(centre, wanted, sides, strict=True)
    )
    crop = Crop(x=x, y=y, zoom=zoom)
    seen = _crop_view(frame, crop)
    start_x, start_y, wide, high = seen
    landed = _round((centre[0] - start_x) / wide), _round((centre[1] - start_y) / high)
    warnings += _off_target_warnings(frame, centre, tall, wanted, landed)
    return Placed(
        crops=crop,
        opening=_opening(
            frame,
            _middle(seen),
            zoom,
            (wide / 2, high / 2),
            0,
        ),
        shown=Shown(x=landed[0], y=landed[1], height=_round(tall / high)),
        pixels=_pixels(frame.video, wide, high),
        warnings=warnings + _cut_off(subject, seen) + _touches(subject),
    )


def _off_target_warnings(
    frame: Frame, centre: Point, tall: float, wanted: Point, shown: Point
) -> list[str]:
    off = [
        f"{abs(got - want):.3f} of the frame {after if got > want else before}"
        for got, want, before, after in zip(
            shown,
            wanted,
            ("further left", "higher"),
            ("further right", "lower"),
            strict=True,
        )
        if abs(got - want) > OFF_WORTH_SAYING
    ]
    if not off:
        return []
    least_zoom = 1.0
    for at, want, side in zip(centre, wanted, frame.unzoomed_size, strict=True):
        rooms = [
            room / share
            for room, share in ((at, want), (1 - at, 1 - want))
            if share > 0
        ]
        room = min(rooms)
        least_zoom = max(least_zoom, side / room if room > 0 else math.inf)
    least_height = least_zoom * tall / frame.unzoomed_size[1]
    least = (
        f"It fits from height {math.ceil(least_height * 1000) / 1000}."
        if least_zoom <= MOST_ZOOM
        else "No height lets it sit there."
    )
    return [
        f"The picture ends: the subject sits {' and '.join(off)} than asked. {least}"
    ]


def _placed_inset(frame: Frame, subject: Box, height: float, wanted: Point) -> Placed:
    left, top, width, tall = subject
    high = height / tall
    wide = high * frame.video.width / frame.video.height / frame.shape
    x, y = (
        want - (at - 0.5) * side
        for want, at, side in zip(wanted, _middle(subject), (wide, high), strict=True)
    )
    box = InsetPlace(x=_round(x), y=_round(y), width=_round(wide), height=_round(high))
    _refuse_over_the_limits(box)
    edge_left, edge_top = box.x - box.width / 2, box.y - box.height / 2
    in_frame = (
        edge_left + left * box.width,
        edge_top + top * box.height,
        width * box.width,
        tall * box.height,
    )
    gaps = _gaps((edge_left, edge_top, box.width, box.height))
    empty = [
        f"The inset leaves {gap:.3f} of the frame empty on the {side}."
        for side, gap in zip(SIDES, gaps, strict=True)
        if gap >= OFF_WORTH_SAYING
    ]
    shown_x, shown_y = _middle(in_frame)
    seen_w = (min(1, edge_left + box.width) - max(0, edge_left)) / box.width
    seen_h = (min(1, edge_top + box.height) - max(0, edge_top)) / box.height
    return Placed(
        box=box,
        shown=Shown(x=_round(shown_x), y=_round(shown_y), height=_round(in_frame[3])),
        pixels=_pixels(frame.video, max(0, seen_w), max(0, seen_h)),
        warnings=_cut_off(in_frame, (0, 0, 1, 1)) + _touches(subject) + empty,
    )


def _refuse_over_the_limits(box: InsetPlace) -> None:
    too_large = not all(0 < side <= LONGEST_EDGE for side in (box.width, box.height))
    too_far = not all(POSITION.low <= at <= POSITION.high for at in (box.x, box.y))
    if too_large or too_far:
        raise UserError(
            f"the inset would be {box.width:g} by {box.height:g} of the frame at "
            f"{box.x:g}, {box.y:g}, over the limits of an inset (sides above 0 and at "
            f"most {LONGEST_EDGE}, centre {POSITION.low:g} to {POSITION.high:g}). "
            "Fix: ask another height, or use a shot instead of an inset"
        )


def _within_a_quarter_turn(degrees: float) -> float:
    return (degrees + 90) % 180 - 90


class TurnedLine(NamedTuple):
    crosses: Point
    slope: float
    rotation: float
    y: float

    @property
    def _turn(self) -> Point:
        turn = math.radians(self.rotation)
        return math.sin(turn), math.cos(turn)

    def extents(self, seen_size: Point) -> Point:
        sin, cos = map(abs, self._turn)
        wide, high = seen_size
        return cos * wide + sin * high, sin * wide + cos * high

    def centre(self, seen_size: Point) -> Point:
        sin, cos = self._turn
        drop = (self.y - 0.5) * seen_size[1]
        across, down = self.crosses
        return across, down + drop * (sin * self.slope - cos)

    def largest_share(self, clip: Point, base: Point) -> float:
        across, down = self.crosses
        wide, high = self.extents(base)
        shift = self.centre(base)[1] - down
        limits = [
            (base[0], wide),
            (base[1], high),
            (across, wide / 2),
            (clip[0] - across, wide / 2),
            (down, high / 2 - shift),
            (clip[1] - down, high / 2 + shift),
        ]
        return min(1.0, *(room / needed for room, needed in limits if needed > 0))


def _placed_line(frame: Frame, line: Line, entry: Entry) -> Placed:
    level, y = entry.level or 0, entry.y
    clip_size = float(frame.video.width), float(frame.video.height)
    (x, down), (end_x, end_down) = (
        (at * clip_size[0], to * clip_size[1]) for at, to in line
    )
    slope = (end_down - down) / (end_x - x)
    tilt = math.degrees(math.atan(slope))
    rotation = _round(_within_a_quarter_turn(level - tilt))
    if abs(rotation) < NO_TURN_DEGREES:
        rotation = 0.0
    across = _or_middle(entry.across) * clip_size[0]
    turned = TurnedLine((across, down + (across - x) * slope), slope, rotation, y)
    base = frame.unzoomed_size[0] * clip_size[0], frame.unzoomed_size[1] * clip_size[1]
    share = turned.largest_share(clip_size, base)
    if share < 1 / MOVE_ZOOM.high:
        raise _no_place_for_the_line(y)
    zoom = min(MOVE_ZOOM.high, math.ceil(10**DIGITS / share) / 10**DIGITS)
    seen_size = base[0] / zoom, base[1] / zoom
    centre = turned.centre(seen_size)
    at_x, at_y = centre[0] / clip_size[0], centre[1] / clip_size[1]
    wide, high = turned.extents(seen_size)
    half = wide / 2 / clip_size[0], high / 2 / clip_size[1]
    if not all(
        reach - OUTSIDE_FROM_ROUNDING <= at <= 1 - reach + OUTSIDE_FROM_ROUNDING
        for at, reach in zip((at_x, at_y), half, strict=True)
    ):
        raise _no_place_for_the_line(y)
    crops = None
    if not rotation:
        crops = Crop(x=_round(at_x), y=_round(at_y), zoom=zoom)
    return Placed(
        crops=crops,
        opening=_opening(frame, (at_x, at_y), zoom, half, rotation),
        shown=Shown(y=y, level=_round(_within_a_quarter_turn(tilt + rotation)) + 0.0),
        pixels=(round(seen_size[0]), round(seen_size[1])),
        warnings=[],
    )


def _no_place_for_the_line(y: float) -> UserError:
    return UserError(
        f"the line can't cross the frame at {y:g} without showing past the "
        f"picture's edge, or only over {MOVE_ZOOM.high:g} times as large. Fix: give "
        "another y or across"
    )
