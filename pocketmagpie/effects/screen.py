import math
import random
import re
import unicodedata
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple, Self

from pydantic import AfterValidator, Field, ValidationInfo, model_validator

from pocketmagpie import fonts
from pocketmagpie.effects.base import (
    LINE,
    POSITION,
    SIZE,
    Canvas,
    Colour,
    Fraction,
    KeyedFraction,
    Moving,
    blue_green_red,
    covered_frames,
    effect,
    just_before_each_frame,
    layer_over_shot,
    layer_source,
    overlaid,
    shown_frames,
)
from pocketmagpie.keys import FLOAT_NOISE, UNIT, Key, Keyed, on_frames
from pocketmagpie.layers import screen as drawing
from pocketmagpie.layers.shape import Anchor, Form, Pose
from pocketmagpie.state import Seconds, State, frame_at

MOST_PARTS = 40
MOST_WORDS = 80
MOST_TICKS = 101
MOST_CELLS = 100
MOST_COPIES = 64
LARGEST_NUMBER = 1e12
NUMBER = Keyed(-LARGEST_NUMBER, LARGEST_NUMBER)
MARK = re.compile(r"\{([^{}]*)\}")
CLOCK_PATTERN = re.compile(
    r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:?\d\d)?"
)
CLOCK_CODE = re.compile(r"%(-?[dmHIMSyj]|[aAbBpY%])")
MARKS_LISTED = "{timer}, {frames}, {clock:FORMAT} and {number}"
BATTERY_WIDTH_OF_HEIGHT = 2.1
BATTERY_LINE_OF_HEIGHT = 0.09
BATTERY_GAP_OF_HEIGHT = 0.2
SHORT_TICK = 0.55
TICK_LINE = 0.1
LABEL_SIZE = 1.1
HISTOGRAM_LEVELS = 256
HISTOGRAM_PIXELS = 200
HISTOGRAM_SHRINK = 4

KeyedPlace = Annotated[Moving, POSITION]
KeyedSize = Annotated[Moving, SIZE]
KeyedLine = Annotated[Moving, LINE]
Size = Annotated[float, Field(gt=0, le=1)]


def _one_line(words: str) -> str:
    if any(unicodedata.category(each) == "Cc" for each in words):
        raise ValueError(
            "words are one line with no control characters. Fix: one text part a line"
        )
    return words


def _in_the_set(name: str) -> str:
    found = fonts.name_in_set(name)
    if found is None:
        raise ValueError(f"{name!r} is not in the font set. Fix: pmag fonts")
    return found


Words = Annotated[
    str, Field(min_length=1, max_length=MOST_WORDS), AfterValidator(_one_line)
]
Font = Annotated[str, AfterValidator(_in_the_set)]


class Part(State):
    opacity: KeyedFraction = 1
    from_: Seconds = Field(default=0, alias="from", ge=0)
    to: Seconds | None = Field(default=None, ge=0)
    blink: float = Field(default=0, ge=0, le=60)

    @model_validator(mode="after")
    def _ends_after_it_starts(self) -> Self:
        if self.to is not None and self.to <= self.from_:
            raise ValueError("to must be after from. Fix: a later to, or leave it out")
        return self


class Placed(Part):
    x: KeyedPlace = 0.5
    y: KeyedPlace = 0.5


class TextPart(Placed):
    part: Literal["text"]
    words: Words
    anchor: Anchor = "middle"
    size: Size = 0.022
    font: Font = "Inter SemiBold"
    colour: Colour = "white"
    shadow: bool = True
    capitals: bool = False
    timer_from: float = Field(default=0, ge=0, le=LARGEST_NUMBER)
    number: Annotated[float | list[Key] | None, NUMBER] = None
    decimals: int = Field(default=0, ge=0, le=6)

    @model_validator(mode="after")
    def _marks_can_be_filled(self) -> Self:
        for found in MARK.findall(self.words):
            name, colon, form = found.partition(":")
            if found in ("timer", "frames"):
                continue
            if found == "number":
                if self.number is None:
                    raise ValueError(
                        "{number} has no number. Fix: give number on this part"
                    )
                continue
            if name != "clock":
                raise ValueError(
                    f"{{{found}}} is no mark. Fix: use {MARKS_LISTED}, or no braces"
                )
            if not colon or not form:
                raise ValueError("{clock} needs a format. Fix: {clock:FORMAT}")
            left = CLOCK_CODE.sub("", form)
            if "%" in left:
                code = left[left.index("%") :][:2]
                raise ValueError(
                    f"{code} is not a code of a clock format. Fix: %Y %y %m %d %b %B "
                    "%a %A %H %I %M %S %p %j, with - for no leading zero"
                )
        return self


class CornersPart(Placed):
    part: Literal["corners"]
    width: KeyedSize = 0.5
    height: KeyedSize = 0.5
    arm: float = Field(default=0.035, gt=0, le=0.5)
    line: float = Field(default=0.003, gt=0, le=0.1)
    colour: Colour = "white"
    round: float = Field(default=0, ge=0, le=1, exclude_if=lambda round_: round_ == 0)


class BoxPart(Placed):
    part: Literal["box"]
    width: KeyedSize = 0.1
    height: KeyedSize = 0.1
    corner: float = Field(default=0, ge=0, le=1)
    line: KeyedLine = 0
    colour: Colour = "white"
    copies: int = Field(
        default=1, ge=1, le=MOST_COPIES, exclude_if=lambda copies: copies == 1
    )
    step_x: float = Field(default=0, ge=-1, le=1, exclude_if=lambda step: step == 0)
    step_y: float = Field(default=0, ge=-1, le=1, exclude_if=lambda step: step == 0)

    @model_validator(mode="after")
    def _copies_and_steps_go_together(self) -> Self:
        stepped = bool(self.step_x or self.step_y)
        if self.copies > 1 and not stepped:
            raise ValueError(
                f"{self.copies} copies are all in one place. Fix: give step_x or step_y"
            )
        if self.copies == 1 and stepped:
            raise ValueError(
                "a step does nothing to one copy. Fix: give copies, or leave it out"
            )
        return self


class LinePart(Placed):
    part: Literal["line"]
    to_x: KeyedPlace = 0.5
    to_y: KeyedPlace = 0.5
    line: float = Field(default=0.002, gt=0, le=0.1)
    colour: Colour = "white"


class BatteryPart(Placed):
    part: Literal["battery"]
    size: Size = 0.018
    level: KeyedFraction = 1
    colour: Colour = "white"


class ScalePart(Placed):
    part: Literal["scale"]
    length: float = Field(default=0.3, gt=0, le=2)
    way: Literal["across", "down"] = "across"
    ticks: int = Field(default=13, ge=2, le=MOST_TICKS)
    major: int = Field(default=3, ge=1, le=MOST_TICKS)
    size: Size = 0.018
    labels: list[Words] = Field(default_factory=list, max_length=MOST_TICKS)
    font: Font = "Inter SemiBold"
    value: Annotated[float | list[Key] | None, UNIT] = None
    colour: Colour = "white"
    pointer: Colour = "#ffd60a"

    @model_validator(mode="after")
    def _one_label_a_long_tick(self) -> Self:
        long = len(range(0, self.ticks, self.major))
        if self.labels and len(self.labels) != long:
            raise ValueError(
                f"{self.ticks} ticks with major {self.major} take {long} labels, one "
                "for each long tick. Fix: give that many, or none"
            )
        return self


class MeterPart(Placed):
    part: Literal["meter"]
    width: float = Field(default=0.2, gt=0, le=2)
    height: float = Field(default=0.007, gt=0, le=0.5)
    cells: int = Field(default=24, ge=1, le=MOST_CELLS)
    level: Annotated[float | list[Key] | None, UNIT] = None
    seed: int = Field(default=0, ge=0, le=2**32 - 1)
    colour: Colour = "#5adc6e"
    high: Colour = "#fac83c"
    high_from: float = Field(default=0.7, ge=0, le=1)


class HistogramPart(Placed):
    part: Literal["histogram"]
    width: float = Field(default=0.13, gt=0, le=2)
    height: float = Field(default=0.056, gt=0, le=1)
    colour: Colour = "#e1e1e1"
    of_x: Fraction = Field(default=0.5, exclude_if=lambda centre: centre == 0.5)
    of_y: Fraction = Field(default=0.5, exclude_if=lambda centre: centre == 0.5)
    of_width: Size = Field(default=1, exclude_if=lambda share: share == 1)
    of_height: Size = Field(default=1, exclude_if=lambda share: share == 1)

    @model_validator(mode="after")
    def _stays_in_one_place(self) -> Self:
        if any(isinstance(place, list) for place in (self.x, self.y)):
            raise ValueError("a histogram stays in one place. Fix: one x and one y")
        return self

    @model_validator(mode="after")
    def _a_centre_has_a_size(self) -> Self:
        for centre, size, given, share in (
            ("of_x", "of_width", self.of_x, self.of_width),
            ("of_y", "of_height", self.of_y, self.of_height),
        ):
            if given != 0.5 and share == 1:
                raise ValueError(
                    f"{centre} does nothing without {size} under 1. "
                    f"Fix: give {size}, or leave {centre} out"
                )
        return self


type AnyPart = Annotated[
    TextPart
    | CornersPart
    | BoxPart
    | LinePart
    | BatteryPart
    | ScalePart
    | MeterPart
    | HistogramPart,
    Field(discriminator="part"),
]


def _checked_date_and_time(clock: str | None) -> str | None:
    if clock is None:
        return clock
    refused = "clock is a date and time such as 2026-03-14T14:20:00"
    if not CLOCK_PATTERN.fullmatch(clock):
        raise ValueError(refused)
    try:
        year = datetime.fromisoformat(clock).year
    except ValueError:
        raise ValueError(refused) from None
    if year >= datetime.max.year:
        raise ValueError("clock must be before 9999 to run. Fix: the clip's own taken")
    return clock


def _can_be_drawn_together(parts: list[AnyPart], info: ValidationInfo) -> list[AnyPart]:
    if sum(each.part == "histogram" for each in parts) > 1:
        raise ValueError("there can be one histogram. Fix: leave the others out")
    clocked = any(
        mark.startswith("clock:")
        for each in parts
        if isinstance(each, TextPart)
        for mark in MARK.findall(each.words)
    )
    if clocked and info.data.get("clock", "") is None:
        raise ValueError(
            "{clock:...} needs a time to run from. Fix: give the effect clock, "
            "such as 2026-03-14T14:20:00, the clip's own time"
        )
    return parts


PARTS_HELP = (
    "What the screen shows, drawn in order. Each part has part, x and y (keyed; the "
    "centre, part of the width and of the height; sizes are part of the height), and "
    "opacity (keyed), from and to (seconds after the effect starts), blink (seconds "
    "on, then as long off; 0 is steady). "
    "text: words, anchor (middle, left, right, top, bottom), size, font (of the font "
    "set, pmag fonts), colour, shadow, capitals. Marks in words: {timer} (h:mm:ss "
    "since the effect started, plus timer_from seconds), {frames} (the frame in the "
    "second, two digits), {clock:FORMAT} (strftime, running from clock), {number} "
    "(number, keyed, with decimals). Never write a place from GPS data. "
    "corners: width, height (keyed), arm, line, colour, round (0 to 1, the share of "
    "the arm that curves round the corner; 0 is square). "
    "box: width, height, line (keyed; line 0 is filled), corner, colour: equal sides "
    "and corner 1 make a dot; copies (1 to 64) draws a row of the same box, each "
    "step_x and step_y (parts of the width and of the height) on from the last, and "
    "keyed x and y move them together. "
    "line: to_x, to_y (keyed), line, colour: from x,y to to_x,to_y. "
    "battery: size (its height), level (keyed), colour. "
    "scale: length, way (across or down), ticks, major (every nth is long), size (of "
    "a long tick), labels (one a long tick, from the left or the top), font, value "
    "(keyed, 0 to 1 from the left or the top; left out: no pointer), colour, pointer. "
    "meter: width, height, cells, level (keyed; left out: it moves by itself from "
    "seed), colour, high, high_from. "
    "histogram (one at most): width, height, colour: the brightness of the shot under "
    "it, frame by frame, in one place: its x and y take no keys. of_x, of_y, "
    "of_width, of_height (the centre and size of a part of the frame, default all of "
    "it): measure only that part, such as a picture with black round it."
)


class _Seen:
    def __init__(self, on: Canvas, clock: str | None, parts: list[AnyPart]) -> None:
        self.on = on
        self.files = drawing.font_files(_fonts_of(parts))
        self.clock = (
            None
            if clock is None
            else datetime.fromisoformat(clock).replace(tzinfo=None, microsecond=0)
        )
        self.start = covered_frames(on).start
        self.across = on.width
        self.tall = on.height

    def at(self, value: Moving, bounds: Keyed) -> Callable[[int], float]:
        return on_frames(value, self.on.fps, bounds)

    def place(self, part: Placed) -> Callable[[int], tuple[float, float]]:
        x, y = self.at(part.x, POSITION), self.at(part.y, POSITION)
        return lambda frame: (x(frame) * self.across, y(frame) * self.tall)

    def shown(self, part: Part, frame: int) -> bool:
        first = self.start + frame_at(part.from_, self.on.fps)
        if frame < first:
            return False
        if part.to is not None and frame >= self.start + frame_at(part.to, self.on.fps):
            return False
        step = max(1, frame_at(part.blink, self.on.fps))
        return not part.blink or (frame - first) // step % 2 == 0

    def seconds(self, frame: int) -> Seconds:
        return (frame - self.start) / self.on.fps

    def written(self, part: TextPart, number: float, frame: int) -> str:
        seconds = self.seconds(frame)
        timed = part.timer_from + seconds + FLOAT_NOISE

        def filled(found: re.Match[str]) -> str:
            name, _, form = found[1].partition(":")
            if name == "timer":
                whole = int(timed)
                return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}"
            if name == "frames":
                return f"{int(timed % 1 * self.on.fps + 1e-6):02d}"
            if name == "number":
                return f"{number:z.{part.decimals}f}"
            assert self.clock
            return (self.clock + timedelta(seconds=seconds)).strftime(form)

        written = MARK.sub(filled, part.words)
        return written.upper() if part.capitals else written


Marks = Callable[[int], list[drawing.Mark]]


def _box(
    middle: tuple[float, float],
    width: float,
    height: float,
    colour: Colour,
    opacity: float,
    corner: float = 0,
    line: float = 0,
    degrees: float = 0,
) -> drawing.Solid:
    pose = Pose(*middle, width / 2, height / 2, degrees, line, 1, opacity)
    form = Form("box", "middle", corner, line == 0, 1, 0, True)
    return drawing.Solid(form, pose, blue_green_red(colour))


def _text(seen: _Seen, part: TextPart) -> Marks:
    place = seen.place(part)
    opacity = seen.at(part.opacity, UNIT)
    number = seen.at(0 if part.number is None else part.number, NUMBER)
    pixels = drawing.font_pixels(part.size, seen.tall)

    def marks(frame: int) -> list[drawing.Mark]:
        return [
            drawing.Words(
                seen.written(part, number(frame), frame),
                seen.files[part.font],
                pixels,
                part.anchor,
                *place(frame),
                blue_green_red(part.colour),
                part.shadow,
                opacity(frame),
            )
        ]

    return marks


def _quarter_ring(
    middle: tuple[float, float],
    radius: float,
    line: float,
    from_degrees: float,
    colour: Colour,
    opacity: float,
) -> drawing.Solid:
    pose = Pose(*middle, radius, radius, 0, line, 0.25, opacity)
    form = Form("box", "middle", radius, False, 1, from_degrees, True)
    return drawing.Solid(form, pose, blue_green_red(colour))


DEGREES_FROM_THE_TOP = {(-1, -1): 270, (1, -1): 0, (1, 1): 90, (-1, 1): 180}


def _corners(seen: _Seen, part: CornersPart) -> Marks:
    place = seen.place(part)
    opacity = seen.at(part.opacity, UNIT)
    width = seen.at(part.width, SIZE)
    height = seen.at(part.height, SIZE)
    arm, line = part.arm * seen.tall, max(1.0, part.line * seen.tall)
    bend = part.round * arm
    straight = arm - bend

    def marks(frame: int) -> list[drawing.Mark]:
        (x, y), shown = place(frame), opacity(frame)
        half_wide = width(frame) * seen.tall / 2
        half_tall = height(frame) * seen.tall / 2
        found: list[drawing.Mark] = []
        for side, end in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            corner_x, corner_y = x + side * half_wide, y + end * half_tall
            along = bend + straight / 2
            flat = (corner_x - side * along, corner_y - end * line / 2)
            upright = (corner_x - side * line / 2, corner_y - end * along)
            found.append(_box(flat, straight, line, part.colour, shown))
            found.append(_box(upright, line, straight, part.colour, shown))
            if bend:
                middle = (corner_x - side * bend, corner_y - end * bend)
                turned = DEGREES_FROM_THE_TOP[side, end]
                found.append(
                    _quarter_ring(middle, bend, line, turned, part.colour, shown)
                )
        return found

    return marks


def _plain_box(seen: _Seen, part: BoxPart) -> Marks:
    place = seen.place(part)
    opacity = seen.at(part.opacity, UNIT)
    width = seen.at(part.width, SIZE)
    height = seen.at(part.height, SIZE)
    line = seen.at(part.line, LINE)

    def marks(frame: int) -> list[drawing.Mark]:
        x, y = place(frame)
        return [
            _box(
                (
                    x + copy * part.step_x * seen.across,
                    y + copy * part.step_y * seen.tall,
                ),
                width(frame) * seen.tall,
                height(frame) * seen.tall,
                part.colour,
                opacity(frame),
                part.corner * seen.tall,
                line(frame) * seen.tall,
            )
            for copy in range(part.copies)
        ]

    return marks


def _line(seen: _Seen, part: LinePart) -> Marks:
    place = seen.place(part)
    opacity = seen.at(part.opacity, UNIT)
    to_x = seen.at(part.to_x, POSITION)
    to_y = seen.at(part.to_y, POSITION)
    thick = max(1.0, part.line * seen.tall)

    def marks(frame: int) -> list[drawing.Mark]:
        x, y = place(frame)
        across = to_x(frame) * seen.across - x
        down = to_y(frame) * seen.tall - y
        middle = (x + across / 2, y + down / 2)
        degrees = math.degrees(math.atan2(down, across))
        return [
            _box(
                middle,
                math.hypot(across, down),
                thick,
                part.colour,
                opacity(frame),
                degrees=degrees,
            )
        ]

    return marks


def _battery(seen: _Seen, part: BatteryPart) -> Marks:
    place = seen.place(part)
    opacity = seen.at(part.opacity, UNIT)
    level = seen.at(part.level, UNIT)
    tall = part.size * seen.tall
    wide = BATTERY_WIDTH_OF_HEIGHT * tall
    line = max(1.0, BATTERY_LINE_OF_HEIGHT * tall)
    gap = BATTERY_GAP_OF_HEIGHT * tall

    def marks(frame: int) -> list[drawing.Mark]:
        (x, y), shown = place(frame), opacity(frame)
        inside = (wide - 2 * gap) * level(frame)
        nub = (x + wide / 2 + line * 2, y)
        return [
            _box(
                (x, y),
                wide,
                tall,
                part.colour,
                shown,
                corner=0.18 * tall,
                line=line,
            ),
            _box(nub, line * 2, 0.4 * tall, part.colour, shown),
            _box(
                (x - wide / 2 + gap + inside / 2, y),
                inside,
                tall - 2 * gap,
                part.colour,
                shown,
            ),
        ]

    return marks


def _scale(seen: _Seen, part: ScalePart) -> Marks:
    place = seen.place(part)
    opacity = seen.at(part.opacity, UNIT)
    value = None if part.value is None else seen.at(part.value, UNIT)
    length = part.length * seen.tall
    long = part.size * seen.tall
    line = max(1.0, long * TICK_LINE)
    down = part.way == "down"
    pixels = drawing.font_pixels(part.size * LABEL_SIZE, seen.tall)

    def marks(frame: int) -> list[drawing.Mark]:
        (x, y), shown = place(frame), opacity(frame)

        def beside(along: float, away: float) -> tuple[float, float]:
            at = along * length - length / 2
            return (x + away, y + at) if down else (x + at, y + away)

        found: list[drawing.Mark] = []
        for tick in range(part.ticks):
            middle = beside(tick / (part.ticks - 1), 0)
            tall = long if tick % part.major == 0 else long * SHORT_TICK
            sides = (tall, line) if down else (line, tall)
            found.append(_box(middle, *sides, part.colour, shown))
        for number, label in enumerate(part.labels):
            along = number * part.major / (part.ticks - 1)
            at = beside(along, long if down else long * 1.4)
            found.append(
                drawing.Words(
                    label,
                    seen.files[part.font],
                    pixels,
                    "left" if down else "middle",
                    *at,
                    blue_green_red(part.colour),
                    True,
                    shown,
                )
            )
        if value:
            share = value(frame)
            points = (
                beside(share, -long * 0.7),
                beside(share - long / 2 / length, -long * 1.5),
                beside(share + long / 2 / length, -long * 1.5),
            )
            found.append(drawing.Polygon(points, blue_green_red(part.pointer), shown))
        return found

    return marks


def _moving_level(seed: int, seconds: Seconds) -> float:
    chance = random.Random(seed)
    fast, slow = (chance.uniform(0, 2 * math.pi) for _ in range(2))
    return (
        0.5
        + 0.22 * math.sin(84 * seconds + fast)
        + 0.12 * math.sin(48 * seconds + slow)
    )


def _meter(seen: _Seen, part: MeterPart) -> Marks:
    place = seen.place(part)
    opacity = seen.at(part.opacity, UNIT)
    level = None if part.level is None else seen.at(part.level, UNIT)
    wide = part.width * seen.tall
    step = wide / part.cells

    def marks(frame: int) -> list[drawing.Mark]:
        (x, y), shown = place(frame), opacity(frame)
        full = level(frame) if level else _moving_level(part.seed, seen.seconds(frame))
        return [
            _box(
                (x - wide / 2 + (cell + 0.36) * step, y),
                step * 0.72,
                part.height * seen.tall,
                part.colour if cell / part.cells < part.high_from else part.high,
                shown,
            )
            for cell in range(part.cells)
            if cell / part.cells < full
        ]

    return marks


class _PixelBox(NamedTuple):
    left: int
    top: int
    width: int
    height: int


def _histogram_box(seen: _Seen, part: HistogramPart) -> _PixelBox:
    width = max(2, min(seen.across, round(part.width * seen.tall)))
    height = max(2, min(seen.tall, round(part.height * seen.tall)))
    x, y = seen.place(part)(seen.start)
    return _PixelBox(
        min(seen.across, max(-width, round(x - width / 2))),
        min(seen.tall, max(-height, round(y - height / 2))),
        width,
        height,
    )


def _histogram_backing(seen: _Seen, part: HistogramPart) -> Marks:
    opacity = seen.at(part.opacity, UNIT)
    left, top, width, height = _histogram_box(seen, part)
    middle = (left + width / 2, top + height / 2)

    def marks(frame: int) -> list[drawing.Mark]:
        return [_box(middle, width, height, part.colour, opacity(frame))]

    return marks


def _marks_of(seen: _Seen, part: AnyPart) -> Marks:
    if isinstance(part, TextPart):
        return _text(seen, part)
    if isinstance(part, ScalePart):
        return _scale(seen, part)
    if isinstance(part, CornersPart):
        return _corners(seen, part)
    if isinstance(part, BoxPart):
        return _plain_box(seen, part)
    if isinstance(part, LinePart):
        return _line(seen, part)
    if isinstance(part, BatteryPart):
        return _battery(seen, part)
    if isinstance(part, MeterPart):
        return _meter(seen, part)
    return _histogram_backing(seen, part)


def _fonts_of(parts: list[AnyPart]) -> list[str]:
    return [
        each.font
        for each in parts
        if isinstance(each, TextPart) or (isinstance(each, ScalePart) and each.labels)
    ]


def _layer_of(seen: _Seen, parts: list[AnyPart]) -> Path:
    made = [(part, _marks_of(seen, part)) for part in parts]
    frames = [
        tuple(
            mark
            for part, marks in made
            if seen.shown(part, frame)
            for mark in marks(frame)
        )
        for frame in covered_frames(seen.on)
    ]
    on = seen.on
    return drawing.layer(frames, (on.width, on.height), on.fps, on.cache)


def _measured_part(on: Canvas, part: HistogramPart) -> str:
    if part.of_width == 1 and part.of_height == 1:
        return ""
    width = max(2, round(part.of_width * on.width))
    height = max(2, round(part.of_height * on.height))
    left = min(on.width - width, max(0, round(part.of_x * on.width - width / 2)))
    top = min(on.height - height, max(0, round(part.of_y * on.height - height / 2)))
    return f"crop={width}:{height}:{left}:{top},"


def _bars_of_the_shot(seen: _Seen, part: HistogramPart) -> str:
    on = seen.on
    left, top, width, height = _histogram_box(seen, part)
    shown = shown_frames(on)
    start = shown.start - on.shot_first_frame
    small = f"{max(2, on.width // HISTOGRAM_SHRINK)}:{max(2, on.height // HISTOGRAM_SHRINK)}"
    # ffmpeg 6.1 finds no formats for histogram when format comes before scale.
    return (
        f"trim=start_frame={start}:end_frame={start + len(shown)},"
        f"settb=AVTB,setpts=(N+{shown.start})/{on.fps}/TB,"
        f"{_measured_part(on, part)}scale={small},format=gray,"
        f"histogram=level_height={HISTOGRAM_PIXELS}:scale_height=0:fgopacity=1"
        ":bgopacity=1,format=gray,lut=c0='if(gt(val,127),255,0)',"
        f"scale={width}:{height}:flags=area,"
        f"pad={on.width + 2 * width}:{on.height + 2 * height}:{left + width}:{top + height},"
        f"crop={on.width}:{on.height}:{width}:{height},{just_before_each_frame(on)}"
    )


def _over_the_shot(seen: _Seen, parts: list[AnyPart]) -> str:
    on = seen.on
    name = on.instance
    found = next(
        (n for n, part in enumerate(parts) if isinstance(part, HistogramPart)), None
    )
    if found is None:
        return layer_over_shot(on, _layer_of(seen, parts), f"{name}_screen")
    histogram = parts[found]
    assert isinstance(histogram, HistogramPart)
    under, over = parts[:found], parts[found + 1 :]
    chains = [f"split=2[{name}_shot][{name}_see]"]
    chains.append(f"[{name}_see]{_bars_of_the_shot(seen, histogram)}[{name}_bars]")
    backing = layer_source(on, _layer_of(seen, [histogram]))
    chains.append(f"{backing},split=2[{name}_colour][{name}_solid]")
    chains.append(
        f"[{name}_solid]alphaextract[{name}_alpha];"
        f"[{name}_alpha][{name}_bars]blend=all_mode=multiply:shortest=1[{name}_cover];"
        f"[{name}_colour][{name}_cover]alphamerge[{name}_histogram]"
    )
    layers = []
    for label, group in (("under", under), ("histogram", []), ("over", over)):
        if group:
            chains.append(f"{layer_source(on, _layer_of(seen, group))}[{name}_{label}]")
        if group or label == "histogram":
            layers.append(f"{name}_{label}")
    return ";".join([*chains, *overlaid(f"{name}_shot", layers)])


def _reads_the_shot(settings: dict[str, Any]) -> bool:
    return any(part.part == "histogram" for part in settings["parts"])


@effect(
    draws=True,
    reads_the_shot=_reads_the_shot,
    examples=[
        {
            "parts": [
                {"part": "corners", "width": 0.5, "height": 0.75},
                {
                    "part": "box",
                    "x": 0.12,
                    "y": 0.06,
                    "width": 0.014,
                    "height": 0.014,
                    "corner": 1,
                    "colour": "#ff3228",
                    "blink": 0.5,
                },
                {
                    "part": "text",
                    "words": "REC 0{timer}:{frames}",
                    "x": 0.18,
                    "y": 0.06,
                    "anchor": "left",
                },
            ]
        },
        {
            "clock": "2026-03-14T14:20:00",
            "parts": [
                {
                    "part": "text",
                    "words": "{clock:%b %-d %Y  %H:%M:%S}",
                    "y": 0.9,
                    "capitals": True,
                },
                {
                    "part": "text",
                    "words": "{number} m",
                    "y": 0.8,
                    "number": [{"at": 0, "value": 12}, {"at": 1, "value": 40}],
                },
                {"part": "line", "x": 0, "y": 0.33, "to_x": 1, "to_y": 0.33},
                {"part": "battery", "x": 0.8, "y": 0.1, "level": 0.6},
                {
                    "part": "scale",
                    "way": "down",
                    "x": 0.9,
                    "length": 0.3,
                    "ticks": 7,
                    "labels": ["+3", "0", "-3"],
                    "value": 0.5,
                },
                {"part": "meter", "x": 0.3, "y": 0.95},
                {"part": "histogram", "x": 0.75, "y": 0.7},
            ],
        },
    ],
)
def screen(
    on: Canvas,
    clock: Annotated[
        str | None,
        AfterValidator(_checked_date_and_time),
        Field(
            description="The date and time at the effect's start that {clock:...} "
            "runs from, such as 2026-03-14T14:20:00: the clip's own taken, from pmag "
            "frames, plus the seconds of the clip at which the effect starts. A "
            "fraction of a second is dropped. Never filled in by itself.",
        ),
    ] = None,
    *,
    parts: Annotated[
        list[AnyPart],
        Field(min_length=1, max_length=MOST_PARTS, description=PARTS_HELP),
        AfterValidator(_can_be_drawn_together),
    ],
) -> str:
    """What a camera's screen shows over the shot: REC, a running clock, a battery, a focus box, scales and meters."""
    if not shown_frames(on):
        return "null"
    return _over_the_shot(_Seen(on, clock, parts), parts)
