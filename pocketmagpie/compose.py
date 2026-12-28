import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import colour, inset_canvas, mattes, moves, shadows, steady, timing
from pocketmagpie.cutouts import HALF, cut_out_size
from pocketmagpie.effects.base import (
    FINE_TIME_BASE,
    Blend,
    Mask,
    blended,
    drawn_matte,
    enabled_on,
    finished_matte,
    flat_colour,
    held_cell_frames,
    looped_still,
    matte_frames,
)
from pocketmagpie.effects.blur import sends_and_blur
from pocketmagpie.effects.gate import MASK_VERSION, Window, gate_mask
from pocketmagpie.effects.halftone import print_filters
from pocketmagpie.framing import Box, Crop, Mode, fits_whole, view
from pocketmagpie.inset_zoom import READY_TO_PAD, Zoom, zoomed_onto_the_frame
from pocketmagpie.insets import (
    OPACITY,
    POSITION,
    ROUNDING_NOISE,
    SCALE,
    Ground,
    Inset,
    Outline,
)
from pocketmagpie.keys import UNIT, Key, expression, on_frames, sendcmd_script
from pocketmagpie.layers import cached_layer, ground
from pocketmagpie.layers.noise import noise_table
from pocketmagpie.mattes.subject import (
    Piece,
    cut_out_places,
    dilated,
    load_each_once,
    saved_paths,
    shown_on,
)
from pocketmagpie.project import BEHIND_BLUR, Framing, Look
from pocketmagpie.proxies import proxy_size, reads_original
from pocketmagpie.scan import File
from pocketmagpie.state import Folder, Seconds, frame_at
from pocketmagpie.steady import Held, Stabilising
from pocketmagpie.timing import FollowPath, Playback, Speed
from pocketmagpie.transitions.base import CutOutOnFrame, Source
from pocketmagpie.transitions.base import Window as ReelWindow
from pocketmagpie.zones import Zoned, shown_mask

OUT = "zscale=m=709:r=limited,setsar=1,format=yuv420p"
# Effects work on RGB, with `t` as the time in the reel. Without `zscale`, the change to
# 8 bits makes the picture a level darker.
RGB = f"{colour.SAME_LEVELS_IN_RGB},format=gbrp"
# In RGB, so the middle is rounded down to even, as in the chroma of `yuv420p`.
EVEN_MIDDLE = "'trunc((ow-iw)/4)*2':'trunc((oh-ih)/4)*2'"
EVEN_MIDDLE_OVER = "'trunc((W-w)/4)*2':'trunc((H-h)/4)*2'"
# A clip can end a frame early, and then its last frame stays.
HOLD_LAST = "tpad=stop=-1:stop_mode=clone"
# A jump to the exact time of a frame can start after it.
FRAMES_JUMPED_EARLY = 0.25
# `reverse` holds every frame it is given in memory, so a reversed shot is given in
# pieces of a few frames.
BACKWARDS = "reverse,setpts=PTS-STARTPTS"
BLUR_REDUCTION = 4
STILL_MATTE = "gate"
SNAPS_IN_A_PIXEL = 256
PAD_SPARE_PIXELS = 2
# minterpolate compares blocks of 16 pixels and looks 32 pixels away for them.
BLOCK_PIXELS = 16
MARGIN_PIXELS = 64
# minterpolate refuses a picture with a side under this.
SMALLEST_SIDE_TO_MAKE = 32
SCALE_STEPS = 8
# Steadying enlarges the picture and moves it by parts of a pixel. On two real 4K clips in a
# Full HD reel, 3/4 of their size kept 92 to 100% of the sharpness, and half of it 73 to 91%.
SPARE_SIZE_TO_STEADY = 1.4
NEARLY_THE_WHOLE_PICTURE = 0.9
FRAME_AREAS_WORTH_ZOOMING = 2
# Chosen on a giraffe clip 1280 high, against the pale rim that soft edge pixels keep from
# the old background.
SPREAD_BLUR_OF_HEIGHT = 3 / 1280
SOLID_ABOVE = 250
SPREAD_WEIGHT_GAIN = 32
# Chosen on a kangaroo from sunny grass, 640 high as a cut-out and 2400 in the reel: with
# less reach a yellow and green rim stays, and with less room the fur's rim turns pink.
RIM_PIXEL_OF_HEIGHT = 4 / 1920
RIM_REACH_IN_ITS_PIXELS = 3
RIM_BLUR_IN_ITS_PIXELS = 3.5
RIM_COLOUR_ROOM = 4
LEAST_COLOUR_DIFFERENCE = 5


class CarryingShot(NamedTuple):
    number: int
    seen: range


class Layer(NamedTuple):
    inset: Inset
    file: File
    first: int
    stop: int
    playback: Playback
    stabilising: Stabilising | None = None
    number: int = 0
    carried_by: CarryingShot | None = None
    between: timing.PicturesBetween | None = None

    @property
    def shot(self) -> int | None:
        return self.carried_by.number if self.carried_by else None


class Placed(NamedTuple):
    layer: Layer
    first: int
    stop: int


@dataclass(frozen=True)
class Scene:
    folder: Folder
    format: str
    frame: tuple[int, int]
    fps: float
    look: Look
    final: bool
    grade: colour.Grade
    mode: Mode
    framing: Framing
    over: Sequence[Placed] = ()
    painted: Callable[[Layer, str, tuple[int, int]], Path] | None = None
    measured: Callable[[Placed], None] | None = None
    inset_layers: Sequence[Layer] = ()


def placed(layers: Sequence[Layer], first: int, frames: int) -> list[Placed]:
    found = []
    for layer in layers:
        low, high = max(layer.first, first), min(layer.stop, first + frames)
        if layer.carried_by:
            low = max(low, layer.carried_by.seen.start)
            high = min(high, layer.carried_by.seen.stop)
        if low < high:
            found.append(Placed(layer, low, high))
    return sorted(found, key=lambda on: on.layer.carried_by is None)


def averaged(
    playback: Playback, span: tuple[int, int], fps: float, run_up: int = 0
) -> str:
    mean = playback.mean
    if not mean or playback.between_starts_at is not None:
        return ""
    if playback.freeze:
        return mean.filters(0)
    first, frames = span[0] - run_up, span[1] + run_up
    return mean.filters(
        timing.seek(playback.speed, first, frames, fps, playback.reverse, mean.footage)
    )


def played(
    playback: Playback,
    span: tuple[int, int],
    fps: float,
    run_up: int = 0,
    picture_size: tuple[int, int] | None = None,
) -> str:
    if playback.freeze:
        return frozen(fps)
    if playback.between_starts_at is not None:
        return timing.on_reel_frames("PTS", fps, making=False)
    first, frames = span[0] - run_up, span[1] + run_up
    retime = timing.on_reel_frames(
        timing.retime(playback.speed, first, frames, fps, playback.reverse),
        fps,
        making=playback.making_run_up > 0,
        picture_size=picture_size,
    )
    if run_up:
        retime += f"trim=start_frame={run_up},setpts=PTS-STARTPTS,"
    if not playback.reverse:
        return retime
    return f"{retime}{HOLD_LAST},trim=end_frame={span[1]},"


def seek(
    playback: Playback,
    span: tuple[int, int],
    fps: float,
    footage: Seconds,
    stabilising: Stabilising | None = None,
) -> Seconds:
    if playback.freeze:
        return -playback.mean.lead(0) if playback.mean else 0.0
    if playback.between_starts_at is not None:
        return max(0, span[0] - playback.between_starts_at - FRAMES_JUMPED_EARLY) / fps
    if stabilising:
        span = stabilising.span
    first, frames = span
    if not stabilising:
        first -= timing.run_up(playback, first)
    offset = timing.seek(playback.speed, first, frames, fps, playback.reverse, footage)
    return offset - playback.mean.lead(offset) if playback.mean else offset


def frozen(fps: float) -> str:
    return (
        f"{HOLD_LAST},{timing.on_reel_frames('PTS', fps, making=False)}trim=end_frame=1,"
        f"loop=loop=-1:size=1,setpts=N/({fps}*TB),"
    )


def converted(
    folder: Folder, file: File, final: bool, *, in_eight_bits: bool
) -> tuple[str, str]:
    if not reads_original(file, final):
        # Proxies are in normal colour already.
        return "", colour.FROM_709
    if in_eight_bits:
        return (
            f"{colour.to_rgb(folder, file)},{steady.EIGHT_BIT_709},",
            colour.FROM_709,
        )
    return "", colour.to_rgb(folder, file)


def stabilised(stabilising: Stabilising, offset: int, before: str) -> str:
    skipped = offset - stabilising.reading.first
    return (
        f"{before}{stabilising.transform()},"
        f"trim=start_frame={skipped},setpts=PTS-STARTPTS,"
    )


def behind_for(crop: Crop | None, mode: Mode, framing: Framing) -> str:
    if not fits_whole(crop, mode):
        return "black"
    return (crop and crop.behind) or framing.behind


class Surround(NamedTuple):
    behind: str = "black"
    blur: float = BEHIND_BLUR
    scale: float = 1
    round: float = 0
    soft: float = 0

    @property
    def edged(self) -> bool:
        return self.round > 0 or self.soft > 0

    def room(self, size: tuple[int, int]) -> tuple[float, float]:
        return size[0] * self.scale, size[1] * self.scale


PLAIN = Surround()


def box_surround(crop: Crop | None, mode: Mode, framing: Framing) -> Surround:
    return Surround(behind_for(crop, mode, framing), framing.behind_blur)


def surround_for(crop: Crop | None, mode: Mode, framing: Framing) -> Surround:
    around = box_surround(crop, mode, framing)
    if not fits_whole(crop, mode):
        return around
    return around._replace(
        scale=framing.fit_scale, round=framing.fit_round, soft=framing.fit_soft
    )


def corner_mask(
    surround: Surround,
    picture: Sequence[int],
    frame_height: int,
    fps: float,
    state: Path,
) -> str:
    if not surround.edged:
        return ""
    width, height = picture
    shorter = min(width, height)
    soft_edge = max(1.0, min(surround.soft * frame_height, shorter / 2))
    inwards = soft_edge / 2 if surround.soft else 0.0
    corner = surround.round * (shorter - 2 * inwards) / 2
    window = Window(
        inwards,
        inwards,
        width - inwards,
        height - inwards,
        corner,
        soft_edge,
        opacity=1,
    )
    made = cached_layer(
        "fit-corners",
        [window, (width, height), fps, MASK_VERSION],
        [(255 - gate_mask(window, (width, height))).tobytes()],
        (width, height),
        fps,
        state / "cache/effects",
    )
    return f"{colour.movie_filter(made)},{looped_still(fps)},format=gray"


def _cut_to(mask: str, label: str) -> str:
    if not mask:
        return "null"
    return (
        f"null[{label}whole];{mask}[{label}corners];"
        f"[{label}whole][{label}corners]alphamerge=shortest=1"
    )


def _blurred_copy(size: tuple[int, int], blur: float) -> str:
    width, height = size
    small = [max(2, edge // (BLUR_REDUCTION * 2) * 2) for edge in size]
    sigma = max(0.1, blur * min(size) * small[0] / width)
    return (
        f"scale={small[0]}:{small[1]}:force_original_aspect_ratio=increase,"
        f"crop={small[0]}:{small[1]},gblur=sigma={sigma:.3f},scale={width}:{height}"
    )


def _over(picture: str, backdrop: str, label: str, overlay_format: str) -> str:
    return (
        f"split[{label}fg][{label}bg];[{label}fg]{picture}[{label}front];"
        f"[{label}bg]{backdrop}[{label}bb];"
        f"[{label}bb][{label}front]overlay={EVEN_MIDDLE_OVER}:format={overlay_format}"
    )


def _pad(size: tuple[int, int], behind: str, at: str) -> str:
    padded = f"pad={size[0]}:{size[1]}:{at}"
    return padded if behind == "black" else f"{padded}:color=0x{behind[1:]}"


# Before the colours are changed to 8-bit RGB, pictures are 32-bit float RGB, which
# overlay can't take.
def fitted(
    size: tuple[int, int],
    surround: Surround,
    at: str = EVEN_MIDDLE,
    label: str = "",
    mask: str = "",
) -> str:
    behind = surround.behind
    if behind != "blur" and not mask:
        return f"{_pad(size, behind, at)},{HOLD_LAST}"
    if behind == "blur":
        backdrop = _blurred_copy(size, surround.blur)
    else:
        backdrop = f"scale={size[0]}:{size[1]},{flat_colour(behind)}"
    picture = _cut_to(mask, label)
    return f"{RGB},{_over(picture, backdrop, label, 'gbrp')},{HOLD_LAST}"


# The picture goes through `OUT` as it does with black behind, and only the backdrop
# is made on the side, so that the picture is the same whatever is behind it.
def converted_and_fitted(
    size: tuple[int, int], surround: Surround, mask: str = ""
) -> str:
    if mask:
        return f"{fitted(size, surround, mask=mask)},{RGB},{OUT}"
    width, height = size
    behind = surround.behind
    if behind == "black":
        return f"{OUT},pad={width}:{height}:-1:-1,{HOLD_LAST}"
    if behind == "blur":
        backdrop = f"{RGB},{_blurred_copy(size, surround.blur)},{OUT}"
    else:
        backdrop = (
            f"scale={width}:{height},format=gbrp,{flat_colour(behind)},{RGB},{OUT}"
        )
    return f"{_over(OUT, backdrop, '', 'yuv420')},{HOLD_LAST}"


def pixels(file: File, part: Box) -> tuple[float, float]:
    assert file.video
    return file.video.width * part[2], file.video.height * part[3]


def follow_first(span: tuple[int, int], reverse: bool) -> int:
    first, frames = span
    return -(first + frames) if reverse else first


def _follow_keys(
    path: FollowPath, first: int, fps: float
) -> tuple[list[Key], list[Key]]:
    lefts, tops = (
        [
            Key.model_construct(at=point.at - first / fps, value=value)
            for point, value in zip(path, values, strict=True)
        ]
        for values in (
            [point.left for point in path],
            [point.top for point in path],
        )
    )
    return lefts, tops


def follow_corner(path: FollowPath, first: int, fps: float) -> tuple[str, str]:
    lefts, tops = _follow_keys(path, first, fps)
    return (
        f"iw*({expression(lefts, fps, UNIT)})",
        f"ih*({expression(tops, fps, UNIT)})",
    )


def _corner_on_frames(
    part: Box, playback: Playback, span: tuple[int, int], fps: float
) -> list[tuple[float, float]]:
    left, top, across, down = part
    frames = span[1]
    if not playback.follow:
        return [(left, top)] * frames
    first = follow_first(span, playback.reverse)
    lefts, tops = (
        on_frames(keys, fps, UNIT) for keys in _follow_keys(playback.follow, first, fps)
    )
    return [
        (_within(lefts(n), 0, 1 - across), _within(tops(n), 0, 1 - down))
        for n in range(frames)
    ]


def _within(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _seen_of_the_picture(
    part: Box,
    playback: Playback,
    span: tuple[int, int],
    fps: float,
    crop: tuple[float, float],
    working: Sequence[int],
    shot_moves: Sequence[moves.Use],
) -> moves.Extent:
    across, down = part[2], part[3]
    first, frames = span
    corners = _corner_on_frames(part, playback, span, fps)
    inside = [moves.Extent(0, 0, 1, 1)] * frames
    if shot_moves:
        wide, high = working
        inside = moves.seen(
            shot_moves, crop, (wide, high), fps, range(first, first + frames)
        )
    lefts, tops, rights, bottoms = [], [], [], []
    for (left, top), shows in zip(corners, inside, strict=True):
        lefts.append(left + across * _within(shows.left, 0, 1))
        tops.append(top + down * _within(shows.top, 0, 1))
        rights.append(left + across * _within(shows.right, 0, 1))
        bottoms.append(top + down * _within(shows.bottom, 0, 1))
    return moves.Extent(min(lefts), min(tops), max(rights), max(bottoms))


class Trim(NamedTuple):
    size: tuple[int, int]
    cut: str = ""
    shrink: str = ""
    put_back: str = ""


def _can_be_made(whole: tuple[int, int], eighths: int) -> bool:
    return (
        all(edge * eighths % (2 * SCALE_STEPS) == 0 for edge in whole)
        and min(whole) * eighths >= SMALLEST_SIDE_TO_MAKE * SCALE_STEPS
        and eighths <= math.ceil(SCALE_STEPS / timing.times_too_large_to_make(whole))
    )


def size_to_steady(
    whole: tuple[int, int],
    crop: tuple[float, float],
    inner: list[int],
    shot_moves: Sequence[moves.Use],
    fps: float,
) -> tuple[int, int]:
    working = moves.stage(shot_moves, crop, inner, fps, 0)[0] if shot_moves else inner
    needed = max(wanted / has for wanted, has in zip(working, crop, strict=True))
    eighths = _eighths_to_make(whole, needed * SPARE_SIZE_TO_STEADY) or SCALE_STEPS
    wide, high = (edge * eighths // SCALE_STEPS for edge in whole)
    return wide, high


def _eighths_to_make(whole: tuple[int, int], needed: float) -> int | None:
    possible = [n for n in range(1, SCALE_STEPS + 1) if _can_be_made(whole, n)]
    enough = needed * SCALE_STEPS - ROUNDING_NOISE
    return next((n for n in possible if n >= enough), max(possible, default=None))


def _cut_on_blocks(low: float, high: float, whole: int, eighths: int) -> range:
    # Cut here, a block of the made picture starts on the same pixel of the clip in
    # every piece of a shot.
    step = BLOCK_PIXELS * SCALE_STEPS // math.gcd(SCALE_STEPS, eighths)
    margin = MARGIN_PIXELS * SCALE_STEPS / eighths
    start = max(0, math.floor((low * whole - margin) / step) * step)
    stop = min(whole, math.ceil((high * whole + margin) / step) * step)
    return range(start, stop)


def _trim(whole: tuple[int, int], seen: moves.Extent, needed: float) -> Trim:
    eighths = _eighths_to_make(whole, needed)
    if eighths is None:
        return Trim(whole)
    across = _cut_on_blocks(seen.left, seen.right, whole[0], eighths)
    down = _cut_on_blocks(seen.top, seen.bottom, whole[1], eighths)
    kept = len(across) * len(down) / math.prod(whole)
    nearly_all = eighths == SCALE_STEPS and kept >= NEARLY_THE_WHOLE_PICTURE
    if nearly_all:
        return Trim(whole)

    def made(pixels: int) -> int:
        return pixels * eighths // SCALE_STEPS

    size = made(len(across)), made(len(down))
    shrink = (
        f"scale={size[0]}:{size[1]}:flags=lanczos," if eighths < SCALE_STEPS else ""
    )
    return Trim(
        size,
        # Pixels that are not square make the stored picture narrower or wider than
        # the size on record, which the numbers here count in.
        f"scale={whole[0]}:{whole[1]},"
        f"crop={len(across)}:{len(down)}:{across.start}:{down.start},",
        shrink,
        f"pad={made(whole[0])}:{made(whole[1])}:"
        f"{made(across.start)}:{made(down.start)},",
    )


def _trimmed_to_what_is_seen(
    file: File,
    part: Box,
    whole: tuple[int, int],
    working: Sequence[int],
    playback: Playback,
    span: tuple[int, int],
    fps: float,
    shot_moves: Sequence[moves.Use],
) -> Trim:
    crop = whole[0] * part[2], whole[1] * part[3]
    needed = max(wanted / has for wanted, has in zip(working, crop, strict=True))
    if playback.follow:
        # The crop moves by whole pixels, which are coarser in a shrunk picture.
        if timing.times_too_large_to_make(whole) > 1:
            return Trim(whole)
        needed = 1
    seen = _seen_of_the_picture(
        part, playback, span, fps, pixels(file, part), working, shot_moves
    )
    return _trim(whole, seen, needed)


def source_size(folder: Folder, file: File, original: bool) -> tuple[int, int]:
    assert file.video
    if original:
        return file.video.width, file.video.height
    return proxy_size(folder, file)


class Still(NamedTuple):
    rgb: Path
    chroma_step: tuple[int, int]

    def played(self, frames: int, fps: float) -> str:
        # In microseconds, the frames would miss those of a zone's mask in maskedmerge.
        frame_counted = f"loop=loop=-1:size=1,settb=1/{fps},setpts=N"
        return (
            f"{colour.movie_filter(self.rgb)},{frame_counted},trim=end_frame={frames},"
        )

    def crop(self, across: str, down: str, x: str, y: str) -> str:
        # crop moves to whole chroma samples in YUV, but to any pixel in RGB.
        wide, high = self.chroma_step
        parts = [
            f"'trunc(round({part})/{step})*{step}'"
            for part, step in [(across, wide), (down, high), (x, wide), (y, high)]
        ]
        return f"crop={':'.join(parts)},"


class Geometry(NamedTuple):
    cropping: str
    mask_cropping: str
    working: Sequence[int]
    moving: str
    inner: list[int]


# In a draft, a zoom from 4 to 1 of a 720p copy came out at least 51 dB the same at twice
# the copy's size as at four times, for a quarter of the work. A copy has no more detail.
MOST_ENLARGED_TO_MOVE = 2


def _pixels_worth_drawing(
    in_the_original: tuple[float, float], read_wide: float, shown_wide: int
) -> tuple[float, float]:
    wide, high = in_the_original
    share = min(1, max(read_wide * MOST_ENLARGED_TO_MOVE, shown_wide) / wide)
    return wide * share, high * share


def geometry(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[float, float],
    fps: float,
    final: bool,
    playback: Playback,
    span: tuple[int, int],
    shot_moves: Sequence[moves.Use],
    stabilising: Stabilising | None,
    plate: Still | None = None,
) -> Geometry:
    first = span[0]
    left, top, across, down = part
    assert file.video
    inner = inner_size(file, part, size)
    x, y = f"iw*{left:.6f}", f"ih*{top:.6f}"
    corner = f"{x}:{y}"
    if playback.follow:
        x, y = follow_corner(playback.follow, follow_first(span, playback.reverse), fps)
        corner = f"'{x}':'{y}'"
    wide, high = f"iw*{across:.6f}", f"ih*{down:.6f}"
    cropping = f"crop={wide}:{high}:{corner},"
    mask_cropping = cropping
    if plate:
        cropping = plate.crop(wide, high, x, y)
    if stabilising:
        whole = stabilising.picture_size
        scaled = f"scale={whole[0]}:{whole[1]}:flags=bilinear,"
        mask_cropping = stabilised(stabilising, first, scaled) + cropping
    working, moving = tuple(inner), ""
    if shot_moves:
        crop = pixels(file, part)
        if not final and file.kind == "video":
            size_read = (
                stabilising.picture_size if stabilising else proxy_size(folder, file)
            )
            crop = _pixels_worth_drawing(crop, size_read[0] * across, inner[0])
        working, moving = moves.stage(shot_moves, crop, inner, fps, first)
    return Geometry(cropping, mask_cropping, working, moving, inner)


def mask_over_shot(
    mask: Path,
    placed_as: Geometry,
    size: tuple[int, int],
    fps: float,
    frames: int,
    reverse: bool,
    bars_too: bool = False,
    corners: str = "",
) -> str:
    filters = shown_mask(mask, placed_as.mask_cropping, placed_as.working, fps)
    filters += f",{READY_TO_PAD},{HOLD_LAST},trim=end_frame={frames}"
    if reverse:
        filters += f",{BACKWARDS}"
    if placed_as.moving:
        wide, high = placed_as.inner
        filters += f",{placed_as.moving},scale={wide}:{high}:flags=bilinear"
    if bars_too and corners:
        not_all_picture = "lut=c0='if(lt(val,254),255,0)'"
        filters += (
            f",format=gray[on_picture];{corners},{not_all_picture}[round_picture];"
            f"[on_picture][round_picture]blend=all_mode=lighten:shortest=1,{READY_TO_PAD}"
        )
    bars = "#ffffff" if bars_too else "black"
    return f"{filters},{_pad(size, bars, EVEN_MIDDLE)},format=gray"


def out_of_focus(
    soft: float | list[Key],
    picture: Sequence[int],
    frame_height: int,
    fps: float,
    span: tuple[int, int],
    instance: str,
) -> str:
    if not soft:
        return ""
    first, frames = span
    if isinstance(soft, list):
        soft = [key.model_copy(update={"at": key.at - first / fps}) for key in soft]
    sharpest = min(timing.values(soft)) * frame_height
    small = shadows.reduced(picture, sharpest)
    sent, blurred = sends_and_blur(
        f"gblur@soft{instance}",
        ["sigma", "sigmaV"],
        soft,
        frame_height * small[0] / picture[0],
        fps,
        range(frames),
    )
    if small == list(picture):
        return f"{sent}{blurred},"

    def resized(to: Sequence[int]) -> str:
        return f"zscale=w={to[0]}:h={to[1]}:filter=bilinear"

    return f"{resized(small)},{sent}{blurred},{resized(picture)},"


def prepare(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[float, float],
    fps: float,
    look: Look,
    final: bool,
    playback: Playback,
    span: tuple[int, int],
    gamma: colour.Gamma | None,
    shot_moves: Sequence[moves.Use] = (),
    *,
    grading: str,
    stabilising: Stabilising | None = None,
    zoned: Zoned | None = None,
    plate: Still | None = None,
    whole_picture: bool = False,
) -> tuple[str, list[int]]:
    first = span[0]
    shown = geometry(
        folder,
        file,
        part,
        size,
        fps,
        final,
        playback,
        span,
        shot_moves,
        stabilising,
        plate,
    )
    working, inner = shown.working, shown.inner
    if plate:
        mean, timed = "", plate.played(span[1], fps)
        prepared, convert = "", f"{colour.SAME_LEVELS_IN_RGB},format=gbrpf32le"
    else:
        making = playback.making_run_up > 0
        prepared, convert = converted(
            folder, file, final, in_eight_bits=making or stabilising is not None
        )
        if stabilising and stabilising.made_once:
            making, prepared = False, ""
        picture_size = source_size(folder, file, reads_original(file, final))
        trim = Trim(picture_size)
        if making and not stabilising and not whole_picture:
            zones_may_blur_what_was_left_out = zoned is not None
            moves_shown = () if zones_may_blur_what_was_left_out else shot_moves
            trim = _trimmed_to_what_is_seen(
                file, part, picture_size, working, playback, span, fps, moves_shown
            )
        if stabilising:
            mean, timed = stabilising.mean_filters, stabilising.timed()
        else:
            run_up = timing.run_up(playback, first)
            mean = averaged(playback, span, fps, run_up)
            timed = played(playback, span, fps, run_up, trim.size)
        if making:
            timed, prepared = f"{trim.cut}{prepared}{trim.shrink}{timed}", ""
            timed += trim.put_back
    if stabilising and not plate:
        timed += stabilised(stabilising, first, prepared)
    filters = f"{mean}{timed}{shown.cropping}"
    filters += f"zscale=w={working[0]}:h={working[1]}:filter=lanczos,{convert},"
    if gamma:
        filters += colour.curves(gamma)
    filters += grading
    if zoned:
        filters += zoned.filters(shown.mask_cropping, working, fps)
    if look.preset and look.strength:
        lut = colour.lut_filter(colour.look_path(look.preset))
        filters += (
            f"split[plain][l];[l]{lut}[look];"
            f"[look][plain]blend=all_mode=normal:all_opacity={look.strength},"
        )
    if playback.reverse:
        filters += f"{BACKWARDS},"
    if shown.moving:
        filters += (
            f"{RGB},{shown.moving},zscale=w={inner[0]}:h={inner[1]}:filter=lanczos,"
        )
    return filters, inner


def inner_size(file: File, part: Box, size: tuple[float, float]) -> list[int]:
    wide, high = pixels(file, part)
    scale = min(size[0] / wide, size[1] / high)
    # A crop has the shape of the video. A whole picture may need bars.
    return [max(1, round(edge * scale / 2)) * 2 for edge in (wide, high)]


def even_up(edge: float) -> int:
    return max(2, math.ceil(edge / 2 - ROUNDING_NOISE) * 2)


def box_pixels(inset: Inset, frame: tuple[int, int], scale: float) -> tuple[int, int]:
    width, height = frame
    return (
        even_up(width * inset.box.width * scale),
        even_up(height * inset.box.height * scale),
    )


def _scaled_edge(base: float, scale: list[Key], fps: float, time: str) -> str:
    return f"max(2,trunc({base}*({expression(scale, fps, SCALE, variable=time)})/2)*2)"


def _scaled_edge_on_frame(base: float, scale: float) -> int:
    return max(2, math.trunc(base * scale / 2) * 2)


def _resized(
    on: Placed,
    scene: Scene,
    offset: float,
    name: str,
    drawn: tuple[int, int],
    base: tuple[float, float] | None = None,
) -> str:
    box = on.layer.inset.box
    if not isinstance(box.scale, list):
        return ""
    base = base or box_pixels(on.layer.inset, scene.frame, 1)
    time = f"(t+{offset:.6f})"
    wide, high = (_scaled_edge(edge, box.scale, scene.fps, time) for edge in base)
    if box.enlarged_when_shown() <= 1:
        return f",scale=w='{wide}':h='{high}':eval=frame"
    frames = range(on.first, _last_frame_made(on, scene) + 1)
    seen = _seen_around_the_middle(on, scene, base, drawn, frames)
    cuts = [each.cut for each in seen]
    target = f"crop@{name}_seen"
    script = sendcmd_script(
        range(len(cuts)),
        scene.fps,
        target,
        lambda number: dict(zip(("w", "h"), map(str, cuts[number]), strict=True)),
    )
    wide, high = (
        f"max(2,round({edge}*i{side}/{whole}/2)*2)"
        for edge, side, whole in zip((wide, high), "wh", drawn, strict=True)
    )
    return (
        f",sendcmd=c='{script}',{target}={cuts[0][0]}:{cuts[0][1]},"
        f"scale=w='{wide}':h='{high}':eval=frame"
    )


class Seen(NamedTuple):
    cut: tuple[int, int]
    shown: tuple[int, int]


def _seen_around_the_middle(
    on: Placed,
    scene: Scene,
    base: tuple[float, float],
    drawn: tuple[int, int],
    frames: range,
) -> list[Seen]:
    scale_on = on_frames(on.layer.inset.box.scale, scene.fps, SCALE)
    reach_on = _canvas(on, scene).reach

    def seen(frame: int) -> Seen:
        cut, shown = [], []
        for edge, whole, reach in zip(base, drawn, reach_on(frame), strict=True):
            enlarged = _scaled_edge_on_frame(edge, scale_on(frame))
            kept = min(whole, even_up(2 * reach * whole / enlarged))
            cut.append(kept)
            shown.append(max(2, round(enlarged * kept / whole / 2) * 2))
        return Seen((cut[0], cut[1]), (shown[0], shown[1]))

    return [seen(frame) for frame in frames]


def _canvas(on: Placed, scene: Scene) -> inset_canvas.Canvas:
    box = on.layer.inset.box
    frames = range(on.layer.first, on.layer.stop)
    smear: list[inset_canvas.Deviations] = [(0, 0)] * len(frames)
    if box.motion_blur or box.soft:
        smear = inset_canvas.deviations(box, frames, scene.fps, scene.frame)
    return inset_canvas.Canvas(box, smear, frames.start, scene.fps, scene.frame)


# overlay's enable only hides the inset after `to`. Its chain runs on, so its scale filter
# also gets later frames, which hold the keys' values at `to`.
def _last_frame_made(on: Placed, scene: Scene) -> int:
    return frame_at(on.layer.inset.to, scene.fps)


def _largest_picture(
    on: Placed,
    scene: Scene,
    base: tuple[float, float],
    drawn: tuple[int, int],
) -> tuple[int, int]:
    scale = on.layer.inset.box.scale
    if not isinstance(scale, list):
        return drawn
    scale_on = on_frames(scale, scene.fps, SCALE)
    through_to = range(on.layer.first, _last_frame_made(on, scene) + 1)
    if on.layer.inset.box.enlarged_when_shown() > 1:
        seen = _seen_around_the_middle(on, scene, base, drawn, through_to)
        return max(each.shown[0] for each in seen), max(each.shown[1] for each in seen)
    largest = max(map(scale_on, through_to))
    wide, high = (even_up(edge * largest) for edge in base)
    return wide, high


# Drawn as large as it is shown, a cut-out shown four times larger took 5 GB in a draft.
def _zooms_after_the_crop(inset: Inset, frame: tuple[int, int]) -> bool:
    drawn = box_pixels(inset, frame, inset.box.drawn_scale())
    drawn_for_its_own_size = (
        (inset.matte and not _cut_from_the_drawn_picture(inset.matte))
        or inset.within
        or inset.window
        or inset.shadow
        or inset.outline
        or inset.print
        or inset.paint
        or inset.box.soft
        or inset.matte_over == "frame"
    )
    return (
        math.prod(drawn) > FRAME_AREAS_WORTH_ZOOMING * math.prod(frame)
        and not drawn_for_its_own_size
    )


def _cut_from_the_drawn_picture(matte: Mask) -> bool:
    return mattes.cut_from_the_inset(matte.matte) and not matte.cells


def _drawn_size(inset: Inset, file: File, scene: Scene) -> tuple[int, int]:
    largest = inset.box.drawn_scale()
    if not _zooms_after_the_crop(inset, scene.frame):
        return box_pixels(inset, scene.frame, largest)
    unscaled = box_pixels(inset, scene.frame, 1)
    crop = inset.crops.get(scene.format)
    part = _framing(inset, file, scene, crop, unscaled).part
    clip = source_size(scene.folder, file, reads_original(file, scene.final))
    scale_of_the_clip = max(
        whole * share / edge
        for whole, share, edge in zip(clip, part[2:], unscaled, strict=True)
    )
    return box_pixels(inset, scene.frame, min(largest, max(1, scale_of_the_clip)))


def _zoomed(on: Placed, scene: Scene, drawn: tuple[int, int], number: int) -> str:
    canvas = _canvas(on, scene)
    inset, shown = on.layer.inset, range(on.first, on.stop)
    zoom = Zoom(
        inset.box,
        box_pixels(inset, scene.frame, 1),
        drawn,
        scene.frame,
        canvas.room,
        shown,
        scene.fps,
    )
    blurred = canvas.blurred(shown, f"motion_inset{number}")
    if blurred:
        blurred = f",premultiply=inplace=1{blurred},unpremultiply=inplace=1"
    faded = _translucent(on, scene, f"inset{number}")
    return f"{zoomed_onto_the_frame(zoom, f'inset{number}_zoom')}{blurred}{faded}"


def _drawn_frame_height(inset: Inset, scene: Scene) -> int:
    return round(scene.frame[1] / inset.box.enlarged_when_shown())


def _shadow_cast(inset: Inset, frame_height: int) -> shadows.Cast:
    assert inset.shadow
    return shadows.cast(inset.shadow, frame_height, inset.box.drawn_scale())


def _shadow_chain(
    on: Placed,
    scene: Scene,
    number: int,
    shot_first: int,
    outline: str,
    size: tuple[int, int],
    bare: str,
) -> str:
    inset = on.layer.inset
    assert inset.shadow
    label = f"shadow{number}"
    shape = _shadow_cast(inset, scene.frame[1])
    still = (
        not inset.shadow.ground
        and not inset.paint
        and not _slides_under_its_matte(inset)
        and all(mask.matte == STILL_MATTE for mask in inset.mattes)
    )
    if still:
        outline += ",trim=end_frame=1"
    canvas = _canvas(on, scene)
    loose = isinstance(inset.box.scale, list) or canvas.needed
    if inset.shadow.ground:
        laid = _laid_on_the_ground(on, scene, inset.shadow.ground, bare, shape, size)
        shape = shadows.Cast(shape.sigma, 0, 0, laid.margins)
        timed_alike = _counted_in_fine_time(scene.fps)
        chain = shadows.alpha_on_the_ground(
            f"{outline},{timed_alike}",
            f"{colour.movie_filter(laid.movie)},{timed_alike}",
            inset.shadow,
            shape,
            size,
            label,
            loose,
        )
    else:
        chain = shadows.alpha(outline, inset.shadow, shape, size, label, loose)
    if still:
        chain += f",{shadows.held(scene.fps, on.stop - on.first)}"
    offset = on.first / scene.fps
    opacity = inset.box.opacity
    if isinstance(opacity, list):
        share = _keyed_share(opacity, scene.fps, offset)
        chain += f",{shadows.faded(share, shadows.canvas(size, shape), label)}"
    chain += f",{shadows.inked(inset.shadow, label)}"
    base = _shadow_base(inset, scene, shape, size)
    resized = _resized(on, scene, offset, label, shadows.canvas(size, shape), base)
    faded = "" if isinstance(opacity, list) else _translucent(on, scene, label)
    spread = ""
    if canvas.needed:
        picture = _largest_picture(on, scene, base, shadows.canvas(size, shape))
        spread = canvas.filters(picture, range(on.first, on.stop), f"motion_{label}")
    timed = _on_shot_time(on, scene, shot_first)
    return f"{chain}{resized}{faded}{spread},{timed}[{label}]"


def _laid_on_the_ground(
    on: Placed,
    scene: Scene,
    lies: Ground,
    bare: str,
    shape: shadows.Cast,
    size: tuple[int, int],
) -> ground.Laid:
    if on.layer.stabilising:
        assert scene.measured
        scene.measured(on)
    cache = scene.folder.state / "cache/effects"
    frames = on.stop - on.first
    room = _room_to_the_frame(on, scene, size, shape.sigma)
    return ground.layer(bare, lies, shape.sigma, size, room, frames, scene.fps, cache)


def _room_to_the_frame(
    on: Placed, scene: Scene, size: tuple[int, int], sigma: float
) -> tuple[float, float]:
    box = on.layer.inset.box
    scale = on_frames(box.scale, scene.fps, SCALE)
    reach_on = _canvas(on, scene).reach
    furthest = np.zeros(2)
    for frame in range(on.first, on.stop):
        reach = np.array(reach_on(frame))
        shown = np.array(size)
        if isinstance(box.scale, list):
            shown = np.array(box_pixels(on.layer.inset, scene.frame, 1)) * scale(frame)
        furthest = np.maximum(furthest, reach * size / shown)
    blurred = shadows.BLUR_REACH_IN_SIGMAS * sigma
    across, down = np.maximum(furthest + blurred - np.array(size) / 2, 0)
    return float(across), float(down)


def _shadow_base(
    inset: Inset, scene: Scene, shape: shadows.Cast, size: tuple[int, int]
) -> tuple[float, float]:
    wide, high = (
        base * padded / edge
        for base, padded, edge in zip(
            box_pixels(inset, scene.frame, 1),
            shadows.canvas(size, shape),
            size,
            strict=True,
        )
    )
    return wide, high


# setpts truncates to the stream time base (1/fps), which moves every inset frame one
# frame early, so the shift is made in the fine time base.
def _on_shot_time(on: Placed, scene: Scene, shot_first: int) -> str:
    return f"{FINE_TIME_BASE},setpts=PTS+{(on.first - shot_first) / scene.fps}/TB"


def _keyed_share(opacity: list[Key], fps: float, offset: float) -> str:
    return expression(opacity, fps, OPACITY, variable=f"(T+{offset:.6f})")


def _translucent(on: Placed, scene: Scene, name: str) -> str:
    opacity = on.layer.inset.box.opacity
    if isinstance(opacity, list):
        opacity_on = on_frames(opacity, scene.fps, OPACITY)
        target = f"colorchannelmixer@{name}_opacity"
        script = sendcmd_script(
            range(_last_frame_made(on, scene) + 1 - on.first),
            scene.fps,
            target,
            lambda number: {"aa": opacity_on(on.first + number)},
        )
        first = opacity_on(on.first)
        return f",format=gbrap,sendcmd=c='{script}',{target}=aa={first:.6f}"
    if opacity < 1:
        return f",format=gbrap,colorchannelmixer=aa={opacity:.6f}"
    return ""


# colorchannelmixer keeps the size of the first frame it is given, so keyed opacity goes
# before a keyed scale.
def _scaled_and_faded(
    on: Placed, scene: Scene, offset: float, name: str, drawn: tuple[int, int]
) -> str:
    resized = _resized(on, scene, offset, name, drawn)
    faded = _translucent(on, scene, name)
    if isinstance(on.layer.inset.box.opacity, list):
        return faded + resized
    return resized + faded


class Cut(NamedTuple):
    size: tuple[int, int]
    corner: tuple[int, int]


def _covers_the_frame(surround: Surround) -> bool:
    return surround.behind != "black" or surround.edged


class Through(NamedTuple):
    part: Box
    size: tuple[int, int]
    at: str
    blank: bool
    cut: Cut | None = None
    surround: Surround = PLAIN

    @property
    def behind_the_whole_frame(self) -> bool:
        return self.cut is not None and _covers_the_frame(self.surround)

    def cut_filter(self) -> str:
        if self.cut is None:
            return ""
        (wide, high), (left, top) = self.cut
        return f"crop={wide}:{high}:{left}:{top},"


class Span(NamedTuple):
    start: int
    stop: int


def _even_middle(outer: int, inner: int) -> int:
    return math.trunc((outer - inner) / 4) * 2


def shot_spans(
    file: File, shot: Box, frame: tuple[int, int], surround: Surround
) -> tuple[Span, Span]:
    inner = inner_size(file, shot, surround.room(frame))
    starts = [_even_middle(*each) for each in zip(frame, inner, strict=True)]
    return Span(starts[0], starts[0] + inner[0]), Span(starts[1], starts[1] + inner[1])


def _box_spans(inset: Inset, frame: tuple[int, int]) -> tuple[Span, Span]:
    size = box_pixels(inset, frame, inset.box.drawn_scale())
    # overlay places the box from the same 6-decimal number, so they round alike.
    centre = [
        float(expression(timing.values(edge)[0], 0, POSITION))
        for edge in (inset.box.x, inset.box.y)
    ]
    starts = [
        math.trunc(edge * middle - pixels / 2)
        for edge, middle, pixels in zip(frame, centre, size, strict=True)
    ]
    return Span(starts[0], starts[0] + size[0]), Span(starts[1], starts[1] + size[1])


def _framing(
    inset: Inset, file: File, scene: Scene, crop: Crop | None, size: tuple[int, int]
) -> Through:
    assert file.video
    if not inset.window:
        shown = view(file.video, size[0] / size[1], inset.subject, crop, "fill")
        around = box_surround(crop, "fill", scene.framing)
        return Through(shown, size, EVEN_MIDDLE, False, surround=around)
    return _through_box(inset, file, scene, crop)


def _visible_in_box(box: Span, shot: Span) -> Span:
    start = max(box.start, shot.start) - box.start
    stop = min(box.stop, shot.stop) - box.start
    return Span(start + start % 2, stop - stop % 2)


def _through_box(inset: Inset, file: File, scene: Scene, crop: Crop | None) -> Through:
    assert file.video
    width, height = scene.frame
    shot = view(file.video, width / height, inset.subject, crop, scene.mode)
    surround = surround_for(crop, scene.mode, scene.framing)
    shot_x, shot_y = (
        (Span(0, width), Span(0, height))
        if _covers_the_frame(surround)
        else shot_spans(file, shot, scene.frame, surround)
    )
    box_x, box_y = _box_spans(inset, scene.frame)
    seen_x, seen_y = _visible_in_box(box_x, shot_x), _visible_in_box(box_y, shot_y)
    size = seen_x.stop - seen_x.start, seen_y.stop - seen_y.start
    if min(size) < 2:
        return Through(shot, (2, 2), "0:0", True)
    corner = (
        box_x.start + seen_x.start - shot_x.start,
        box_y.start + seen_y.start - shot_y.start,
    )
    at = f"{seen_x.start}:{seen_y.start}"
    return Through(shot, scene.frame, at, False, Cut(size, corner), surround)


def _slides_under_its_matte(inset: Inset) -> bool:
    box = inset.box
    keyed = isinstance(box.x, list) or isinstance(box.y, list)
    return inset.matte_over == "frame" and keyed


# crop moves a cut that reaches past an edge back inside, so the matte is padded first.
def _cut_to_the_box(on: Placed, scene: Scene, shot_first: int) -> str:
    inset = on.layer.inset
    if inset.matte_over == "box":
        return ""
    size = box_pixels(inset, scene.frame, inset.box.drawn_scale())
    pads, starts, padded = [], [], []
    for frame_edge, box_edge, keys in zip(
        scene.frame, size, (inset.box.x, inset.box.y), strict=True
    ):
        at = on_frames(keys, scene.fps, POSITION)
        reached = [
            math.trunc(frame_edge * at(frame) - box_edge / 2)
            for frame in range(on.first, on.stop)
        ]
        before = max(0, -min(reached)) + PAD_SPARE_PIXELS
        after = max(0, max(reached) + box_edge - frame_edge) + PAD_SPARE_PIXELS
        pads.append(before)
        padded.append(before + frame_edge + after)
    time = f"((n+{on.first - shot_first})/{scene.fps}+{shot_first / scene.fps:.6f})"
    for centre, box_edge, before in zip(
        _centre_at(inset, scene, scene.frame, time), size, pads, strict=True
    ):
        starts.append(f"trunc({centre}-{box_edge}/2)+{before}")
    return (
        f",pad={padded[0]}:{padded[1]}:{pads[0]}:{pads[1]},"
        f"crop={size[0]}:{size[1]}:x='{starts[0]}':y='{starts[1]}'"
    )


def _matted(
    on: Placed,
    scene: Scene,
    size: tuple[int, int],
    framing: Through,
    file: File,
    number: int,
) -> str:
    inset, label = on.layer.inset, f"inset{number}_matte"
    assert inset.matte
    drawn_at = scene.frame if inset.matte_over == "frame" else size
    if mattes.cut_from_the_inset(inset.matte.matte):
        matte = _cut_out_matte(on, scene, size, framing, file, inset.matte)
    elif mattes.made_from_the_picture(inset.matte.matte):
        matte = _matte_of_the_picture(on, scene, size, framing, inset.matte, number)
    else:
        matte = _made_matte(on, scene, drawn_at, inset.matte, label)
    if not inset.within:
        return matte
    limit = _made_matte(on, scene, drawn_at, inset.within, f"{label}_within")
    return _darker_of(matte, limit, scene.fps, label)


def _matte_of_the_picture(
    on: Placed,
    scene: Scene,
    size: tuple[int, int],
    framing: Through,
    mask: Mask,
    number: int,
) -> str:
    ungraded, inner = _prepared(on, scene, framing, Look(preset=None), "", None)
    cache = scene.folder.state / "cache/effects"
    wide, high = inner
    drawn = drawn_matte(mask, (wide, high), scene.fps, on.stop - on.first, cache)
    if framing.blank:
        drawn += ",lutyuv=y=0"
    placed = _placed_like_the_picture(framing, scene.frame, size)
    finished = finished_matte(mask, size, scene.fps)
    return f"[{number}:V:0]{ungraded}{drawn},{READY_TO_PAD},{placed}{finished}"


def _made_matte(
    on: Placed,
    scene: Scene,
    size: tuple[int, int],
    mask: Mask,
    label: str,
    flash: int | None = None,
) -> str:
    skipped = on.first - on.layer.first
    cache = scene.folder.state / "cache/effects"
    source = _source(on, scene, skipped=0, flash=flash)
    drawn = matte_frames(mask, size, scene.fps, source.frames, cache, label, source)
    return (
        f"{drawn},trim=start_frame={skipped}:end_frame={skipped + on.stop - on.first},"
        f"setpts=N/({scene.fps}*TB)"
    )


def _counted_in_fine_time(fps: float) -> str:
    return f"{FINE_TIME_BASE},setpts=N/({fps}*TB)"


# `blend` pairs frames by their time, and a matte read from a file keeps the coarse
# time base of the file, so both are timed again in a fine one.
def _darker_of(first: str, second: str, fps: float, label: str) -> str:
    timed = _counted_in_fine_time(fps)
    return (
        f"{first},{timed}[{label}_own];{second},{timed}[{label}_limit];"
        f"[{label}_own][{label}_limit]blend=all_mode=darken:shortest=1"
    )


def _cut_out_matte(
    on: Placed,
    scene: Scene,
    size: tuple[int, int],
    framing: Through,
    file: File,
    mask: Mask,
    flash: int | None = None,
) -> str:
    assert file.video
    skipped = on.first - on.layer.first
    held = held_cell_frames(mask.cells, scene.fps) if mask.cells else 0
    stabilising = on.layer.stabilising
    lead = skipped if stabilising else min(skipped, held)
    source = _source(on, scene, skipped - lead, flash)
    drawn = drawn_matte(
        mask,
        cut_out_size(file.video),
        scene.fps,
        on.stop - on.first + lead,
        scene.folder.state / "cache/effects",
        source,
    )
    framed = _framed_like_the_picture(file, framing, scene.frame, size)
    if stabilising:
        whole = stabilising.picture_size
        scaled = f"scale={whole[0]}:{whole[1]}:flags=bilinear,"
        framed = stabilised(stabilising, 0, scaled) + framed
        if run_up := -stabilising.reading.first:
            framed = f"tpad=start={run_up}:start_mode=clone,{framed}"
    finished = finished_matte(mask, size, scene.fps)
    warmed_up = f",trim=start_frame={lead}" if lead else ""
    return f"{drawn},{framed}{finished}{warmed_up},setpts=N/({scene.fps}*TB)"


def _source(on: Placed, scene: Scene, skipped: int, flash: int | None = None) -> Source:
    inset = on.layer.inset
    own_frames = frame_at(inset.to, scene.fps) - frame_at(inset.from_, scene.fps)
    return Source(
        scene.folder,
        inset.shot,
        inset.in_,
        inset.freeze,
        inset.from_,
        own_frames,
        skipped,
        flash,
        partial(cut_out_on_frame, scene),
        inset.playback._replace(
            making_run_up=on.layer.playback.making_run_up,
            between_starts_at=on.layer.playback.between_starts_at,
        ),
        inset.out - inset.in_,
    )


def _picture_size(file: File, framing: Through) -> list[int]:
    return inner_size(file, framing.part, framing.surround.room(framing.size))


class PictureInBox(NamedTuple):
    size: list[int]
    corner: list[int]
    seen: tuple[int, int, int, int]


# Where _framed_like_the_picture puts the picture, in numbers instead of filters.
def _picture_in_box(
    file: File, framing: Through, frame: tuple[int, int], size: tuple[int, int]
) -> PictureInBox:
    inner = _picture_size(file, framing)
    if framing.cut is None:
        corner = [_even_middle(*each) for each in zip(size, inner, strict=True)]
        return PictureInBox(inner, corner, (0, 0, *size))
    seen_from = [int(each) for each in framing.at.split(":")]
    in_frame = [0, 0]
    if framing.behind_the_whole_frame:
        in_frame = [_even_middle(*each) for each in zip(frame, inner, strict=True)]
    corner = [
        middle + seen - cut
        for middle, seen, cut in zip(
            in_frame, seen_from, framing.cut.corner, strict=True
        )
    ]
    across, down = (
        start + edge for start, edge in zip(seen_from, framing.cut.size, strict=True)
    )
    return PictureInBox(inner, corner, (seen_from[0], seen_from[1], across, down))


class BoxOnFrame(NamedTuple):
    corner: tuple[int, int]
    grown: tuple[float, float]


def box_rectangle(
    inset: Inset, frame_size: tuple[int, int], fps: float, frame: int
) -> tuple[int, int, int, int]:
    shown = list(box_pixels(inset, frame_size, inset.box.drawn_scale()))
    if isinstance(inset.box.scale, list):
        scale = on_frames(inset.box.scale, fps, SCALE)(frame)
        shown = [
            _scaled_edge_on_frame(edge, scale)
            for edge in box_pixels(inset, frame_size, 1)
        ]
    left, top = (
        math.trunc(edge * on_frames(keys, fps, POSITION)(frame) - box / 2)
        for edge, keys, box in zip(
            frame_size, (inset.box.x, inset.box.y), shown, strict=True
        )
    )
    return left, top, shown[0], shown[1]


def _box_on_frame(inset: Inset, scene: Scene, frame: int) -> BoxOnFrame:
    largest = box_pixels(inset, scene.frame, inset.box.drawn_scale())
    left, top, *shown = box_rectangle(inset, scene.frame, scene.fps, frame)
    wide, high = (now / full for now, full in zip(shown, largest, strict=True))
    return BoxOnFrame((left, top), (wide, high))


def _largest_part(matte: NDArray[np.uint8]) -> NDArray[np.uint8]:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        np.asarray(matte > 0, np.uint8)
    )
    if count < 2:
        return np.zeros(matte.shape, np.uint8)
    largest = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
    return np.where(labels == largest, np.uint8(255), np.uint8(0))


def _on_the_frame(
    matte: NDArray[np.uint8],
    part: Box,
    held: PictureInBox,
    box: BoxOnFrame,
    frame: tuple[int, int],
) -> NDArray[np.bool_]:
    (left, top), (grown_wide, grown_high) = box
    rows, columns = matte.shape
    part_left, part_top, part_wide, part_high = part
    across = held.size[0] * grown_wide / (part_wide * columns)
    down = held.size[1] * grown_high / (part_high * rows)
    x = left + held.corner[0] * grown_wide - part_left * columns * across
    y = top + held.corner[1] * grown_high - part_top * rows * down
    placing = np.array(
        [[across, 0, x + across / 2 - 0.5], [0, down, y + down / 2 - 0.5]]
    )
    warped = cv2.warpAffine(matte, placing, frame, flags=cv2.INTER_LINEAR)
    seen = np.zeros(warped.shape, bool)
    low_x, low_y, high_x, high_y = held.seen
    seen[
        max(0, top + round(low_y * grown_high)) : max(
            0, top + round(high_y * grown_high)
        ),
        max(0, left + round(low_x * grown_wide)) : max(
            0, left + round(high_x * grown_wide)
        ),
    ] = True
    return np.asarray((warped > HALF) & seen, bool)


def cut_out_on_frame(scene: Scene, number: int) -> CutOutOnFrame:
    layer = next((each for each in scene.inset_layers if each.number == number), None)
    if layer is None:
        return lambda frame: None
    inset, file = layer.inset, layer.file
    assert inset.matte and file.video
    source = _source(Placed(layer, layer.first, layer.stop), scene, skipped=0)
    on = ReelWindow(
        *scene.frame, scene.fps, source.frames, scene.folder.state / "cache/effects"
    )
    settings = inset.matte.settings
    pieces = [Piece.model_validate(each) for each in settings["pieces"]]
    cuts = load_each_once(saved_paths(on, source, pieces))
    numbers = [cut_out_places(on, source, cut) for cut in cuts]
    size = box_pixels(inset, scene.frame, inset.box.drawn_scale())
    framing = _framing(inset, file, scene, inset.crops.get(scene.format), size)
    held = _picture_in_box(file, framing, scene.frame, size)

    def cut_out(frame: int) -> NDArray[np.bool_] | None:
        if framing.blank or not layer.first <= frame < layer.stop:
            return None
        landed = [
            cut.matte(shown[frame - layer.first])
            for piece, cut, shown in zip(pieces, cuts, numbers, strict=True)
            if shown_on(piece, frame, layer.first, scene.fps)
        ]
        if not landed:
            return None
        union = np.maximum.reduce([_largest_part(each) for each in landed])
        union = dilated(union, settings.get("dilate", 0))
        box = _box_on_frame(inset, scene, frame)
        return _on_the_frame(union, framing.part, held, box, scene.frame)

    return cut_out


def _line_pixels(width: float, frame_height: int) -> int:
    return max(1, round((width * frame_height - 1) / 2))


# On a person cut out 640 high and drawn 1280 high, a line along the enlarged pixels of the
# cut-out looked like a row of dots, and with this blur it was smooth.
BLUR_OF_AN_ENLARGED_PIXEL = 1.5
LINE_BLUR_OF_HEIGHT = 1 / 1280


def _hardened(sharper: int) -> str:
    return f"lut=c0='clip((val-128)*{sharper}+128,0,255)'"


def _smooth_edge(sigma: float, sharper: int) -> str:
    return f"gblur=sigma={sigma:.4f},{_hardened(sharper)}"


def _spread(morphology: str, pixels: int) -> str:
    cross, square = 90, 255
    return ",".join(
        f"{morphology}=coordinates={square if step % 2 else cross}"
        for step in range(pixels)
    )


# Picked by eye on a kangaroo and two people in kayaks, cut out at 1080x1920: the edge
# read as torn paper round fur and fingers.
TORN_BEND_OF_HEIGHT = 0.045
TORN_DETAIL = 0.9
TORN_BLUR_OF_WIDTH = 0.7
MOST_TORN_LEVELS = 100


# The noise is drawn no larger than this and enlarged: at 7680 it took 95 s and 4.6 GB.
FINEST_TORN_NOISE = 1920


class NoiseStill(NamedTuple):
    size: tuple[int, int]
    cache: Path
    fps: float


def _torn_edge(
    matte: str, outline: Outline, frame_height: int, still: NoiseStill, label: str
) -> str:
    grown = max(1, round(outline.width * frame_height))
    sigma = TORN_BLUR_OF_WIDTH * grown
    width, height = still.size
    noise = noise_table(
        still.cache,
        width,
        height,
        size=TORN_BEND_OF_HEIGHT * frame_height / height,
        detail=TORN_DETAIL,
        seed=0,
        rows=math.ceil(height * min(1, FINEST_TORN_NOISE / max(still.size))),
    )
    levels = outline.torn * MOST_TORN_LEVELS / 128
    return (
        f"{matte}split[{label}_to_bend][{label}_whole];"
        f"{colour.movie_filter(noise)},format=gray,scale={width}:{height},"
        f"lut=c0='128+(val-128)*{levels:.4f}',settb=1/{still.fps},setpts=0"
        f"[{label}_noise];"
        f"[{label}_to_bend]{_spread('dilation', grown)},"
        f"gblur=sigma={sigma:.4f}[{label}_grown];"
        f"[{label}_grown][{label}_noise]blend=all_mode=grainmerge,"
        f"{_hardened(max(2, round(2.5 * sigma)))}[{label}_bent];"
        f"[{label}_bent][{label}_whole]blend=all_mode=lighten"
    )


def _outlined(
    picture: str,
    matte: str,
    outline: Outline,
    frame_height: int,
    label: str,
    cut_to_box: str,
    enlarged: float,
    still: NoiseStill,
) -> tuple[str, str]:
    pixels = 1 if outline.torn else _line_pixels(outline.width, frame_height)
    smoothed = ""
    if enlarged > 1:
        matte += f",{_smooth_edge(BLUR_OF_AN_ENLARGED_PIXEL * enlarged, 4)}"
        smoothed = f",{_smooth_edge(LINE_BLUR_OF_HEIGHT * frame_height, 2)}"
    if outline.torn:
        outer = _torn_edge(f"[{label}_to_grow]", outline, frame_height, still, label)
    else:
        outer = f"[{label}_to_grow]{_spread('dilation', pixels)}{smoothed}"
    grown = (
        f"{matte},split[{label}_to_grow][{label}_to_shrink];"
        f"[{label}_to_shrink]{_spread('erosion', pixels)}{smoothed}{cut_to_box}[{label}_core];"
        f"{outer}{cut_to_box}"
    )
    painted = (
        f"{picture},split[{label}_plain][{label}_paint];"
        f"[{label}_paint]{flat_colour(outline.colour)}[{label}_flat];"
        f"[{label}_core]negate[{label}_rim];"
        f"[{label}_flat][{label}_rim]alphamerge[{label}_line];"
        f"[{label}_plain][{label}_line]overlay=format=gbrp:eof_action=pass"
    )
    return painted, grown


def _without_hold(mask: Mask) -> Mask:
    if not mask.cells:
        return mask
    cells = mask.cells.model_copy(update={"hold": 0})
    return mask.model_copy(update={"cells": cells})


def _flashed(
    picture: str,
    on: Placed,
    scene: Scene,
    size: tuple[int, int],
    framing: Through,
    file: File,
    number: int,
) -> str:
    inset = on.layer.inset
    assert inset.flash
    frames = inset.flash.frames(scene.fps)
    skipped = on.first - on.layer.first
    paint = flat_colour(inset.flash.colour)
    mask = inset.matte
    finder = mattes.landing_finder(mask.matte) if mask else None
    pieced = mask if finder else None
    landed = (
        finder(pieced.settings, inset.from_, scene.fps) if finder and pieced else [0]
    )
    flashes = [
        range(max(landing - skipped, 0), landing + frames - skipped)
        for landing in landed
        if landing - skipped < on.stop - on.first and landing + frames > skipped
    ]
    if not flashes:
        return picture
    cut_out = pieced is not None and mattes.cut_from_the_inset(pieced.matte)
    if not pieced or (cut_out and pieced.cells):
        painted = [f"{paint}:{enabled_on(each, scene.fps)}" for each in flashes]
        return ",".join([picture, *painted])
    label = f"inset{number}"
    if cut_out:
        matte = _cut_out_matte(on, scene, size, framing, file, pieced, frames)
    else:
        matte = _made_matte(
            on, scene, size, _without_hold(pieced), f"{label}_flashed", frames
        )
    return (
        f"{picture},split[{label}_plain][{label}_paint];"
        f"[{label}_paint]{paint}[{label}_flat];"
        f"{matte}[{label}_flashing];"
        f"[{label}_flat][{label}_flashing]alphamerge[{label}_flash];"
        f"[{label}_plain][{label}_flash]overlay=format=gbrp:eof_action=pass"
    )


def _framed_like_the_picture(
    file: File, framing: Through, frame: tuple[int, int], size: tuple[int, int]
) -> str:
    left, top, across, down = framing.part
    inner = _picture_size(file, framing)
    return (
        f"crop=iw*{across:.6f}:ih*{down:.6f}:iw*{left:.6f}:ih*{top:.6f},"
        f"scale={inner[0]}:{inner[1]}:flags=bilinear,{READY_TO_PAD},"
        f"{_placed_like_the_picture(framing, frame, size)}"
    )


def _placed_like_the_picture(
    framing: Through, frame: tuple[int, int], size: tuple[int, int]
) -> str:
    whole = f"{fitted(frame, PLAIN)}," if framing.behind_the_whole_frame else ""
    return f"{whole}{framing.cut_filter()}{fitted(size, PLAIN, framing.at)},format=gray"


def _part_of_movie(made: Path, skipped: int, frames: int, fps: float) -> str:
    return (
        f"{colour.movie_filter(made)},format=gbrap,"
        f"trim=start_frame={skipped}:end_frame={skipped + frames},setpts=N/({fps}*TB)"
    )


def _takes_its_edge_colour_from_the_solid(inset: Inset) -> bool:
    if not inset.matte or inset.fill or inset.flash:
        return False
    wide_blend = inset.matte.soft or (inset.within and inset.within.soft)
    return not wide_blend and mattes.edge_is_soft(inset.matte)


def _cut_out_enlarged(inset: Inset, file: File, framing: Through) -> float:
    assert inset.matte and file.video
    if not _cut_from_the_drawn_picture(inset.matte):
        return 1
    held = inset.steady.enlarge if isinstance(inset.steady, Held) else 1
    return held * _whole_picture_height(file, framing) / cut_out_size(file.video)[1]


def _whole_picture_height(file: File, framing: Through) -> float:
    inner = _picture_size(file, framing)
    return inner[1] / framing.part[3]


# The times are counted in 1/fps, or maskedmerge can pair a frame with the matte of the one
# before. 8 bits are too coarse to divide by the blurred alpha, hence the 16.
def solid_colour_spread(
    picture: str, matte: str, height: float, fps: float, label: str
) -> str:
    counted = f"settb=1/{fps},setpts=N"
    blur = f"gblur=sigma={SPREAD_BLUR_OF_HEIGHT * height:.4f}"
    levels = colour.SAME_LEVELS_IN_RGB
    gain = f"lut=c0='clip(val*{SPREAD_WEIGHT_GAIN},0,65535)'"

    def at(name: str) -> str:
        return f"[{label}_{name}]"

    return ";".join(
        [
            f"{picture},{counted},split{at('kept')}{at('own')}",
            (
                f"{matte},format=gray,{counted},"
                f"lut=c0='if(gt(val,{SOLID_ABOVE}),255,0)',"
                f"split{at('solid')}{at('outside')}"
            ),
            f"{at('solid')}format=gray16,split{at('weight')}{at('alpha')}",
            f"{at('own')}{levels},format=gbrp16{at('wide')}",
            f"{at('wide')}{at('weight')}premultiply,{blur}{at('sum')}",
            f"{at('alpha')}{blur},split{at('divisor')}{at('reach')}",
            f"{at('sum')}{at('divisor')}unpremultiply,{levels},format=gbrp{at('spread')}",
            f"{at('reach')}{gain},format=gray{at('near')}",
            f"{at('outside')}negate{at('soft')}",
            (
                f"{at('near')}{at('soft')}blend=all_mode=multiply,"
                f"mergeplanes=0x000000:gbrp{at('share')}"
            ),
            f"{at('kept')}{at('spread')}{at('share')}maskedmerge",
        ]
    )


def without_the_old_place_colour(
    picture: str,
    matte: str,
    size: tuple[int, int],
    height: float,
    fps: float,
    label: str,
) -> str:
    counted = f"settb=1/{fps},setpts=N"
    levels = colour.SAME_LEVELS_IN_RGB
    small_pixel = max(1.0, RIM_PIXEL_OF_HEIGHT * height)
    small = ":".join(str(max(2, round(edge / small_pixel))) for edge in size)
    full = f"scale={size[0]}:{size[1]}:flags=bilinear"

    def at(name: str) -> str:
        return f"[{label}_{name}]"

    return ";".join(
        [
            f"{picture},{counted},split=3{at('kept')}{at('whole')}{at('own')}",
            (
                f"{at('own')}scale={small}:flags=area,{levels},format=gbrp16,"
                f"split{at('object_colour')}{at('place_colour')}"
            ),
            (
                f"{matte},format=gray,{counted},scale={small}:flags=area,format=gray,"
                f"split{at('covered')}{at('uncovered')}"
            ),
            (
                f"{at('covered')}lut=c0='if(gt(val,{SOLID_ABOVE}),255,0)'"
                f"{',erosion' * RIM_REACH_IN_ITS_PIXELS},"
                f"split{at('object_weight')}{at('inside')}"
            ),
            (
                f"{at('uncovered')}lut=c0='if(lt(val,{255 - SOLID_ABOVE}),255,0)',"
                f"erosion{at('place_weight')}"
            ),
            _mean_colour_nearby(f"{label}_object"),
            _mean_colour_nearby(f"{label}_place"),
            (
                f"{at('object_high')}{at('place_high')}"
                f"blend={_colour_limit('gt', '+', 255)},{full}{at('high')}"
            ),
            (
                f"{at('object_low')}{at('place_low')}"
                f"blend={_colour_limit('lt', '-', 0)},{full}{at('low')}"
            ),
            f"{at('whole')}format=yuv444p{at('light_and_colour')}",
            f"{at('light_and_colour')}{at('high')}blend=all_mode=darken{at('capped')}",
            f"{at('capped')}{at('low')}blend=all_mode=lighten,format=gbrp{at('clean')}",
            f"{at('inside')}negate{at('rim')}",
            f"{at('object_near')}{at('place_near')}blend=all_mode=darken{at('both')}",
            (
                f"{at('both')}{at('rim')}blend=all_mode=darken,{full},"
                f"mergeplanes=0x000000:gbrp{at('share')}"
            ),
            f"{at('kept')}{at('clean')}{at('share')}maskedmerge",
        ]
    )


def _mean_colour_nearby(name: str) -> str:
    blur = f"gblur=sigma={RIM_BLUR_IN_ITS_PIXELS}"
    gain = f"lut=c0='clip(val*{SPREAD_WEIGHT_GAIN},0,65535)'"
    levels = colour.SAME_LEVELS_IN_RGB
    return ";".join(
        [
            f"[{name}_weight]format=gray16,split[{name}_times][{name}_alpha]",
            f"[{name}_colour][{name}_times]premultiply,{blur}[{name}_sum]",
            f"[{name}_alpha]{blur},split[{name}_divisor][{name}_reach]",
            (
                f"[{name}_sum][{name}_divisor]unpremultiply,{levels},format=gbrp,"
                f"format=yuv444p,split[{name}_high][{name}_low]"
            ),
            f"[{name}_reach]{gain},format=gray[{name}_near]",
        ]
    )


# In blend, A is the object's colour and B that of its old place. A colour that leans the
# other way, such as a red shoe on grass, meets no limit.
def _colour_limit(leans: str, room: str, no_limit: int) -> str:
    differs = f"{leans}(B,A)*gt(abs(B-A),{LEAST_COLOUR_DIFFERENCE})"
    limit = f"if({differs},clip(A{room}{RIM_COLOUR_ROOM},0,255),{no_limit})"
    return f"c0_expr={no_limit}:c1_expr='{limit}':c2_expr='{limit}'"


def _printed(
    picture: str, inset: Inset, scene: Scene, size: tuple[int, int], label: str
) -> str:
    if not inset.print:
        return picture
    cache = scene.folder.state / "cache/effects"
    height = _drawn_frame_height(inset, scene)
    made = print_filters(inset.print, size, height, scene.fps, cache, label)
    return f"{picture},{made}"


def _prepared(
    on: Placed,
    scene: Scene,
    framing: Through,
    look: Look,
    grading: str,
    gamma: colour.Gamma | None,
) -> tuple[str, list[int]]:
    layer = on.layer
    return prepare(
        scene.folder,
        layer.file,
        framing.part,
        framing.surround.room(framing.size),
        scene.fps,
        look,
        scene.final,
        layer.playback,
        (on.first - layer.first, on.stop - on.first),
        gamma,
        layer.inset.moves,
        grading=grading,
        stabilising=layer.stabilising,
        whole_picture=bool(layer.inset.paint),
    )


def _chain(
    on: Placed, scene: Scene, number: int, shot_first: int
) -> tuple[str, str | None]:
    layer = on.layer
    inset, file = layer.inset, layer.file
    assert file.video
    frames, skipped = on.stop - on.first, on.first - layer.first
    offset = on.first / scene.fps
    size = _drawn_size(inset, file, scene)
    crop = inset.crops.get(scene.format)
    framing = _framing(inset, file, scene, crop, size)
    label = "painted_" if inset.paint else f"inset{number}_"
    grading = colour.grade_filter(
        scene.folder.state / "cache/grades", inset.grade, scene.grade
    )
    head, inner = _prepared(on, scene, framing, scene.look, grading, inset.gamma)
    if framing.behind_the_whole_frame:
        mask = corner_mask(
            framing.surround, inner, scene.frame[1], scene.fps, scene.folder.state
        )
        around = fitted(scene.frame, framing.surround, label=label, mask=mask)
        head += f"{around},{RGB},"
        placing = fitted(size, PLAIN, framing.at)
    else:
        placing = fitted(size, framing.surround, framing.at, label)
    blanked = "colorchannelmixer=rr=0:gg=0:bb=0," if framing.blank else ""
    drawn = f"{head}{framing.cut_filter()}{blanked}{placing},{RGB}"
    if inset.paint:
        assert scene.painted
        made = scene.painted(layer, drawn, size)
        picture = _part_of_movie(made, skipped, frames, scene.fps)
    elif inset.fill:
        picture = (
            f"color=s={size[0]}x{size[1]}:r={scene.fps},trim=end_frame={frames},"
            f"format=gbrp,{flat_colour(inset.fill)}"
        )
    else:
        picture = f"[{number}:V:0]{drawn}"
    colours_spread = _takes_its_edge_colour_from_the_solid(inset)
    if not colours_spread:
        picture = _printed(picture, inset, scene, size, f"inset{number}_print")
    if inset.flash:
        picture = _flashed(picture, on, scene, size, framing, file, number)
    outline = f"[inset{number}_outline]null"
    bare = ""
    if inset.matte:
        matte = _matted(on, scene, size, framing, file, number)
        cut_to_box = _cut_to_the_box(on, scene, shot_first)
        bare = matte + cut_to_box
        if colours_spread:
            tap = f"inset{number}_solid"
            matte += (
                f",split[{tap}_alpha][{tap}_uncut];"
                f"[{tap}_uncut]null{cut_to_box},"
                f"split[{tap}_matte][{tap}_place];[{tap}_alpha]null"
            )
            height = _whole_picture_height(file, framing)
            picture = without_the_old_place_colour(
                picture, f"[{tap}_place]null", size, height, scene.fps, f"{tap}_rim"
            )
            picture = solid_colour_spread(
                f"{picture}[{tap}_clean];[{tap}_clean]null",
                f"[{tap}_matte]null",
                height,
                scene.fps,
                tap,
            )
            picture = _printed(picture, inset, scene, size, f"inset{number}_print")
        if inset.outline:
            picture, matte = _outlined(
                picture,
                matte,
                inset.outline,
                _drawn_frame_height(inset, scene),
                f"inset{number}_edge",
                cut_to_box,
                _cut_out_enlarged(inset, file, framing),
                NoiseStill(
                    scene.frame if inset.matte_over == "frame" else size,
                    scene.folder.state / "cache/effects",
                    scene.fps,
                ),
            )
        else:
            matte += cut_to_box
        if inset.shadow:
            matte += f",split[inset{number}_matte][inset{number}_outline]"
        else:
            matte += f"[inset{number}_matte]"
        picture += (
            f"[inset{number}_picture];{matte};"
            f"[inset{number}_picture][inset{number}_matte]alphamerge"
        )
    elif inset.shadow and inset.paint:
        picture += (
            f",split[inset{number}_picture][inset{number}_painted];"
            f"[inset{number}_painted]alphaextract[inset{number}_outline];"
            f"[inset{number}_picture]null"
        )
    elif inset.shadow:
        outline = f"color=c=white:s={size[0]}x{size[1]}:r={scene.fps},format=gbrp"
        bare = outline
    shadow = None
    if inset.shadow:
        shadow = _shadow_chain(on, scene, number, shot_first, outline, size, bare)
    if _zooms_after_the_crop(inset, scene.frame):
        picture += _zoomed(on, scene, size, number)
        return f"{picture},{_on_shot_time(on, scene, shot_first)}", None
    picture += _scaled_and_faded(on, scene, offset, f"inset{number}", size)
    canvas = _canvas(on, scene)
    if canvas.needed:
        largest = _largest_picture(on, scene, box_pixels(inset, scene.frame, 1), size)
        shown = range(on.first, on.stop)
        picture += canvas.filters(largest, shown, f"motion_inset{number}")
    picture += f",{_on_shot_time(on, scene, shot_first)}"
    return picture, shadow


def _enabled_while_on(on: Placed, scene: Scene, shot_first: int) -> str:
    return enabled_on(range(on.first - shot_first, on.stop - shot_first), scene.fps)


def _centre(on: Placed, scene: Scene, shot_first: int) -> tuple[str, str]:
    time = f"(t+{shot_first / scene.fps:.6f})"
    return _centre_at(on.layer.inset, scene, ("main_w", "main_h"), time)


def _centre_at(
    inset: Inset, scene: Scene, frame: tuple[str, str] | tuple[int, int], time: str
) -> tuple[str, str]:
    x, y = (
        f"{edge}*({expression(keys, scene.fps, POSITION, variable=time)})"
        for edge, keys in zip(frame, (inset.box.x, inset.box.y), strict=True)
    )
    if not _slides_under_its_matte(inset):
        return x, y
    return _snapped(x), _snapped(y)


# overlay takes a frame's time from its timestamp and crop counts frames, which can
# differ in the last bit of a double: enough to truncate a whole-pixel place to two different pixels.
def _snapped(pixels: str) -> str:
    return f"round(({pixels})*{SNAPS_IN_A_PIXEL})/{SNAPS_IN_A_PIXEL}"


def _overlay_at(x: str, y: str, shown: str) -> str:
    return f"overlay=x='{x}':y='{y}':eval=frame:format=gbrp:eof_action=pass:{shown}"


def _overlay(on: Placed, scene: Scene, shot_first: int) -> str:
    x, y = _centre(on, scene, shot_first)
    shown = _enabled_while_on(on, scene, shot_first)
    return _overlay_at(f"{x}-overlay_w/2", f"{y}-overlay_h/2", shown)


# overlay truncates towards zero, so a canvas that reaches past the left or top edge is
# floored here, and the shadow's canvas and the inset's keep the same centre.
def _canvas_overlay(on: Placed, scene: Scene, shot_first: int) -> str:
    x, y = _centre(on, scene, shot_first)
    shown = _enabled_while_on(on, scene, shot_first)
    return _overlay_at(f"floor({x}-overlay_w/2)", f"floor({y}-overlay_h/2)", shown)


def _placed_by_its_middle(on: Placed, scene: Scene) -> bool:
    return _canvas(on, scene).needed or on.layer.inset.box.enlarged_when_shown() > 1


def _inset_overlay(on: Placed, scene: Scene, shot_first: int) -> str:
    if _zooms_after_the_crop(on.layer.inset, scene.frame):
        across, down = _canvas(on, scene).room
        shown = _enabled_while_on(on, scene, shot_first)
        return _overlay_at(str(-across), str(-down), shown)
    placed_by = _canvas_overlay if _placed_by_its_middle(on, scene) else _overlay
    return placed_by(on, scene, shot_first)


# overlay truncates its x and y to whole pixels, so the shadow's corner is counted from
# the inset's truncated one, or the hole in it would be a pixel off the inset's outline.
def _shadow_overlay(on: Placed, scene: Scene, shot_first: int) -> str:
    inset = on.layer.inset
    box = inset.box
    if _placed_by_its_middle(on, scene):
        return _canvas_overlay(on, scene, shot_first)
    if isinstance(box.scale, list):
        time = f"(t+{shot_first / scene.fps:.6f})"
        base = box_pixels(inset, scene.frame, 1)
        sizes = [_scaled_edge(edge, box.scale, scene.fps, time) for edge in base]
    else:
        sizes = [str(edge) for edge in box_pixels(inset, scene.frame, box.scale)]
    x, y = (
        f"trunc({centre}-{edge}/2)-(overlay_{side}-{edge})/2"
        for centre, edge, side in zip(
            _centre(on, scene, shot_first), sizes, ("w", "h"), strict=True
        )
    )
    return _overlay_at(x, y, _enabled_while_on(on, scene, shot_first))


def layered(
    under: str, number: int, overlay: str, blend: Blend, enabled: str, after: str
) -> str:
    if blend == "normal":
        return f"[{under}][inset{number}]{overlay}[{after}]"
    name = f"blend{number}"

    def on_backdrop(inset: str) -> str:
        return f"null[{name}_back];[{name}_back][{inset}]{overlay}"

    inset, again, copied = f"inset{number}", "", ""
    if blend == "difference":
        inset, again = f"{name}_inset", f"{name}_inset_again"
        copied = f"[inset{number}]split=2[{inset}][{again}];"
    joined = blended(
        name,
        on_backdrop(inset),
        blend,
        f"{name}_keep",
        enabled,
        chain_on_white=on_backdrop(again) if again else "",
    )
    return f"{copied}[{under}]split=2[{name}_keep][{name}_draw];{joined}[{after}]"


def stack(
    base: str,
    scene: Scene,
    first_input: int,
    shot_first: int,
    first_number: int = 0,
    under_insets: str = "",
) -> tuple[list[str], str]:
    over = scene.over
    parts: list[str] = []
    label = base
    shaded = set()
    for position, on in enumerate(over):
        number = first_number + position
        picture, shadow = _chain(on, scene, first_input + position, shot_first)
        parts.append(f"{picture}[inset{number}]")
        if shadow:
            parts.append(shadow)
            shaded.add(number)
    in_shots = sum(on.layer.shot is not None for on in over)
    behind = f"{under_insets}[behind_insets]" if under_insets else ""
    for position, on in enumerate(over):
        number = first_number + position
        if behind and position == in_shots:
            parts.append(f"[{label}]{behind}")
            label = "behind_insets"
        after = f"stacked{number}"
        if number in shaded:
            parts.append(
                f"[{label}][shadow{first_input + position}]"
                f"{_shadow_overlay(on, scene, shot_first)}[shaded{number}]"
            )
            label = f"shaded{number}"
        parts.append(
            layered(
                label,
                number,
                _inset_overlay(on, scene, shot_first),
                on.layer.inset.blend,
                _enabled_while_on(on, scene, shot_first),
                after,
            )
        )
        label = after
    if behind and in_shots == len(over):
        parts.append(f"[{label}]{behind}")
        label = "behind_insets"
    return parts, label


class Fed(NamedTuple):
    in_: float
    file: File
    offset: float
    speed: Speed
    stabilising: Stabilising | None = None
    between: timing.PicturesBetween | None = None
    frames_shown: int | None = None


def fed(on: Placed, fps: float) -> Fed:
    inset = on.layer.inset
    frames = on.stop - on.first
    span = (on.first - on.layer.first, frames)
    stabilising = on.layer.stabilising
    footage = inset.out - inset.in_
    offset = seek(on.layer.playback, span, fps, footage, stabilising)
    if inset.freeze:
        return Fed(inset.in_, on.layer.file, offset, 1)
    between = on.layer.between
    return Fed(
        inset.in_, on.layer.file, offset, inset.speed, stabilising, between, frames
    )


def layers_of(
    insets: Sequence[Inset],
    files: dict[str, File],
    fps: float,
    total_frames: int,
    warnings: list[str],
) -> list[Layer]:
    found = []
    for number, inset in enumerate(insets, 1):
        first, stop = (frame_at(edge, fps) for edge in (inset.from_, inset.to))
        if first >= total_frames:
            warnings.append(
                f"Inset {number} is left out: it starts after the reel ends."
            )
            continue
        if stop > total_frames:
            warnings.append(
                f"Inset {number} is cut short at {total_frames / fps:.2f} s."
            )
        found.append(
            Layer(
                inset,
                files[inset.file],
                first,
                min(stop, total_frames),
                inset.playback,
                number=number,
            )
        )
    return found
