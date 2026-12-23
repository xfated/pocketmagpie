import io
import sys
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from enum import StrEnum
from functools import cache
from math import ceil, floor
from pathlib import Path
from typing import Any, Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import cutout_checks, sam
from pocketmagpie.analyse import CHUNK_SECONDS, SUBJECT_EDGE
from pocketmagpie.framing import Box, cg_image
from pocketmagpie.presets import fit
from pocketmagpie.proxies import clips, proxy_fps, ready_proxy
from pocketmagpie.sam import Guess
from pocketmagpie.scan import File, Video, moving_video
from pocketmagpie.state import (
    CutoutsSettings,
    Folder,
    Fraction,
    Seconds,
    State,
    UserError,
    clamp_range,
    clip_fix,
    file_hash,
    fingerprint,
    folder_settings,
    refuse_links,
    replace_file,
    short_fingerprint,
)
from pocketmagpie.steadying import Matte, Packed, steadied, unpack
from pocketmagpie.tools import run_tool

FORMAT_VERSION = 2
LAND_EARLIER_FIX = "land the piece earlier, move `in` earlier, or end the inset earlier"
NO_SUBJECT_FIX = "try the other --of, or another range."
NO_SAM_SUBJECT_FIX = "try another --at, --guess largest, or another range."
HALF = 127
TIME_EPSILON = 1e-6
TIME_DIGITS = 6

Point = tuple[float, float]
PixelFormat = Literal["rgb24", "gray"]
Floats = NDArray[np.floating[Any]]
CHANNELS: dict[PixelFormat, int] = {"rgb24": 3, "gray": 1}


class NoSubject(UserError):
    pass


class Of(StrEnum):
    people = "people"
    things = "things"


class Target(NamedTuple):
    of: Of
    at: Point | None
    guess: Guess = Guess.best
    also: tuple[Point, ...] = ()
    without: tuple[Point, ...] = ()


class IouSpread(State):
    median: float
    p10: float


class CutoutsReport(State):
    clip: str
    start: Seconds
    end: Seconds
    of: Of
    frames: int
    fps: float
    empty_share: float
    filled: int
    jump: IouSpread | None
    cover: float
    box: Box
    path: str


def parse_point(text: str, flag: str = "--at") -> Point:
    try:
        x, y = (float(part) for part in text.split(","))
    except ValueError:
        raise _not_a_point(text, flag) from None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise _not_a_point(text, flag)
    return x, y


def _not_a_point(text: str, flag: str) -> UserError:
    return UserError(
        f"{flag} {text} is not a point in the frame. Fix: give two parts of the "
        "frame from 0 to 1, left to right and top to bottom, such as 0.5,0.4"
    )


def overlap(a: Matte, b: Matte) -> float:
    return np.count_nonzero(a & b) / np.count_nonzero(a | b)


def box_of(matte: Matte) -> Box:
    left, top, wide, high = exact_box(matte)
    return round(left, 3), round(top, 3), round(wide, 3), round(high, 3)


def exact_box(matte: Matte) -> Box:
    height, width = matte.shape
    rows, columns = np.flatnonzero(matte.any(axis=1)), np.flatnonzero(matte.any(axis=0))
    left, top = float(columns[0]) / width, float(rows[0]) / height
    right, bottom = float(columns[-1] + 1) / width, float(rows[-1] + 1) / height
    return left, top, right - left, bottom - top


def _under(candidates: Sequence[Matte], at: Point | None) -> Matte | None:
    if at is None:
        return max(candidates, key=np.count_nonzero)
    height, width = candidates[0].shape
    column, row = (
        min(int(at[0] * width), width - 1),
        min(int(at[1] * height), height - 1),
    )
    return next((each for each in candidates if each[row, column]), None)


def pick(candidates: Sequence[Matte], at: Point | None) -> Matte:
    found = _under(candidates, at)
    if found is not None:
        return found
    assert at
    boxes = "; ".join(f"{n}: {box_of(each)}" for n, each in enumerate(candidates, 1))
    raise UserError(
        f"Nothing is at {at[0]:g},{at[1]:g} on the first frame with a subject. "
        f"Found (left, top, width, height as parts of the frame) {boxes}. "
        "Fix: put --at inside one of them, or leave it out."
    )


def follow_on(last: Matte, candidates: Sequence[Matte], least: float) -> Matte | None:
    if not candidates:
        return None
    best = max(candidates, key=lambda each: overlap(last, each))
    return best if overlap(last, best) >= least else None


def follow(
    frames: Iterable[Sequence[Matte]], at: Point | None, least: float, longest: int
) -> list[Packed | None]:
    kept: list[Packed | None] = []
    last: Matte | None = None
    started = False
    gap = 0
    for candidates in frames:
        if last is not None:
            found = follow_on(last, candidates, least)
        elif not candidates:
            found = None
        elif started:
            found = _under(candidates, at)
        else:
            found = pick(candidates, at)
        if found is None:
            gap += 1
            kept.append(None)
            if gap > longest:
                last = None
            continue
        gap, last, started = 0, found, True
        kept.append(np.packbits(found))
    return kept


def fill_gaps(
    kept: list[Packed | None], longest: int
) -> tuple[list[Packed | None], int]:
    filled = list(kept)
    count = 0
    number = 0
    while number < len(kept):
        if kept[number] is not None:
            number += 1
            continue
        end = number
        while end < len(kept) and kept[end] is None:
            end += 1
        before = kept[number - 1] if number else None
        after = kept[end] if end < len(kept) else None
        if end - number <= longest and (before is not None or after is not None):
            for at in range(number, end):
                nearer_before = before is not None and (
                    after is None or at - (number - 1) <= end - at
                )
                filled[at] = before if nearer_before else after
                count += 1
        number = end
    return filled, count


def report_of(
    found: list[Packed | None],
    filled: list[Packed | None],
    shape: tuple[int, int],
    filled_count: int,
    fps: float,
    *,
    clip: str,
    start: Seconds,
    end: Seconds,
    of: Of,
    path: str,
    fix: str = NO_SUBJECT_FIX,
) -> CutoutsReport:
    covers: list[float] = []
    union = np.zeros(shape, bool)
    for each in filled:
        if each is not None:
            matte = unpack(each, shape)
            covers.append(np.count_nonzero(matte) / matte.size)
            union |= matte
    if not covers:
        raise NoSubject(f"No clear subject in {clip} {start:g}-{end:g} s. Fix: {fix}")
    return CutoutsReport(
        clip=clip,
        start=start,
        end=end,
        of=of,
        frames=len(filled),
        fps=fps,
        empty_share=round(1 - len(covers) / len(filled), 3),
        filled=filled_count,
        jump=_jump(found, shape),
        cover=round(float(np.median(covers)), 3),
        box=box_of(union),
        path=path,
    )


def _jump(found: list[Packed | None], shape: tuple[int, int]) -> IouSpread | None:
    jumps: list[float] = []
    before: Matte | None = None
    for each in found:
        now = None if each is None else unpack(each, shape)
        if before is not None and now is not None:
            jumps.append(overlap(before, now))
        before = now
    if not jumps:
        return None
    return IouSpread(
        median=round(float(np.median(jumps)), 3),
        p10=round(float(np.percentile(jumps, 10)), 3),
    )


def _pixels(buffer: Any) -> NDArray[np.uint8]:
    import Quartz

    Quartz.CVPixelBufferLockBaseAddress(buffer, 1)
    try:
        width = Quartz.CVPixelBufferGetWidth(buffer)
        height = Quartz.CVPixelBufferGetHeight(buffer)
        row = Quartz.CVPixelBufferGetBytesPerRow(buffer)
        base = Quartz.CVPixelBufferGetBaseAddress(buffer)
        rows = np.frombuffer(base.as_buffer(row * height), np.uint8).reshape(
            height, row
        )
        return rows[:, :width].copy()
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(buffer, 1)


def _results(request: Any, picture: NDArray[np.uint8]) -> Any:
    # Imported here because they take long to load.
    import Vision

    handler = Vision.VNImageRequestHandler.alloc()
    handler = handler.initWithCGImage_options_(cg_image(picture), None)
    done, error = handler.performRequests_error_([request], None)
    if not done:
        raise RuntimeError(f"Apple Vision failed: {error}")
    return request.results()


def _person_matte(picture: NDArray[np.uint8], quality: str) -> list[Matte]:
    import Quartz
    import Vision

    request = Vision.VNGeneratePersonSegmentationRequest.alloc()
    request = request.initWithCompletionHandler_(None)
    level = f"VNGeneratePersonSegmentationRequestQualityLevel{quality.title()}"
    request.setQualityLevel_(getattr(Vision, level))
    request.setOutputPixelFormat_(Quartz.kCVPixelFormatType_OneComponent8)
    found = _results(request, picture)
    if not found:
        return []
    height, width, _ = picture.shape
    chance = _pixels(found[0].pixelBuffer())
    matte = cv2.resize(chance, (width, height), interpolation=cv2.INTER_LINEAR) > HALF
    return [matte] if matte.any() else []


def _instance_mattes(picture: NDArray[np.uint8]) -> list[Matte]:
    import Vision

    request = Vision.VNGenerateForegroundInstanceMaskRequest.alloc()
    request = request.initWithCompletionHandler_(None)
    found = _results(request, picture)
    if not found:
        return []
    height, width, _ = picture.shape
    labels = _pixels(found[0].instanceMask())
    scaled = cv2.resize(labels, (width, height), interpolation=cv2.INTER_NEAREST)
    return [scaled == each for each in np.unique(scaled) if each]


def mattes_in(
    pictures: Iterable[NDArray[np.uint8]], of: Of, quality: str
) -> Iterator[list[Matte]]:
    import objc

    for picture in pictures:
        with objc.autorelease_pool():
            if of is Of.people:
                yield _person_matte(picture, quality)
            else:
                yield _instance_mattes(picture)


def rounded(seconds: Seconds) -> Seconds:
    return round(float(seconds), TIME_DIGITS)


def first_frame_from(seconds: Seconds, rate: float) -> int:
    return ceil((seconds - TIME_EPSILON) * rate)


def frame_range(start: Seconds, end: Seconds, rate: float) -> tuple[int, int]:
    first = first_frame_from(start, rate)
    return first, first_frame_from(end, rate) - first


def frame_at_or_before(seconds: Seconds, rate: float) -> int:
    return floor((seconds + TIME_EPSILON) * rate)


# After `-ss seek`, ffmpeg starts at the first proxy frame at or after the seek, and its
# `fps` filter shows in each reel slot the latest frame whose time rounds to that slot or
# before.
def picture_frame(slot: int, seek: Seconds, rate: float, fps: float) -> int:
    return frame_shown(seek, seek + (slot + 0.5) / fps, rate)


def frame_shown(seek: Seconds, due: Seconds, rate: float) -> int:
    return max(first_frame_from(seek, rate), first_frame_from(due, rate) - 1)


def cut_out_size(video: Video) -> tuple[int, int]:
    return fit(video.width, video.height, SUBJECT_EDGE)


def pictures_of(
    proxy: Path,
    size: tuple[int, int],
    first: int,
    total: int,
    rate: float,
    pix_fmt: PixelFormat = "rgb24",
    resample: bool = False,
    chunk_frames: int | None = None,
) -> Iterator[NDArray[np.uint8]]:
    width, height = size
    per_chunk = chunk_frames or max(1, round(CHUNK_SECONDS * rate))
    steady = f"fps={rate:g}:round=up:start_time=0," if resample else ""
    scale = f"{steady}scale={width}:{height}:flags=area"
    raw = ["-vf", scale, "-pix_fmt", pix_fmt, "-f", "rawvideo"]
    for done in range(0, total, per_chunk):
        count = min(per_chunk, total - done)
        part = ["-ss", f"{(first + done) / rate:.6f}", "-t", f"{count / rate:.6f}"]
        data = run_tool("ffmpeg", *part, "-i", proxy, *raw)
        pictures = np.frombuffer(data, np.uint8).reshape(
            -1, height, width, CHANNELS[pix_fmt]
        )
        yield from pictures[:count]
        if len(pictures) < count:
            return


def sam_point(target: Target, settings: CutoutsSettings) -> Point | None:
    if target.of is Of.things and settings.engine == "sam":
        return target.at
    return None


def _engine_key(target: Target, settings: CutoutsSettings) -> list[Any]:
    if sam_point(target, settings) is None:
        engine: list[Any] = ["vision", settings.quality, settings.follow, settings.fill]
    else:
        revision = sam.model_list().revision
        engine = ["sam", revision, settings.detail, target.guess.value]
        engine += [target.also, target.without]
    return [*engine, settings.steady]


def cache_path(
    folder: Folder,
    proxy: Path,
    start: Seconds,
    end: Seconds,
    target: Target,
    settings: CutoutsSettings,
) -> Path:
    stat = proxy.stat()
    wanted = [
        FORMAT_VERSION,
        proxy.name,
        stat.st_size,
        stat.st_mtime_ns,
        rounded(start),
        rounded(end),
        target.of.value,
        target.at,
        _engine_key(target, settings),
    ]
    name = f"{short_fingerprint(wanted, 24)}.npz"
    return cutout_checks.masks_folder(folder) / name


def save(
    path: Path, kept: list[Packed | None], shape: tuple[int, int], report: CutoutsReport
) -> None:
    empty = np.zeros(ceil(shape[0] * shape[1] / 8), np.uint8)
    bits = np.stack([empty if each is None else each for each in kept])
    present = np.array([each is not None for each in kept])
    _write_npz(
        path,
        bits=bits,
        present=present,
        shape=np.array(shape),
        fps=report.fps,
        start=report.start,
        report=report.model_dump_json(),
    )


def save_no_subject(path: Path, message: str) -> None:
    _write_npz(path, no_subject=message)


def _write_npz(path: Path, **arrays: Any) -> None:
    out = io.BytesIO()
    np.savez_compressed(out, **arrays)
    refuse_links(path)
    replace_file(path, out.getvalue())


class SavedCutouts(NamedTuple):
    bits: Packed
    present: NDArray[np.bool_]
    shape: tuple[int, int]
    fps: float
    start: Seconds

    def number_of(self, proxy_frame: int) -> int:
        number = proxy_frame - round(self.start * self.fps)
        return min(max(0, number), len(self.present) - 1)

    def matte(self, number: int) -> NDArray[np.uint8]:
        if not self.present[number]:
            return np.zeros(self.shape, np.uint8)
        return unpack(self.bits[number], self.shape) * np.uint8(255)


def load_saved(path: Path) -> SavedCutouts:
    with np.load(path) as saved:
        height, width = (int(each) for each in saved["shape"])
        return SavedCutouts(
            saved["bits"],
            saved["present"],
            (height, width),
            float(saved["fps"]),
            float(saved["start"]),
        )


def resized(
    matte: NDArray[np.uint8],
    size: tuple[int, int],
    interpolation: int = cv2.INTER_NEAREST,
) -> NDArray[np.uint8]:
    if matte.shape == (size[1], size[0]):
        return matte
    return np.asarray(cv2.resize(matte, size, interpolation=interpolation), np.uint8)


def grown_matte(matte: NDArray[np.uint8], by: Fraction) -> NDArray[np.uint8]:
    reach = round(abs(by) * matte.shape[0])
    if not reach:
        return matte
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1,) * 2)
    change = cv2.dilate if by > 0 else cv2.erode
    return np.asarray(change(matte, disc.astype(np.uint8)), np.uint8)


# Measured on slanted edges, 640 px cut-outs enlarged 3 to 11 times for a 1080x1920 or 4K
# reel: a quarter to a third of the steps is left, and more where an edge is nearly
# upright or level. More blur loses parts that are 2 px thin.
EDGE_SIGMA = 1
EDGE_CONTRAST = 2


def smooth_edged(matte: NDArray[np.uint8]) -> NDArray[np.uint8]:
    blurred = cv2.GaussianBlur(
        matte, (0, 0), EDGE_SIGMA, borderType=cv2.BORDER_REPLICATE
    )
    keeps_mid_grey = 255 * (1 - EDGE_CONTRAST) / 2
    return np.asarray(
        cv2.addWeighted(blurred, EDGE_CONTRAST, blurred, 0, keeps_mid_grey), np.uint8
    )


EDGE_TILE_OF_HEIGHT = 0.1
# Measured on a giraffe clip, 854x1280. The rim cut drops the faint band that mixes in the
# old background.
GUIDE_RADIUS_OF_HEIGHT = 8 / 1280
GUIDE_BLUR_OF_HEIGHT = 2 / 1280
EDGE_BAND_OF_HEIGHT = 6 / 1280
GUIDE_FLATNESS = 1e-4
MIXED_RIM, SOLID_FROM = 0.15, 0.9


def guided_edge(
    matte: NDArray[np.uint8], picture: NDArray[np.uint8]
) -> NDArray[np.uint8]:
    height = matte.shape[0]
    reach, band_reach = (
        max(1, round(part * height))
        for part in (GUIDE_RADIUS_OF_HEIGHT, EDGE_BAND_OF_HEIGHT)
    )
    covered = (matte > HALF).astype(np.uint8)
    square = np.ones((2 * band_reach + 1,) * 2, np.uint8)
    band = np.asarray(
        cv2.dilate(covered, square) - cv2.erode(covered, square), np.uint8
    )
    blur = GUIDE_BLUR_OF_HEIGHT * height
    margin = 2 * reach + ceil(4 * blur)
    out = covered * np.uint8(255)
    tile_side = max(1, round(EDGE_TILE_OF_HEIGHT * height))
    for rows, columns in _tiles_around(band, tile_side):
        window = (_widened(rows, margin), _widened(columns, margin))
        start = cv2.GaussianBlur(matte[window].astype(np.float32) / 255, (0, 0), blur)
        colours = picture[window].astype(np.float32) / 255
        followed = _colour_guided(colours, np.asarray(start, np.float32), reach)
        stretched = np.clip(
            (followed - MIXED_RIM) / (SOLID_FROM - MIXED_RIM), 0, 1
        ).astype(np.float32)
        in_window = tuple(
            slice(part.start - whole.start, part.stop - whole.start)
            for part, whole in zip((rows, columns), window, strict=True)
        )
        in_band = band[rows, columns] > 0
        out[rows, columns][in_band] = np.round(
            stretched[in_window][in_band] * 255
        ).astype(np.uint8)
    thin = _too_thin_to_follow(covered, square)
    out[thin] = np.maximum(out[thin], matte[thin])
    return out


def _too_thin_to_follow(
    covered: NDArray[np.uint8], square: NDArray[np.uint8]
) -> NDArray[np.bool_]:
    opened = cv2.morphologyEx(covered, cv2.MORPH_OPEN, square)
    return np.asarray(covered > opened)


def _tiles_around(
    band: NDArray[np.uint8], side: int
) -> Iterator[tuple["slice[int, int, None]", "slice[int, int, None]"]]:
    for top in range(0, band.shape[0], side):
        for left in range(0, band.shape[1], side):
            tile = band[top : top + side, left : left + side]
            x, y, wide, high = cv2.boundingRect(tile)
            if wide:
                yield (
                    slice(top + y, top + y + high),
                    slice(left + x, left + x + wide),
                )


def _widened(part: "slice[int, int, None]", by: int) -> "slice[int, int, None]":
    return slice(max(part.start - by, 0), part.stop + by)


def _window_mean(values: Floats, reach: int) -> Floats:
    side = (2 * reach + 1,) * 2
    mean = cv2.boxFilter(values, -1, side, borderType=cv2.BORDER_REFLECT)
    return np.asarray(mean, np.float32)


def _colour_guided(colours: Floats, alpha: Floats, reach: int) -> Floats:
    mean_colour = _window_mean(colours, reach)
    mean_alpha = _window_mean(alpha, reach)
    with_alpha = _window_mean(colours * alpha[..., None], reach)
    with_alpha -= mean_colour * mean_alpha[..., None]
    squares = _window_mean(colours * colours, reach) - mean_colour * mean_colour
    red, green, blue = (mean_colour[..., each] for each in range(3))
    crossed = colours * colours[..., [1, 2, 0]]
    crosses = _window_mean(crossed, reach) - mean_colour * mean_colour[..., [1, 2, 0]]
    slope = _solved_symmetric(
        (squares + GUIDE_FLATNESS, crosses),
        (with_alpha[..., each] for each in range(3)),
    )
    offset = mean_alpha - slope[0] * red - slope[1] * green - slope[2] * blue
    followed = _window_mean(offset, reach)
    followed += (_window_mean(np.dstack(slope), reach) * colours).sum(-1)
    return followed


def _solved_symmetric(
    matrix: tuple[Floats, Floats],
    wanted: Iterable[Floats],
) -> tuple[Floats, Floats, Floats]:
    diagonal, others = matrix
    s00, s11, s22 = (diagonal[..., each] for each in range(3))
    s01, s12, s02 = (others[..., each] for each in range(3))
    first, second, third = wanted
    low10, low20 = s01 / s00, s02 / s00
    pivot1 = s11 - low10 * s01
    low21 = (s12 - low20 * s01) / pivot1
    pivot2 = s22 - low20 * s02 - low21 * low21 * pivot1
    second = second - low10 * first
    third = third - low20 * first - low21 * second
    x2 = third / pivot2
    x1 = second / pivot1 - low21 * x2
    x0 = first / s00 - low10 * x1 - low20 * x2
    return x0, x1, x2


@cache
def _hashed(path: Path, modified: int, size: int) -> str:
    return file_hash(path)


def cut_out_hash(path: Path) -> str:
    found = path.stat()
    return _hashed(path, found.st_mtime_ns, found.st_size)


def cutout_inputs(folder: Folder) -> str:
    return fingerprint([FORMAT_VERSION, folder_settings(folder).cutouts.model_dump()])


def cutouts_command(clip: str, start: Seconds, end: Seconds, target: Target) -> str:
    words = [
        f"pmag cutouts {clip} --start {_plain(rounded(start))}",
        f"--end {_plain(rounded(end))} --of {target.of.value}",
    ]
    if target.at:
        words.append(f"--at {_point(target.at)}")
    if target.guess is not Guess.best:
        words.append(f"--guess {target.guess.value}")
    words += [f"--also {_point(each)}" for each in target.also]
    words += [f"--without {_point(each)}" for each in target.without]
    return " ".join(words)


def _point(point: Point) -> str:
    return f"{point[0]},{point[1]}"


def _plain(seconds: Seconds) -> str:
    return f"{seconds:.6f}".rstrip("0").rstrip(".")


class Located(NamedTuple):
    video: Video
    start: Seconds
    end: Seconds
    proxy: Path
    rate: float
    path: Path


def clip_video(folder: Folder, clip: str) -> Video:
    return moving_video(clip_file(folder, clip))


def proxy_rate(folder: Folder, clip: str) -> float:
    return proxy_fps(folder, clip_file(folder, clip))


def clip_file(folder: Folder, clip: str) -> File:
    files = {file.clip: file for file in clips(folder)}
    if clip not in files:
        raise UserError(f"{clip} isn't a clip. Fix: {clip_fix(files)}")
    return files[clip]


def _located(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds | None,
    target: Target,
    shorter_fix: str,
) -> Located:
    file = clip_file(folder, clip)
    video = moving_video(file)
    start, end = clamp_range(
        start, end, video.duration, "no cut-out", clip, shorter_fix
    )
    rate = proxy_fps(folder, file)
    if frame_range(start, end, rate)[1] < 1:
        raise UserError(
            f"{clip} {start:g}-{end:g} s is shorter than one frame ({1 / rate:.3f} s). "
            f"Fix: {shorter_fix}"
        )
    proxy = ready_proxy(folder, file)
    settings = folder_settings(folder).cutouts
    _refuse_unread_by_sam(target, settings)
    path = cache_path(folder, proxy, start, end, target, settings)
    return Located(video, start, end, proxy, rate, path)


def _refuse_unread_by_sam(target: Target, settings: CutoutsSettings) -> None:
    if sam_point(target, settings) is not None:
        return
    used = {
        f"--guess {target.guess.value}": target.guess is not Guess.best,
        "--also": bool(target.also),
        "--without": bool(target.without),
    }
    if given := ", ".join(flag for flag, is_used in used.items() if is_used):
        raise UserError(
            f"Only the SAM model reads {given}, so it needs --of things, a point and "
            f"cutouts.engine sam. Fix: leave {given} out, or give those "
            "(pmag set-folder cutouts.engine=sam)"
        )


def _saved_report(path: Path) -> CutoutsReport:
    with np.load(path) as saved:
        if "no_subject" in saved:
            raise NoSubject(str(saved["no_subject"]))
        return CutoutsReport.model_validate_json(str(saved["report"]))


def saved_cutouts(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds,
    target: Target,
    shorter_fix: str = LAND_EARLIER_FIX,
    afterwards: str = "render again",
) -> Path:
    found = _located(folder, clip, start, end, target, shorter_fix)
    named = f"{clip} {found.start:g}-{found.end:g} s"
    command = cutouts_command(clip, found.start, found.end, target)
    if not found.path.exists():
        raise UserError(
            f"{named} has no saved cut-out. Fix: on a Mac, run {command}, "
            f"then {afterwards}"
        )
    _saved_report(found.path)
    cutout_checks.require_good(folder, found.path.stem, named, command, afterwards)
    return found.path


def _write_pictures(
    pictures: Iterable[NDArray[np.uint8]], path: Path, total: int, size: tuple[int, int]
) -> int:
    width, height = size
    written = np.lib.format.open_memmap(
        path, "w+", np.uint8, (total, height, width, CHANNELS["rgb24"])
    )
    count = 0
    for count, each in enumerate(pictures, 1):
        written[count - 1] = each
    written.flush()
    return count


def _sam_mattes(
    folder: Folder,
    pictures: Iterable[NDArray[np.uint8]],
    size: tuple[int, int],
    total: int,
    target: Target,
    settings: CutoutsSettings,
) -> list[Packed | None]:
    with tempfile.TemporaryDirectory(prefix="pmag-cut-") as made:
        scratch = Path(made)
        frames = scratch / "frames.npy"
        count = _write_pictures(pictures, frames, total, size)
        if not count:
            return []
        limits = folder_settings(folder).health
        assert target.at
        points = (target.at, *target.also, *target.without)
        labels = (1,) * (1 + len(target.also)) + (0,) * len(target.without)
        return sam.cut_out(
            frames,
            count,
            points,
            labels,
            target.guess,
            settings.detail,
            scratch,
            limits,
        )


def _steadied(
    found: Located,
    size: tuple[int, int],
    first: int,
    kept: list[Packed | None],
    seconds: Seconds,
) -> list[Packed | None]:
    total, rate = len(kept), found.rate
    pictures = pictures_of(found.proxy, size, first, total, rate, "gray")
    reach = round(seconds * rate)
    return steadied(
        (each[..., 0] for each in pictures), kept, (size[1], size[0]), reach
    )


def clip_cutouts(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds | None,
    target: Target,
) -> CutoutsReport:
    if sys.platform != "darwin":
        raise UserError("Cut-outs need a Mac (Apple Vision).")
    found = _located(folder, clip, start, end, target, "change --start or --end.")
    if found.path.exists():
        return _saved_report(found.path)
    settings = folder_settings(folder).cutouts
    first, total = frame_range(found.start, found.end, found.rate)
    size = cut_out_size(found.video)
    pictures = pictures_of(found.proxy, size, first, total, found.rate)
    point = sam_point(target, settings)
    if point is not None:
        sam.check_ready()
        kept = _sam_mattes(folder, pictures, size, total, target, settings)
    else:
        kept = follow(
            mattes_in(pictures, target.of, settings.quality),
            target.at,
            settings.follow,
            settings.fill,
        )
    kept = _steadied(found, size, first, kept, settings.steady)
    filled, count = (kept, 0) if point else fill_gaps(kept, settings.fill)
    shape = (size[1], size[0])
    try:
        report = report_of(
            kept,
            filled,
            shape,
            count,
            found.rate,
            clip=clip,
            start=rounded(first / found.rate),
            end=found.end,
            of=target.of,
            path=str(found.path.relative_to(folder.root)),
            fix=NO_SUBJECT_FIX if point is None else NO_SAM_SUBJECT_FIX,
        )
    except NoSubject as refusal:
        save_no_subject(found.path, str(refusal))
        raise
    save(found.path, filled, shape, report)
    return report
