from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple, Self

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field, TypeAdapter, field_validator, model_validator

from pocketmagpie import colour, shape_follow, timing
from pocketmagpie.colour import GRADE_LUT_POINTS, LUMA, Grade
from pocketmagpie.cutouts import (
    SavedCutouts,
    cut_out_hash,
    cut_out_size,
    first_frame_from,
    frame_shown,
    grown_matte,
    held_picture,
    last_picture,
    load_saved,
    picture_frame,
    resized,
    saved_cutouts,
    smooth_edged,
    span_of_picture,
)
from pocketmagpie.pointed import PointedObject, SoftObject
from pocketmagpie.proxies import proxy_fps, ready_proxy
from pocketmagpie.scan import File
from pocketmagpie.state import (
    Folder,
    Fraction,
    Seconds,
    State,
    UserError,
    refuse_links,
    short_fingerprint,
)
from pocketmagpie.timing import Playback
from pocketmagpie.tools import encode_frames

if TYPE_CHECKING:
    from pocketmagpie.assemble import Clip

ZONES_VERSION = 2
MOST_ZONES = 8
FOLLOW_MARGIN: Seconds = 1
HUE_FALLOFF_DEGREES = 180
GREY_CHROMA = 0.02
COLOURED_CHROMA = 0.1
SIGMAS_PER_EDGE = 3
ANTIALIASING = 4
SMALLEST_REDUCED_SIGMA = 8
SUBPIXEL_BITS = 4
AMOUNT_SIDE = 8
# `pmag frames` prints times to 3 decimals, so a frame's time can read a little late.
MOST_ROUNDED_UP = 0.0005
# swscale makes 255 into 65280 of 65535; zscale makes it 65535.
GRAY_TO_RGB16 = f"format=gbrp,{colour.SAME_LEVELS_IN_RGB},format=gbrp16le"

Level = Annotated[float, Field(ge=0, le=1)]
Degrees = Annotated[float, Field(ge=0, le=360)]
PicturePart = Annotated[float, Field(ge=-1, le=2)]
Values = NDArray[np.float64]
Gray = NDArray[np.uint8]


class Tones(State):
    light: tuple[Level, Level] | None = Field(
        default=None, description="[low, high] of the light, 0 black to 1 white."
    )
    hue: tuple[Degrees, Degrees] | None = Field(
        default=None,
        description="[from, to] in degrees: 0 red, 120 green, 240 blue. It may wrap, "
        "such as [330, 30].",
    )
    saturation: tuple[Level, Level] | None = Field(
        default=None, description="[low, high], 0 grey to 1 pure colour."
    )
    soft: float = Field(
        default=0.1, ge=0.02, le=1, description="How gradual the edges of a range are."
    )

    @field_validator("light", "saturation")
    @classmethod
    def _rising(cls, pair: tuple[float, float] | None) -> tuple[float, float] | None:
        if pair and pair[0] >= pair[1]:
            raise ValueError(
                f"{list(pair)} picks nothing. Fix: give [low, high] with low below high"
            )
        return pair

    @field_validator("hue")
    @classmethod
    def _an_arc(cls, pair: tuple[float, float] | None) -> tuple[float, float] | None:
        if pair and pair[0] == pair[1]:
            raise ValueError(
                f"{list(pair)} is no range of hues. Fix: give two different ends, such "
                "as [200, 250]"
            )
        return pair

    @model_validator(mode="after")
    def _picks_something(self) -> Self:
        if not (self.light or self.hue or self.saturation):
            raise ValueError(
                "the key picks everything. Fix: give light, hue or saturation"
            )
        return self


class Shape(State):
    points: list[tuple[PicturePart, PicturePart]] = Field(
        min_length=3,
        max_length=24,
        description="The corners of a polygon, as parts of the clip's whole picture: x "
        "from the left edge, y from the top, as in pmag frames. They may lie outside.",
    )
    at: float = Field(
        ge=0, description="The second of the clip that the points were drawn on."
    )
    soft: Fraction = Field(
        default=0.05, description="The width of the edge, a part of the height."
    )
    follow: Literal["scene", "inside", "none"] = Field(
        default="scene",
        description="scene: moves as the whole picture moves. inside: moves as what is "
        "inside it moves. none: stays where it was drawn.",
    )


class Zone(State):
    name: str = Field(default="", max_length=40, description="For the sheet.")
    grade: Grade = Field(description="As in pmag edit grade, for this zone only.")
    key: Tones | None = Field(default=None, description="Picks by colour or light.")
    shape: Shape | None = Field(default=None, description="Picks inside a polygon.")
    object: SoftObject | None = Field(
        default=None, description="Picks a thing that pmag cutouts cut out."
    )
    invert: bool = Field(default=False, description="Grades everything else instead.")

    @field_validator("grade")
    @classmethod
    def _does_something(cls, grade: Grade) -> Grade:
        if grade.is_neutral:
            raise ValueError(
                "the grade changes nothing. Fix: set at least one control, or leave "
                "the zone out"
            )
        return grade

    @model_validator(mode="after")
    def _is_a_part(self) -> Self:
        if not (self.key or self.shape or self.object):
            raise ValueError(
                "a zone without key, shape or object is the whole picture. Fix: give "
                "one, or use the clip's grade (pmag edit grade --clip)"
            )
        return self

    @property
    def windowed(self) -> bool:
        return bool(self.shape or self.object)


Zones = Annotated[list[Zone], Field(max_length=MOST_ZONES)]
ZONES = TypeAdapter(Zones)


def late_problem(zones: Sequence[Zone], duration: Seconds, photo: bool) -> str | None:
    last = 0 if photo else duration
    for number, zone in enumerate(zones, 1):
        if zone.shape and zone.shape.at > last:
            what = "a photo" if photo else f"{duration:.2f} s long"
            return (
                f"zone {number}: shape.at is {zone.shape.at:g}, but the clip is {what}. "
                f"Fix: give the second the points were drawn on, at most {last:.2f}"
            )
    return None


def _smooth(x: Values) -> Values:
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _in_range(value: Values, ends: tuple[float, float], soft: float) -> Values:
    low, high = ends
    found = np.ones_like(value)
    if low > 0:
        found *= _smooth((value - (low - soft)) / soft)
    if high < 1:
        found *= _smooth((high + soft - value) / soft)
    return found


def _hue_and_saturation(rgb: Values) -> tuple[Values, Values]:
    flat = rgb.astype(np.float32).reshape(-1, 1, 3)
    hsv = cv2.cvtColor(flat, cv2.COLOR_RGB2HSV).reshape(rgb.shape).astype(np.float64)
    return hsv[..., 0], hsv[..., 1]


def _near_hue(hue: Values, ends: tuple[float, float], soft: float) -> Values:
    start, end = ends
    width = end - start if end > start else end - start + 360
    past = (hue - start) % 360
    outside = np.where(past <= width, 0, np.minimum(past - width, 360 - past))
    return _smooth(1 - outside / (soft * HUE_FALLOFF_DEGREES))


def picked(rgb: Values, key: Tones) -> Values:
    hue, saturation = _hue_and_saturation(rgb)
    found = np.ones(rgb.shape[:-1])
    if key.light:
        found *= _in_range(rgb @ LUMA, key.light, key.soft)
    if key.saturation:
        found *= _in_range(saturation, key.saturation, key.soft)
    if key.hue:
        chroma = np.ptp(rgb, axis=-1)
        coloured = (chroma - GREY_CHROMA) / (COLOURED_CHROMA - GREY_CHROMA)
        found *= np.clip(coloured, 0, 1)
        found *= _near_hue(hue, key.hue, key.soft)
    return found


def mask_of(rgb: Values, zone: Zone, window: float) -> Values:
    found = picked(rgb, zone.key) if zone.key else np.ones(rgb.shape[:-1])
    found = found * window
    return 1 - found if zone.invert else found


def _cube(cache: Path, zone: Zone, window: float, show_mask: bool) -> str:
    always_untouched = window == 0 and not zone.invert
    if always_untouched and not show_mask:
        return ""
    wanted = [
        ZONES_VERSION,
        GRADE_LUT_POINTS,
        colour.GRADE_MATHS_VERSION,
        zone.grade.model_dump(),
        zone.key.model_dump() if zone.key else None,
        zone.invert,
        window,
        show_mask,
    ]

    def coloured(grid: Values) -> Values:
        mask = mask_of(grid, zone, window)[..., None]
        if show_mask:
            return np.broadcast_to(mask, grid.shape)
        return np.asarray(grid + mask * (colour.grade(grid, zone.grade) - grid))

    path = cache / f"{short_fingerprint(wanted, 24)}.cube"
    return colour.lut_filter(colour.cube_file(path, coloured))


class Stage(NamedTuple):
    outside: str
    inside: str
    mask: Path | None
    amount: Path | None = None


def stage(cache: Path, zone: Zone, mask: Path | None, show_mask: bool = False) -> Stage:
    outside = _cube(cache, zone, 0, show_mask) if zone.windowed else ""
    return Stage(outside, _cube(cache, zone, 1, show_mask), mask)


def shown_mask(mask: Path, whole_to_shown: str, size: Sequence[int], fps: float) -> str:
    # A time base of one frame keeps PTS counting frames.
    return (
        f"{colour.movie_filter(mask)},settb=1/{fps},setpts=N,{whole_to_shown}"
        f"scale={size[0]}:{size[1]}:flags=bilinear"
    )


class Zoned(NamedTuple):
    stages: tuple[Stage, ...]
    then: str = ""
    label: str = ""

    def filters(self, whole_to_shown: str, size: Sequence[int], fps: float) -> str:
        text = "format=gbrp16le,"
        for number, each in enumerate(self.stages):
            name = f"{self.label}zone{number}"
            staged = each.inside
            if each.mask is not None:
                staged = (
                    f"split[{name}a][{name}b];"
                    f"[{name}a]{each.outside or 'null'}[{name}o];"
                    f"[{name}b]{each.inside or 'null'}[{name}i];"
                    f"{shown_mask(each.mask, whole_to_shown, size, fps)},{GRAY_TO_RGB16}[{name}w];"
                    f"[{name}o][{name}i][{name}w]maskedmerge,settb=1/{fps}"
                )
            if each.amount is not None:
                how_much = shown_mask(each.amount, "", size, fps)
                staged = (
                    f"split[{name}p][{name}q];"
                    f"[{name}q]{staged}[{name}s];"
                    f"{how_much},{GRAY_TO_RGB16}[{name}t];"
                    f"[{name}p][{name}s][{name}t]maskedmerge,settb=1/{fps}"
                )
            text += f"{staged},"
        return text + self.then


def clip_frames(
    read_from: Seconds,
    playback: Playback,
    span: tuple[int, int],
    fps: float,
    rate: float,
) -> list[int]:
    first, frames = span
    if playback.freeze:
        return [picture_frame(0, read_from, rate, fps)]
    ends = timing.played_at_frame_ends(
        playback.speed, first, max(1, frames), fps, playback.reverse
    )
    return [
        frame_shown(
            read_from, read_from + timing.last_moment_shown(start, end, fps), rate
        )
        for start, end in pairwise(ends)
    ]


def _polygon(points: Values, size: tuple[int, int], sigma: float) -> Values:
    reduction = max(1, int(sigma // SMALLEST_REDUCED_SIGMA))
    if reduction == 1:
        return _drawn_polygon(points, size, sigma, ANTIALIASING)
    # OpenCV fills the pixels that an edge touches, so a polygon drawn small would grow
    # by part of a small pixel: draw it as finely as at full size.
    finer = max(ANTIALIASING, 4 * reduction)
    width, height = size
    wide, high = ceil(width / reduction), ceil(height / reduction)
    one_more_each_side = _drawn_polygon(
        points / reduction + 1, (wide + 2, high + 2), sigma / reduction, finer
    )
    grown = cv2.resize(
        one_more_each_side,
        ((wide + 2) * reduction, (high + 2) * reduction),
        interpolation=cv2.INTER_LINEAR,
    )
    cut = grown[reduction : reduction + height, reduction : reduction + width]
    return np.asarray(cut, np.float32)


def _drawn_polygon(
    points: Values, size: tuple[int, int], sigma: float, finer: int
) -> Values:
    width, height = size
    pad = ceil(SIGMAS_PER_EDGE * sigma) + 1
    wide, high = width + 2 * pad, height + 2 * pad
    drawn = np.zeros((high * finer, wide * finer), np.uint8)
    corners = (points + pad) * finer - 0.5
    exact = np.round(corners * 2**SUBPIXEL_BITS).astype(np.int32)
    cv2.fillPoly(drawn, [exact], 255, cv2.LINE_8, SUBPIXEL_BITS)
    small = cv2.resize(drawn, (wide, high), interpolation=cv2.INTER_AREA)
    soft = small.astype(np.float32) / 255
    if sigma > 0:
        soft = np.asarray(cv2.GaussianBlur(soft, (0, 0), sigma), np.float32)
    return soft[pad : pad + height, pad : pad + width]


def _softened(matte: Gray, sigma: float) -> Values:
    found = matte.astype(np.float64) / 255
    if sigma <= 0:
        return found
    blurred = cv2.GaussianBlur(found, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)
    return np.asarray(blurred, np.float64)


class Window(NamedTuple):
    shape: Shape | None
    object: SoftObject | None
    size: tuple[int, int]
    track: shape_follow.Track | None
    cut_out: SavedCutouts | None

    def at(self, proxy_frame: int) -> Gray:
        width, height = self.size
        found = np.ones((height, width), np.float32)
        if shape := self.shape:
            points = np.array(shape.points) * self.size
            if self.track:
                points = shape_follow.moved(points, self.track.matrix(proxy_frame))
            found *= _polygon(points, self.size, shape.soft * height / SIGMAS_PER_EDGE)
        if (thing := self.object) and self.cut_out:
            matte = self.cut_out.matte(self.cut_out.number_of(proxy_frame))
            matte = grown_matte(resized(matte, self.size), thing.grow)
            sigma = thing.soft * height / SIGMAS_PER_EDGE
            found *= _softened(smooth_edged(matte), sigma)
        return np.asarray(np.round(found * 255), np.uint8)


class Filmed(NamedTuple):
    folder: Folder
    file: File
    in_: Seconds
    out: Seconds
    freeze: bool

    @classmethod
    def of(cls, folder: Folder, file: File, clip: "Clip") -> Self:
        return cls(folder, file, clip.in_, clip.out, clip.freeze)

    @property
    def rate(self) -> float:
        return proxy_fps(self.folder, self.file)

    @property
    def size(self) -> tuple[int, int]:
        assert self.file.video
        return cut_out_size(self.file.video)

    @property
    def last_frame(self) -> int:
        assert self.file.video
        return last_picture(self.file.video, self.rate)

    def frame(self, seconds: Seconds) -> int:
        first = first_frame_from(seconds - MOST_ROUNDED_UP, self.rate)
        return min(max(0, first), self.last_frame)

    def held_frame(self, fps: float) -> int:
        from pocketmagpie.assemble import begin

        assert self.file.video
        return self.frame_of_still(begin(self.in_, self.file.video), fps)

    def frame_of_still(self, seek: Seconds, fps: float) -> int:
        assert self.file.video
        return held_picture(self.file.video, seek, self.rate, fps)


def following(
    filmed: Filmed, shape: Shape, frames: Sequence[int] = ()
) -> shape_follow.Track | None:
    if shape.follow == "none" or filmed.file.kind == "photo":
        return None
    at = filmed.frame(shape.at)
    end = filmed.in_ if filmed.freeze else filmed.out
    wanted = [
        at,
        filmed.frame(filmed.in_ - FOLLOW_MARGIN),
        filmed.frame(end + FOLLOW_MARGIN),
        *frames,
    ]
    footage = shape_follow.Footage(
        ready_proxy(filmed.folder, filmed.file),
        filmed.size,
        filmed.rate,
        min(wanted),
        min(max(wanted), filmed.last_frame),
    )
    inside = None
    if shape.follow == "inside":
        inside = np.array(shape.points) * filmed.size
    return shape_follow.follow(filmed.folder.state / "cache/zones", footage, at, inside)


def cut_out_of_shot(filmed: Filmed, thing: PointedObject, fps: float) -> Path:
    start, end = filmed.in_, filmed.out
    if filmed.freeze:
        start, end = span_of_picture(filmed.held_frame(fps), filmed.rate)
    assert filmed.file.clip
    return saved_cutouts(
        filmed.folder,
        filmed.file.clip,
        start,
        end,
        thing.target,
        "make the shot longer with pmag build",
    )


def missing_cut_outs(filmed: Filmed, zones: Sequence[Zone], fps: float) -> list[str]:
    refusals = []
    for zone in zones:
        if zone.object:
            try:
                cut_out_of_shot(filmed, zone.object, fps)
            except UserError as refusal:
                refusals.append(str(refusal))
    return refusals


def window_video(
    filmed: Filmed,
    shape: Shape | None,
    thing: SoftObject | None,
    frames: list[int],
    fps: float,
) -> Path:
    window = window_of(filmed, shape, thing, frames, fps)
    made = short_fingerprint([*window.made_from, frames, fps], 24)
    output = filmed.folder.state / "cache/effects/zones" / f"{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    encode_frames(_drawn(window.load(), frames), filmed.size, fps, output)
    return output


class Windowing(NamedTuple):
    made_from: list[object]
    load: Callable[[], Window]


def window_of(
    filmed: Filmed,
    shape: Shape | None,
    thing: SoftObject | None,
    frames: list[int],
    fps: float,
) -> Windowing:
    track = following(filmed, shape, frames) if shape else None
    cut_out = cut_out_of_shot(filmed, thing, fps) if thing else None
    proxy = ready_proxy(filmed.folder, filmed.file)
    made_from: list[object] = [
        ZONES_VERSION,
        shape.model_dump(mode="json") if shape else None,
        track.model_dump(mode="json") if track else None,
        thing.model_dump(mode="json") if thing else None,
        cut_out_hash(cut_out) if cut_out else None,
        proxy.name,
        proxy.stat().st_size,
        filmed.size,
    ]

    def load() -> Window:
        saved = load_saved(cut_out) if cut_out else None
        return Window(shape, thing, filmed.size, track, saved)

    return Windowing(made_from, load)


def amount_video(cache: Path, amounts: Sequence[float], fps: float) -> Path:
    levels = [round(amount * 255) for amount in amounts]
    made = short_fingerprint([ZONES_VERSION, levels, fps], 24)
    output = cache / f"amount-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    side = AMOUNT_SIDE
    pictures = (bytes([level]) * side * side for level in levels)
    encode_frames(pictures, (side, side), fps, output)
    return output


def _drawn(window: Window, frames: list[int]) -> Iterator[bytes]:
    last, picture = None, b""
    for frame in frames:
        if frame != last:
            last, picture = frame, window.at(frame).tobytes()
        yield picture


def with_object_gone(zones: Sequence[Zone], gone: PointedObject) -> list[Zone]:
    return [
        _without_its_object(zone)
        if zone.object and zone.object.target == gone.target
        else zone
        for zone in zones
    ]


def _without_its_object(zone: Zone) -> Zone:
    everywhere = {"object": None, "shape": None, "key": None, "invert": False}
    ungraded = {} if zone.invert else {"grade": Grade()}
    return zone.model_copy(update=everywhere | ungraded)


def stages(
    filmed: Filmed,
    zones: Sequence[Zone],
    frames: list[int],
    fps: float,
    mask_of_last: bool = False,
) -> tuple[Stage, ...]:
    cache = filmed.folder.state / "cache/grades"
    found = []
    for number, zone in enumerate(zones, 1):
        mask = (
            window_video(filmed, zone.shape, zone.object, frames, fps)
            if zone.windowed
            else None
        )
        found.append(stage(cache, zone, mask, mask_of_last and number == len(zones)))
    return tuple(found)


def lost_share(filmed: Filmed, zone: Zone) -> float | None:
    track = following(filmed, zone.shape) if zone.shape else None
    return track.lost_share if track else None
