from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from math import ceil, floor
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple, Self

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field, TypeAdapter, field_validator, model_validator

from pocketmagpie import colour, shape_follow, timing
from pocketmagpie.colour import GRADE_LUT_POINTS, Grade
from pocketmagpie.cutouts import (
    ALONG_EDGE,
    ALONG_VERSION,
    SavedCutouts,
    cut_out_hash,
    cut_out_size,
    first_frame_from,
    frame_shown,
    grown_matte,
    held_picture,
    last_picture,
    load_along_the_picture,
    picture_frame,
    place_due,
    resized,
    saved_cutouts,
    smooth_edged,
    span_of_picture,
)
from pocketmagpie.keys import EaseThatStays, Key, check_key_order, value_at
from pocketmagpie.pointed import PointedObject, SoftObject
from pocketmagpie.presets import fit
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
from pocketmagpie.tones import Tones, Values, picked
from pocketmagpie.tools import encode_frames

if TYPE_CHECKING:
    from pocketmagpie.assemble import Clip

ZONES_VERSION = 3
MOST_ZONES = 8
FOLLOW_MARGIN: Seconds = 1
SIGMAS_PER_EDGE = 3
ANTIALIASING = 4
SMALLEST_REDUCED_SIGMA = 8
SUBPIXEL_BITS = 4
AMOUNT_SIDE = 8
CLARITY_RADIUS_OF_HEIGHT = 0.02
BLUR_REDUCTION = 4
# A part of the full level. Chosen by eye: more shows as a halo along hard edges.
MOST_SHARPENED = 0.08
BLOOM_RADIUS_OF_HEIGHT = 0.04
BLOOM_STARTS_AT_LUMA = 0.65
BLOOM_FULL_AT_LUMA = 0.95
# `pmag frames` prints times to 3 decimals, so a frame's time can read a little late.
MOST_ROUNDED_UP = 0.0005
# swscale makes 255 into 65280 of 65535; zscale makes it 65535.
GRAY_TO_RGB16 = f"format=gbrp,{colour.SAME_LEVELS_IN_RGB},format=gbrp16le"

PicturePart = Annotated[float, Field(ge=-1, le=2)]
Gray = NDArray[np.uint8]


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


class AmountKey(State):
    at: float = Field(ge=0, description="The second of the clip, as shape.at.")
    value: Fraction
    ease: EaseThatStays = "linear"


AmountKeys = Annotated[list[AmountKey], Field(min_length=2)]


class Zone(State):
    name: str = Field(default="", max_length=40, description="For the sheet.")
    grade: Grade = Field(
        default_factory=Grade,
        description="As in pmag edit grade, for this zone only.",
    )
    key: Tones | None = Field(default=None, description="Picks by colour or light.")
    shape: Shape | None = Field(default=None, description="Picks inside a polygon.")
    object: SoftObject | None = Field(
        default=None, description="Picks a thing that pmag cutouts cut out."
    )
    invert: bool = Field(default=False, description="Grades everything else instead.")
    amount: Fraction | AmountKeys = Field(
        default=1,
        exclude_if=lambda amount: amount == 1,
        description="How much of the grade is on: a number, or keys over the clip.",
    )

    clarity: float = Field(
        default=0,
        ge=-1,
        le=1,
        exclude_if=lambda clarity: clarity == 0,
        description="Contrast of details: above 0 brings them out, below 0 softens.",
    )
    bloom: Fraction = Field(
        default=0,
        exclude_if=lambda bloom: bloom == 0,
        description="Soft light that the bright parts spill over what is round them.",
    )

    @field_validator("amount")
    @classmethod
    def _is_on_sometime(
        cls, amount: float | list[AmountKey]
    ) -> float | list[AmountKey]:
        if isinstance(amount, list):
            check_key_order(amount)
            values = [key.value for key in amount]
        else:
            values = [amount]
        if not any(values):
            raise ValueError(
                "the zone is never on. Fix: give an amount above 0, or leave the "
                "zone out"
            )
        return amount

    @model_validator(mode="after")
    def _does_something(self) -> Self:
        if self.grade.is_neutral and not (self.clarity or self.bloom):
            raise ValueError(
                "the grade changes nothing. Fix: set at least one control, clarity or "
                "bloom, or leave the zone out"
            )
        return self

    @model_validator(mode="after")
    def _is_a_part(self) -> Self:
        more_than_a_grade = isinstance(self.amount, list) or self.clarity or self.bloom
        whole_is_fine = more_than_a_grade and not self.invert
        if not (self.key or self.shape or self.object or whole_is_fine):
            raise ValueError(
                "a zone without key, shape or object is the whole picture. Fix: give "
                "one, or use the clip's grade (pmag edit grade --clip)"
            )
        return self

    @property
    def windowed(self) -> bool:
        return bool(self.shape or self.object)

    def amount_at(self, second: Seconds) -> float:
        if not isinstance(self.amount, list):
            return self.amount
        return value_at([Key(**dict(key)) for key in self.amount], second)


CHANGES_NOTHING = {"grade": Grade(), "clarity": 0, "bloom": 0}


Zones = Annotated[list[Zone], Field(max_length=MOST_ZONES)]
ZONES = TypeAdapter(Zones)


def late_problem(zones: Sequence[Zone], duration: Seconds, photo: bool) -> str | None:
    last = 0 if photo else duration
    for number, zone in enumerate(zones, 1):
        if isinstance(zone.amount, list) and (photo or zone.amount[-1].at > last):
            if photo:
                return (
                    f"zone {number}: amount has keys, but the clip is a photo. "
                    "Fix: give a number"
                )
            return (
                f"zone {number}: an amount key at {zone.amount[-1].at:g} is after the "
                f"end of the clip, which is {duration:.2f} s long. Fix: give seconds "
                "of the clip"
            )
        if zone.shape and zone.shape.at > last:
            what = "a photo" if photo else f"{duration:.2f} s long"
            return (
                f"zone {number}: shape.at is {zone.shape.at:g}, but the clip is {what}. "
                f"Fix: give the second the points were drawn on, at most {last:.2f}"
            )
    return None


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


def _bright(rgb: Values) -> Values:
    past = rgb @ colour.LUMA - BLOOM_STARTS_AT_LUMA
    part = np.clip(past / (BLOOM_FULL_AT_LUMA - BLOOM_STARTS_AT_LUMA), 0, 1)
    return np.asarray(part * part * (3 - 2 * part))


def _light_cube(cache: Path, zone: Zone, window: float) -> str:
    if window == 0 and not zone.invert:
        return _filled(False)
    wanted = [
        "light",
        ZONES_VERSION,
        GRADE_LUT_POINTS,
        colour.GRADE_MATHS_VERSION,
        BLOOM_STARTS_AT_LUMA,
        BLOOM_FULL_AT_LUMA,
        zone.grade.model_dump(),
        zone.key.model_dump() if zone.key else None,
        zone.invert,
        window,
    ]

    def lit(grid: Values) -> Values:
        mask = mask_of(grid, zone, window)
        graded = grid + mask[..., None] * (colour.grade(grid, zone.grade) - grid)
        return np.asarray(graded * (mask * _bright(graded))[..., None])

    path = cache / f"{short_fingerprint(wanted, 24)}.cube"
    return colour.lut_filter(colour.cube_file(path, lit))


class Bloom(NamedTuple):
    strength: float
    outside: str
    inside: str


class Stage(NamedTuple):
    outside: str
    inside: str
    mask: Path | None
    amount: Path | None = None
    clarity: float = 0
    detail_grade: str = ""
    bloom: Bloom | None = None


def _filled(white: bool) -> str:
    level = "maxval" if white else "0"
    return f"lutrgb=r={level}:g={level}:b={level}"


def _detail_stage(cache: Path, zone: Zone, mask: Path | None) -> Stage:
    outside = _filled(zone.invert) if zone.windowed else ""
    inside = _filled(not zone.invert) if zone.windowed else ""
    if zone.key:
        inside = _cube(cache, zone, 1, show_mask=True)
    graded = ""
    if not zone.grade.is_neutral:
        everywhere = zone.model_copy(update={"key": None, "invert": False})
        graded = _cube(cache, everywhere, 1, show_mask=False)
    return Stage(outside, inside, mask, clarity=zone.clarity, detail_grade=graded)


def stage(cache: Path, zone: Zone, mask: Path | None, show_mask: bool = False) -> Stage:
    if show_mask:
        return _graded_stage(cache, zone, mask, show_mask)
    if zone.clarity:
        drawn = _detail_stage(cache, zone, mask)
    elif zone.grade.is_neutral:
        drawn = Stage("", "", mask)
    else:
        drawn = _graded_stage(cache, zone, mask)
    if not zone.bloom:
        return drawn
    outside = _light_cube(cache, zone, 0) if zone.windowed else ""
    bloom = Bloom(zone.bloom, outside, _light_cube(cache, zone, 1))
    return drawn._replace(bloom=bloom)


def _graded_stage(
    cache: Path, zone: Zone, mask: Path | None, show_mask: bool = False
) -> Stage:
    outside = _cube(cache, zone, 0, show_mask) if zone.windowed else ""
    return Stage(outside, _cube(cache, zone, 1, show_mask), mask)


def shown_mask(mask: Path, whole_to_shown: str, size: Sequence[int], fps: float) -> str:
    # A time base of one frame keeps PTS counting frames.
    return (
        f"{colour.movie_filter(mask)},settb=1/{fps},setpts=N,{whole_to_shown}"
        f"scale={size[0]}:{size[1]}:flags=bilinear"
    )


def _blurred(size: Sequence[int], radius_of_height: float) -> str:
    wide, high = (max(1, side // BLUR_REDUCTION) for side in size)
    sigma = radius_of_height * high
    zscale = f"{colour.SAME_LEVELS_IN_RGB}:filter=bilinear"
    return (
        f"{zscale}:w={wide}:h={high},gblur=sigma={sigma:.3f}:steps=2,"
        f"{zscale}:w={size[0]}:h={size[1]}"
    )


def _weight_by_tone(amount: float) -> str:
    weight = f"'{amount:.4f}*maxval*(1-pow(2*val/maxval-1,4))'"
    return f"lutrgb=r={weight}:g={weight}:b={weight}"


def _with_clarity(name: str, clarity: float, size: Sequence[int], fps: float) -> str:
    base = f"[{name}blurred]{_blurred(size, CLARITY_RADIUS_OF_HEIGHT)}[{name}base]"
    target = f"{name}base"
    graph = f"split=3[{name}kept][{name}blurred][{name}tones];{base};"
    if clarity > 0:
        target = f"{name}sharp"
        limit = round(MOST_SHARPENED * 65535)
        # blend does this in half the time of mix with weights 2 -1.
        graph = (
            f"split=7[{name}kept][{name}twice][{name}once][{name}low][{name}high]"
            f"[{name}blurred][{name}tones];{base};"
            f"[{name}once][{name}base]blend=all_mode=grainextract[{name}apart];"
            f"[{name}twice][{name}apart]blend=all_mode=grainmerge[{name}over];"
            f"[{name}over][{name}low][{name}high]"
            f"maskedclamp=undershoot={limit}:overshoot={limit}[{target}];"
        )
    return (
        f"{graph}[{name}tones]{_weight_by_tone(abs(clarity))}[{name}weight];"
        f"[{name}kept][{target}][{name}weight]maskedmerge,settb=1/{fps}"
    )


def _detailed_within_mask(
    name: str, stage: Stage, mask: str, size: Sequence[int], fps: float
) -> str:
    detailed = _with_clarity(name, stage.clarity, size, fps)
    if stage.detail_grade:
        detailed += f",{stage.detail_grade}"
    if not mask:
        return detailed
    return (
        f"split=3[{name}c][{name}d][{name}e];"
        f"[{name}d]{detailed}[{name}f];"
        f"[{name}e]{mask}[{name}g];"
        f"[{name}c][{name}f][{name}g]maskedmerge,settb=1/{fps}"
    )


def _merged_by_mask(name: str, outside: str, inside: str, mask: str, fps: float) -> str:
    return (
        f"split[{name}a][{name}b];"
        f"[{name}a]{outside or 'null'}[{name}o];"
        f"[{name}b]{inside or 'null'}[{name}i];"
        f"{mask},{GRAY_TO_RGB16}[{name}w];"
        f"[{name}o][{name}i][{name}w]maskedmerge,settb=1/{fps}"
    )


def _bloomed(
    name: str,
    bloom: Bloom,
    staged: str,
    mask: str,
    size: Sequence[int],
    fps: float,
) -> str:
    light = bloom.inside
    if mask:
        light = _merged_by_mask(f"{name}light", bloom.outside, bloom.inside, mask, fps)
    return (
        f"split[{name}unlit][{name}source];"
        f"[{name}source]{light},{_blurred(size, BLOOM_RADIUS_OF_HEIGHT)}[{name}glow];"
        f"[{name}unlit]{staged or 'null'}[{name}lit];"
        f"[{name}lit][{name}glow]blend=all_mode=screen:all_opacity={bloom.strength:.4f},"
        f"settb=1/{fps}"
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
            mask = ""
            if each.mask is not None:
                mask = shown_mask(each.mask, whole_to_shown, size, fps)
            if mask and (each.outside or each.inside):
                staged = _merged_by_mask(name, each.outside, each.inside, mask, fps)
            if each.clarity:
                staged = _detailed_within_mask(name, each, staged, size, fps)
            if each.bloom:
                staged = _bloomed(name, each.bloom, staged, mask, size, fps)
            if each.amount is not None:
                how_much = shown_mask(each.amount, "", size, fps)
                staged = (
                    f"split[{name}p][{name}q];"
                    f"[{name}q]{staged or 'null'}[{name}s];"
                    f"{how_much},{GRAY_TO_RGB16}[{name}t];"
                    f"[{name}p][{name}s][{name}t]maskedmerge,settb=1/{fps}"
                )
            text += f"{staged or 'null'},"
        return text + self.then


def clip_places(
    read_from: Seconds,
    playback: Playback,
    span: tuple[int, int],
    fps: float,
    rate: float,
) -> list[float]:
    first, frames = span
    if playback.freeze:
        return [picture_frame(0, read_from, rate, fps)]
    ends = timing.played_at_frame_ends(
        playback.speed, first, max(1, frames), fps, playback.reverse
    )
    if playback.makes_pictures:
        return [place_due(read_from + start, rate) for start in ends[:-1]]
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

    def at(self, place: float) -> Gray:
        width, height = self.size
        found = np.ones((height, width), np.float32)
        if shape := self.shape:
            points = np.array(shape.points) * self.size
            if self.track:
                points = shape_follow.moved(points, self.track.matrix(place))
            found *= _polygon(points, self.size, shape.soft * height / SIGMAS_PER_EDGE)
        if (thing := self.object) and self.cut_out:
            matte = self.cut_out.matte_at(place)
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
    filmed: Filmed, shape: Shape, frames: Sequence[float] = ()
) -> shape_follow.Track | None:
    if shape.follow == "none" or filmed.file.kind == "photo":
        return None
    at = filmed.frame(shape.at)
    end = filmed.in_ if filmed.freeze else filmed.out
    wanted = [
        at,
        filmed.frame(filmed.in_ - FOLLOW_MARGIN),
        filmed.frame(end + FOLLOW_MARGIN),
        *map(floor, frames),
        *map(ceil, frames),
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
        photo_too=True,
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
    frames: list[float],
    fps: float,
) -> Path:
    window = window_of(filmed, shape, thing, frames, fps)
    made = short_fingerprint([*window.made_from, frames, fps], 24)
    output = filmed.folder.state / "cache/effects/zones" / f"{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    loaded = window.load()
    encode_frames(_drawn(loaded, frames), loaded.size, fps, output)
    return output


class Windowing(NamedTuple):
    made_from: list[object]
    load: Callable[[], Window]


def window_of(
    filmed: Filmed,
    shape: Shape | None,
    thing: SoftObject | None,
    frames: list[float],
    fps: float,
) -> Windowing:
    track = following(filmed, shape, frames) if shape else None
    cut_out = cut_out_of_shot(filmed, thing, fps) if thing else None
    proxy = ready_proxy(filmed.folder, filmed.file)
    size = filmed.size
    if thing and filmed.file.kind == "photo":
        assert filmed.file.video
        # A photo is graded at its full size. On the edge of a disc in a 2400 px photo, a
        # mask at the size of a video's cut-outs blurred 6 px across, and this one 4 px.
        size = fit(filmed.file.video.width, filmed.file.video.height, ALONG_EDGE)
    made_from: list[object] = [
        ZONES_VERSION,
        ALONG_VERSION,
        shape.model_dump(mode="json") if shape else None,
        track.model_dump(mode="json") if track else None,
        thing.model_dump(mode="json") if thing else None,
        cut_out_hash(cut_out) if cut_out else None,
        proxy.name,
        proxy.stat().st_size,
        size,
    ]

    def load() -> Window:
        saved = None
        if cut_out:
            assert filmed.file.video
            saved = load_along_the_picture(cut_out, proxy, filmed.file.video)
        return Window(shape, thing, size, track, saved)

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


def _drawn(window: Window, frames: list[float]) -> Iterator[bytes]:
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
    ungraded = {} if zone.invert else CHANGES_NOTHING
    return zone.model_copy(update=everywhere | ungraded)


def with_amounts(
    folder: Folder, stage: Stage, amounts: Sequence[float], fps: float
) -> Stage | None:
    if not any(amounts):
        return None
    if min(amounts) >= 1:
        return stage
    cache = folder.state / "cache/effects/zones"
    return stage._replace(amount=amount_video(cache, amounts, fps))


def stages(
    filmed: Filmed,
    zones: Sequence[Zone],
    frames: list[float],
    fps: float,
    mask_of_last: bool = False,
    shown_by: Sequence[Sequence[float]] | None = None,
    read_before: int = 0,
) -> tuple[Stage, ...]:
    cache = filmed.folder.state / "cache/grades"
    found = []
    for number, zone in enumerate(zones, 1):
        show_mask = mask_of_last and number == len(zones)
        amounts = [1.0]
        if not show_mask:
            shown = frames[read_before:]
            amounts = [zone.amount_at(frame / filmed.rate) for frame in shown]
        if shown_by:
            making = shown_by[number - 1]
            amounts = np.multiply(amounts[: len(making)], making).tolist()
        if not any(amounts):
            continue
        mask = (
            window_video(filmed, zone.shape, zone.object, frames, fps)
            if zone.windowed
            else None
        )
        drawn = stage(cache, zone, mask, show_mask)
        if staged := with_amounts(filmed.folder, drawn, amounts, fps):
            found.append(staged)
    return tuple(found)


def lost_share(filmed: Filmed, zone: Zone) -> float | None:
    track = following(filmed, zone.shape) if zone.shape else None
    if not track:
        return None
    return track.lost_share(lambda frame: zone.amount_at(frame / filmed.rate) > 0)
