import io
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from itertools import batched
from math import ceil, floor
from pathlib import Path
from typing import Any, Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import cutout_checks, sam, standout, subjects, timing
from pocketmagpie.analyse import CHUNK_SECONDS, SUBJECT_EDGE
from pocketmagpie.framing import Box, cg_image
from pocketmagpie.layers import made_by_one_thread
from pocketmagpie.machine_budget import processors_of_this_machine
from pocketmagpie.presets import fit
from pocketmagpie.proxies import clips, proxy_fps, ready_proxy
from pocketmagpie.sam import Guess
from pocketmagpie.scan import File, Video, moving_video
from pocketmagpie.scan import clip_video as video_or_photo
from pocketmagpie.state import (
    CutoutMade,
    CutoutModel,
    CutoutNotReady,
    CutoutsSettings,
    EveryFrameReason,
    Folder,
    FoundBy,
    Fraction,
    HealthSettings,
    Seconds,
    State,
    UserError,
    clamp_range,
    clip_fix,
    file_hash,
    fingerprint,
    folder_settings,
    note_cutout,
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
NEEDS_SUBJECT_FINDER = (
    "Cutting out people, or a thing that no point names, needs the subject finder. "
    f"Fix: run: {subjects.FETCH_COMMAND}"
)
HALF = 127
TIME_EPSILON = 1e-6
TIME_DIGITS = 6
PLACE_DIGITS = 6
ALONG_VERSION = 3
# The model draws its cut-outs about 5 pixels coarse at 640 on the long edge, which rounds
# the corners of a roof. Guided filters with these numbers brought them back to the edge
# seen in the picture, on the sails of the Sydney Opera House.
ALONG_EDGE = 1280
ALONG_REACHES = (1 / 128, 1 / 160, 1 / 256)
ALONG_LEAST_FIT = 0.4
PICTURES_A_THREAD_SO_A_LONG_CLIP_IS_NEVER_ALL_IN_MEMORY = 4
# Lower follows noise in the colours, so the edge trembles: ten cut-outs from real clips changed
# a tenth more from frame to frame at 1e-5.
ALONG_FLAT_AREAS = 4e-4
LEFT_OUT_HEIGHTS = 1 / 160

Point = tuple[float, float]
PixelFormat = Literal["rgb24", "gray"]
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
    every_frame: bool = False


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


def _deepest_inside(matte: Matte) -> Point:
    height, width = matte.shape
    framed = np.pad(matte.astype(np.uint8), 1)
    depth = cv2.distanceTransform(framed, cv2.DIST_L2, 5)[1:-1, 1:-1]
    row, column = divmod(int(depth.argmax()), width)
    return round((column + 0.5) / width, 3), round((row + 0.5) / height, 3)


def _box_and_a_point_on(matte: Matte) -> str:
    x, y = _deepest_inside(matte)
    return f"{box_of(matte)} at {x:g},{y:g}"


def pick(candidates: Sequence[Matte], at: Point | None) -> Matte:
    found = _under(candidates, at)
    if found is not None:
        return found
    assert at
    boxes = "; ".join(
        f"{n}: {_box_and_a_point_on(each)}" for n, each in enumerate(candidates, 1)
    )
    raise UserError(
        f"Nothing is at {at[0]:g},{at[1]:g} on the first frame with a subject. "
        f"Found (left, top, width, height as parts of the frame) {boxes}. "
        "A box can hold gaps, such as between two people. Fix: give the point named "
        "after a box, or leave --at out."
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
    due = timing.last_moment_shown(slot / fps, (slot + 1) / fps, fps)
    return frame_shown(seek, seek + due, rate)


def last_picture(video: Video, rate: float) -> int:
    return max(0, first_frame_from(video.duration, rate) - 1)


def held_picture(video: Video, seek: Seconds, rate: float, fps: float) -> int:
    return min(picture_frame(0, seek, rate, fps), last_picture(video, rate))


def span_of_picture(number: int, rate: float) -> tuple[Seconds, Seconds]:
    return rounded(number / rate), rounded((number + 1) / rate)


def frame_shown(seek: Seconds, due: Seconds, rate: float) -> int:
    return max(first_frame_from(seek, rate), first_frame_from(due, rate) - 1)


def place_due(due: Seconds, rate: float) -> float:
    return round(max(0, due * rate), PLACE_DIGITS)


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
) -> Iterator[NDArray[np.uint8]]:
    width, height = size
    per_chunk = max(1, round(CHUNK_SECONDS * rate))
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


def _engine_key(
    target: Target, settings: CutoutsSettings, finder: bool = False
) -> list[Any]:
    if sam_point(target, settings) is None and finder:
        revisions = [subjects.model_list().revision, sam.model_list().revision]
        engine: list[Any] = ["dfine+sam2", *revisions, settings.follow]
        engine += [settings.fill]
    elif sam_point(target, settings) is None:
        engine = ["vision", settings.quality, settings.follow, settings.fill]
    else:
        revision = sam.model_list(settings.model).revision
        engine = ["sam", revision, settings.detail, target.guess.value]
        engine += [target.also, target.without]
    return [*engine, settings.steady]


def _takes_standout(target: Target) -> bool:
    return target.of is Of.things and target.at is None and standout.usable()


def _standout_key(target: Target, settings: CutoutsSettings) -> list[Any]:
    fallback = _engine_key(target, settings, finder=True)
    return ["birefnet", standout.model_list().revision, settings.detail, *fallback]


def _follows_from_first_frame(target: Target) -> bool:
    return (
        sys.platform != "darwin"
        and target.of is Of.people
        and target.at is not None
        and not target.every_frame
    )


def _followed_key(target: Target, settings: CutoutsSettings) -> list[Any]:
    fallback = _engine_key(target, settings, finder=True)
    return ["first_frame", sam.model_list().revision, settings.detail, *fallback]


def cache_path(
    folder: Folder,
    proxy: Path,
    start: Seconds,
    end: Seconds,
    target: Target,
    settings: CutoutsSettings,
) -> Path:
    made = (folder, proxy, start, end, target)
    vision_or_sam = _keyed_path(*made, _engine_key(target, settings))
    if (
        sys.platform == "darwin"
        or sam_point(target, settings)
        or vision_or_sam.exists()
    ):
        return vision_or_sam
    if _takes_standout(target):
        return _keyed_path(*made, _standout_key(target, settings))
    searched = _keyed_path(*made, _engine_key(target, settings, finder=True))
    if not _follows_from_first_frame(target):
        return searched
    followed = _keyed_path(*made, _followed_key(target, settings))
    return searched if searched.exists() and not followed.exists() else followed


def _keyed_path(
    folder: Folder,
    proxy: Path,
    start: Seconds,
    end: Seconds,
    target: Target,
    engine_key: list[Any],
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
        engine_key,
    ]
    name = f"{short_fingerprint(wanted, 24)}.npz"
    return cutout_checks.masks_folder(folder) / name


def save(
    path: Path,
    kept: list[Packed | None],
    shape: tuple[int, int],
    report: CutoutsReport,
    **more: Any,
) -> None:
    _write_mattes(
        path,
        kept,
        shape,
        report.fps,
        report.start,
        report=report.model_dump_json(),
        **more,
    )


def _write_mattes(
    path: Path,
    kept: list[Packed | None],
    shape: tuple[int, int],
    fps: float,
    start: Seconds,
    **more: Any,
) -> None:
    empty = np.zeros(ceil(shape[0] * shape[1] / 8), np.uint8)
    _write_npz(
        path,
        bits=np.stack([empty if each is None else each for each in kept]),
        present=np.array([each is not None for each in kept]),
        shape=np.array(shape),
        fps=fps,
        start=start,
        **more,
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

    def number_of(self, place: float) -> float:
        number = place - round(self.start * self.fps)
        last = len(self.present) - 1
        is_made_beside_them = -1 < number < last + 1 and number % 1
        return number if is_made_beside_them else min(max(0, number), last)

    def present_at(self, number: float) -> bool:
        return bool(self.present[self._nearest(number)])

    def neighbours(self, number: float) -> tuple[int, int, float] | None:
        low = min(max(0, floor(number)), len(self.present) - 2)
        if low < 0 or not number % 1 or not self.present[low : low + 2].all():
            return None
        return low, low + 1, number - low

    def matte(self, number: float) -> NDArray[np.uint8]:
        if found := self.neighbours(number):
            low, high, share = found
            return shape_between(self._whole(low), self._whole(high), share)
        return self._whole(self._nearest(number))

    def matte_at(self, place: float) -> NDArray[np.uint8]:
        return self.matte(self.number_of(place))

    def _nearest(self, number: float) -> int:
        return min(max(0, floor(number + 0.5)), len(self.present) - 1)

    def _whole(self, number: int) -> NDArray[np.uint8]:
        if not self.present[number]:
            return np.zeros(self.shape, np.uint8)
        return unpack(self.bits[number], self.shape) * np.uint8(255)


def shape_between(
    before: NDArray[np.uint8], after: NDArray[np.uint8], share: float
) -> NDArray[np.uint8]:
    near = before if share < 0.5 else after
    if _is_flat(before) or _is_flat(after):
        return near
    ways = [_middle_of(after) - _middle_of(before), np.zeros(2)]
    ways.append(_middle_of(_largest_part(after)) - _middle_of(_largest_part(before)))
    if not 0 <= share <= 1:
        way = max(
            ways,
            key=lambda way: np.count_nonzero(_moved(before, way) & (after > 127)),
        )
        beyond = share if share < 0 else share - 1
        return np.asarray(_moved(near, way * beyond) * np.uint8(255))
    moved = [
        (_moved(before, way * share), _moved(after, way * (share - 1))) for way in ways
    ]
    one, other = max(
        (pair for pair in moved if not any(map(_is_flat, pair))),
        key=lambda pair: np.count_nonzero(pair[0] & pair[1]),
    )
    from_one, from_other = _signed_distances(one), _signed_distances(other)
    distance = from_one + (from_other - from_one) * share
    found = np.asarray(np.clip(127.5 + 127.5 * distance, 0, 255), np.uint8)
    found[_parts_left_out(one if share < 0.5 else other, distance >= 0)] = 255
    return found


def _is_flat(matte: NDArray[Any]) -> bool:
    return bool(matte.min() == matte.max())


def _middle_of(matte: NDArray[np.uint8]) -> NDArray[np.float64]:
    found = cv2.moments(matte, binaryImage=True)
    return np.array([found["m10"], found["m01"]]) / found["m00"]


def _largest_part(matte: NDArray[np.uint8]) -> NDArray[np.uint8]:
    _, labels, stats, _ = cv2.connectedComponentsWithStats(matte)
    return np.asarray(labels == 1 + stats[1:, cv2.CC_STAT_AREA].argmax(), np.uint8)


def _parts_left_out(
    near: NDArray[np.bool_], drawn: NDArray[np.bool_]
) -> NDArray[np.bool_]:
    reach = LEFT_OUT_HEIGHTS * near.shape[0]
    side = 6 * round(reach) + 1
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (side, side))
    thick = cv2.morphologyEx(near.astype(np.uint8), cv2.MORPH_OPEN, disc) > 0
    labels = cv2.connectedComponents(near.astype(np.uint8))[1]
    apart = ~np.isin(labels, np.unique(labels[drawn & near]))
    left_out = near & ~drawn & (~thick | apart)
    far = left_out & (_signed_distances(drawn) < -reach)
    if not far.any():
        return np.asarray(far)
    return np.asarray(left_out & (_signed_distances(far) > -2 * reach))


def _moved(matte: NDArray[np.uint8], by: NDArray[np.float64]) -> NDArray[np.bool_]:
    shift = np.array([[1, 0, by[0]], [0, 1, by[1]]])
    moved = cv2.warpAffine(
        matte,
        shift,
        matte.shape[::-1],
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return np.asarray(moved > 127)


def _signed_distances(inside: NDArray[np.bool_]) -> NDArray[np.float32]:
    within, outside = (
        cv2.distanceTransform(each.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        for each in (inside, ~inside)
    )
    return np.asarray(within - outside, np.float32)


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


def load_along_the_picture(path: Path, proxy: Path, video: Video) -> SavedCutouts:
    rough = load_saved(path)
    key = short_fingerprint([ALONG_VERSION, cut_out_hash(path), proxy.name], 24)
    along_path = path.with_name(f"along-{key}.npz")
    with made_by_one_thread(along_path) as is_made:
        if not is_made:
            _follow_the_picture(rough, proxy, video, along_path)
    return load_saved(along_path)


def _follow_the_picture(
    rough: SavedCutouts, proxy: Path, video: Video, along_path: Path
) -> None:
    size = fit(video.width, video.height, ALONG_EDGE)
    first, total = round(rough.start * rough.fps), len(rough.present)
    pictures = enumerate(pictures_of(proxy, size, first, total, rough.fps))

    def followed(numbered: tuple[int, NDArray[np.uint8]]) -> Packed | None:
        number, picture = numbered
        found = along_the_picture(rough.matte(number), picture)
        return np.packbits(found) if found.any() else None

    threads = processors_of_this_machine()
    kept: list[Packed | None] = []
    with ThreadPoolExecutor(threads) as pool:
        few = threads * PICTURES_A_THREAD_SO_A_LONG_CLIP_IS_NEVER_ALL_IN_MEMORY
        for some in batched(pictures, few):
            kept += pool.map(followed, some)
    _write_mattes(along_path, kept, (size[1], size[0]), rough.fps, rough.start)


def along_the_picture(
    matte: NDArray[np.uint8], picture: NDArray[np.uint8]
) -> NDArray[np.bool_]:
    height, width, _ = picture.shape
    enlarged = cv2.resize(matte, (width, height), interpolation=cv2.INTER_LINEAR)
    inside = np.asarray(enlarged / np.float32(255), np.float32)
    reaches = [max(1, round(reach * max(height, width))) for reach in ALONG_REACHES]
    found = np.asarray(inside > 0.5)
    box = _box_round_the_edge(inside, 2 * (sum(reaches) + max(reaches)))
    if box is None:
        return found
    colours = np.asarray(picture[box] / np.float32(255), np.float32)
    near = inside[box]
    products = colours[..., _FIRST] * colours[..., _SECOND]
    for reach in reaches:
        near = np.asarray(_guided(near, colours, products, reach) > 0.5, np.float32)
    found[box] = near > 0
    return found


_FIRST, _SECOND = np.triu_indices(3)


def _summed(channels: NDArray[np.float32]) -> NDArray[np.float32]:
    ones = np.ones((1, 3), np.float32)
    return np.asarray(cv2.transform(channels, ones), np.float32)


def _varies(values: NDArray[np.float32], side: int) -> NDArray[np.bool_]:
    window = np.ones((side, side), np.uint8)
    return np.asarray(cv2.dilate(values, window) != cv2.erode(values, window))


def _box_round_the_edge(
    inside: NDArray[np.float32], margin: int
) -> tuple[slice, slice] | None:
    edge = _varies(inside, 3)
    if not edge.any():
        return None
    left, top, wide, high = cv2.boundingRect(edge.astype(np.uint8))
    return (
        slice(max(0, top - margin), top + high + margin),
        slice(max(0, left - margin), left + wide + margin),
    )


def _guided(
    inside: NDArray[np.float32],
    colours: NDArray[np.float32],
    products: NDArray[np.float32],
    reach: int,
) -> NDArray[np.float32]:
    side = 2 * reach + 1

    def around(values: NDArray[np.float32]) -> NDArray[np.float32]:
        return np.asarray(cv2.boxFilter(values, -1, (side, side)), np.float32)

    mean_colour, mean_inside = around(colours), around(inside)
    together = (
        around(colours * inside[..., None]) - mean_colour * mean_inside[..., None]
    )
    mixed = _varies(inside, side)
    means = mean_colour[mixed]
    covariances = around(products)[mixed] - means[:, _FIRST] * means[:, _SECOND]
    covariances[:, _FIRST == _SECOND] += ALONG_FLAT_AREAS
    follows_colour = np.zeros_like(colours)
    follows_colour[mixed] = _solved(covariances, together[mixed])
    otherwise = mean_inside - _summed(follows_colour * mean_colour)
    guided = _summed(around(follows_colour) * colours) + around(otherwise)
    inside_varies = around(inside * inside) - mean_inside**2 + ALONG_FLAT_AREAS
    fit_here = around(_summed(together * follows_colour)) / around(inside_varies)
    return np.asarray(np.where(fit_here > ALONG_LEAST_FIT, guided, inside), np.float32)


def _solved(
    upper_triangles: NDArray[np.float32], values: NDArray[np.float32]
) -> NDArray[np.float32]:
    a, b, c, d, e, f = upper_triangles.T.astype(np.float64)
    x, y, z = values.T.astype(np.float64)
    first, second, third = d * f - e * e, c * e - b * f, b * e - c * d
    fourth, fifth, sixth = a * f - c * c, b * c - a * e, a * d - b * b
    determinant = np.maximum(a * first + b * second + c * third, 1e-20)
    solved = np.stack(
        [
            first * x + second * y + third * z,
            second * x + fourth * y + fifth * z,
            third * x + fifth * y + sixth * z,
        ],
        axis=-1,
    )
    return np.asarray(solved / determinant[:, None], np.float32)


def resized(matte: NDArray[np.uint8], size: tuple[int, int]) -> NDArray[np.uint8]:
    if matte.shape == (size[1], size[0]):
        return matte
    shrinks = size[1] < matte.shape[0]
    way = cv2.INTER_AREA if shrinks else cv2.INTER_NEAREST
    return np.asarray(cv2.resize(matte, size, interpolation=way), np.uint8)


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


# Chosen on a giraffe, a balloon and a small bird, 1280 high: no rim of the old background
# is left, and the bird keeps the feathers of its wing tips.
MOST_BLUR_OF_HEIGHT = 2 / 1280
BLUR_OF_CUT_OUT_SIDE = 0.0045
CLEAR_BELOW, SOLID_ABOVE = 0.7, 0.98
# Longer than an eyelash, which looks ragged untrimmed.
POLE_LENGTH_OF_HEIGHT = 24 / 1280
POLE_FADES_IN_BETWEEN = 0.75, 1.25


def trimmed_and_soft(
    matte: NDArray[np.uint8], sized_by: NDArray[np.uint8]
) -> NDArray[np.uint8]:
    height = matte.shape[0]
    side = float(np.count_nonzero(sized_by > HALF)) ** 0.5
    sigma = min(MOST_BLUR_OF_HEIGHT * height, BLUR_OF_CUT_OUT_SIDE * side)
    if not sigma:
        return matte
    blurred = cv2.GaussianBlur(matte, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)
    steepness = 1 / (SOLID_ABOVE - CLEAR_BELOW)
    trimmed = cv2.addWeighted(
        blurred, steepness, blurred, 0, -255 * CLEAR_BELOW * steepness
    )
    near = np.ones((2 * ceil(2 * sigma) + 1,) * 2, np.uint8)
    lost = matte > cv2.dilate(trimmed, near)
    kept = _kept_by_length(lost, POLE_LENGTH_OF_HEIGHT * height)
    return np.rint(trimmed + kept * (matte.astype(np.float32) - trimmed)).astype(
        np.uint8
    )


def _kept_by_length(parts: Matte, length: float) -> NDArray[np.float32]:
    _, labels, stats, _ = cv2.connectedComponentsWithStats(parts.astype(np.uint8))
    sides = stats[:, [cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT]]
    longest = np.asarray(sides.max(axis=1) / length, np.float64)
    share = np.interp(longest, POLE_FADES_IN_BETWEEN, (0, 1)).astype(np.float32)
    return np.asarray(share[labels] * parts, np.float32)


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
    if target.every_frame:
        words.append("--every-frame")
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
    video = video_or_photo(file)
    if file.kind == "photo":
        start, end = 0, video.duration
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
    _refuse_every_frame_of_things(target)
    _refuse_unread_by_sam(target, settings)
    path = cache_path(folder, proxy, start, end, target, settings)
    return Located(video, start, end, proxy, rate, path)


def _refuse_every_frame_of_things(target: Target) -> None:
    if target.every_frame and target.of is not Of.people:
        raise UserError(
            "--every-frame is only for people. Fix: leave --every-frame out, or give "
            "--of people."
        )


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


def _taken_from_longer(folder: Folder, wanted: Located, target: Target) -> bool:
    if target.of is Of.things and target.at is None:
        return False
    for cutout in cutout_checks.judged_good(folder):
        path = cutout_checks.masks_folder(folder) / f"{cutout}.npz"
        if not path.exists() or not _cut_alike(path, folder, wanted, target):
            continue
        longer = load_saved(path)
        if part := _part_wanted(longer, wanted, target.at):
            _save_part(folder, wanted, longer, part, path)
            return True
    return False


def _cut_alike(path: Path, folder: Folder, wanted: Located, target: Target) -> bool:
    with np.load(path) as saved:
        if "asked_start" not in saved:
            return False
        start = float(saved["asked_start"])
        end = CutoutsReport.model_validate_json(str(saved["report"])).end
    settings = folder_settings(folder).cutouts
    return cache_path(folder, wanted.proxy, start, end, target, settings) == path


def _part_wanted(
    longer: SavedCutouts, wanted: Located, at: Point | None
) -> slice | None:
    first, total = frame_range(wanted.start, wanted.end, wanted.rate)
    skipped = first - round(longer.start * longer.fps)
    part = slice(skipped, skipped + total)
    if skipped < 0 or part.stop > len(longer.present):
        return None
    if not longer.present[part].any():
        return None
    if at and _under([longer.matte(skipped) > 0], at) is None:
        return None
    return part


def _save_part(
    folder: Folder, wanted: Located, longer: SavedCutouts, part: slice, path: Path
) -> None:
    whole = _saved_report(path)
    with np.load(path) as saved:
        was_found = saved["was_found"][part]
    bits = longer.bits[part]
    kept = _where(longer.present[part], bits)
    report = report_of(
        _where(was_found, bits),
        kept,
        longer.shape,
        int(np.count_nonzero(longer.present[part] & ~was_found)),
        longer.fps,
        clip=whole.clip,
        start=rounded(longer.start + part.start / longer.fps),
        end=wanted.end,
        of=whole.of,
        path=str(wanted.path.relative_to(folder.root)),
    )
    save(
        wanted.path,
        kept,
        longer.shape,
        report,
        asked_start=wanted.start,
        was_found=was_found,
        part_of=path.stem,
    )


def _where(shown: NDArray[np.bool_], bits: Packed) -> list[Packed | None]:
    return [each if is_shown else None for is_shown, each in zip(shown, bits)]


class Unjudged(NamedTuple):
    report: CutoutsReport
    at: Point | None


_unjudged: ContextVar[dict[str, Unjudged] | None] = ContextVar(
    "unjudged_cutouts", default=None
)


@contextmanager
def made_when_missing() -> Iterator[dict[str, Unjudged]]:
    found: dict[str, Unjudged] = {}
    token = _unjudged.set(found)
    try:
        yield found
    finally:
        _unjudged.reset(token)


type Turn = Callable[[Folder], AbstractContextManager[None]]


def _at_once(_: Folder) -> AbstractContextManager[None]:
    return nullcontext()


_turn: ContextVar[Turn] = ContextVar("turn_at_cutouts", default=_at_once)


@contextmanager
def made_in_turn(turn: Turn) -> Iterator[dict[str, Unjudged]]:
    found: dict[str, Unjudged] = {}
    turn_token = _turn.set(turn)
    unjudged_token = _unjudged.set(None if _unjudged.get() is None else found)
    try:
        yield found
    finally:
        _unjudged.reset(unjudged_token)
        _turn.reset(turn_token)


def note_unjudged(found: Mapping[str, Unjudged]) -> None:
    if (unjudged := _unjudged.get()) is not None:
        unjudged.update(found)


def saved_cutouts(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds,
    target: Target,
    shorter_fix: str = LAND_EARLIER_FIX,
    afterwards: str = "render again",
    photo_too: bool = False,
) -> Path:
    if not photo_too:
        clip_video(folder, clip)
    found = _located(folder, clip, start, end, target, shorter_fix)
    named = f"{clip} {found.start:g}-{found.end:g} s"
    command = cutouts_command(clip, found.start, found.end, target)
    unjudged = _unjudged.get()
    if not found.path.exists():
        with _turn.get()(folder), made_by_one_thread(found.path) as is_made:
            is_there = is_made or _taken_from_longer(folder, found, target)
            if not is_there and unjudged is not None:
                clip_cutouts(folder, clip, found.start, found.end, target)
    if not found.path.exists():
        point = sam_point(target, folder_settings(folder).cutouts)
        first = ""
        if sys.platform == "darwin":
            first = "on a Mac, "
        elif point is None and not subjects.installed():
            first = f"run {subjects.FETCH_COMMAND}, "
        raise CutoutNotReady(
            f"{named} has no saved cut-out. Fix: {first}run {command}, "
            f"then {afterwards}"
        )
    report = _saved_report(found.path)
    cutout = found.path.stem
    if unjudged is not None and cutout_checks.check_of(folder, cutout) is None:
        unjudged[cutout] = Unjudged(report, target.at)
    else:
        cutout_checks.require_good(folder, cutout, named, command, afterwards)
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
            model=settings.model,
        )


type MakeSeed = Callable[[Path, Path, Path, HealthSettings], bool]


def _followed_from_seed(
    folder: Folder,
    pictures: Iterable[NDArray[np.uint8]],
    size: tuple[int, int],
    total: int,
    detail: str,
    make_seed: MakeSeed,
) -> list[Packed | None] | None:
    with tempfile.TemporaryDirectory(prefix="pmag-cut-") as made:
        scratch = Path(made)
        frames, seed = scratch / "frames.npy", scratch / "seed.npy"
        count = _write_pictures(pictures, frames, total, size)
        if not count:
            return []
        limits = folder_settings(folder).health
        if not make_seed(frames, seed, scratch, limits):
            return None
        return sam.follow_seed(frames, count, seed, detail, scratch, limits)


def _people_at(at: Point, size: tuple[int, int]) -> MakeSeed:
    def make(frames: Path, seed: Path, scratch: Path, limits: HealthSettings) -> bool:
        first = subjects.mattes(frames, 1, limits)[0]
        people = _mattes_of(first, Of.people, (size[1], size[0]))
        if people:
            np.save(seed, pick(people, at))
        return bool(people)

    return make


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


def _finder_mattes(
    folder: Folder,
    pictures: Iterable[NDArray[np.uint8]],
    size: tuple[int, int],
    total: int,
    of: Of,
) -> Iterator[list[Matte]]:
    with tempfile.TemporaryDirectory(prefix="pmag-cut-") as made:
        frames = Path(made) / "frames.npy"
        count = _write_pictures(pictures, frames, total, size)
        if not count:
            return
        limits = folder_settings(folder).health
        found = subjects.mattes(frames, count, limits)
    shape = (size[1], size[0])
    for each in found:
        yield _mattes_of(each, of, shape)


def _mattes_of(
    found: list[tuple[Packed, bool]], of: Of, shape: tuple[int, int]
) -> list[Matte]:
    if of is Of.things:
        return [unpack(bits, shape) for bits, _ in found]
    people = [bits for bits, person in found if person]
    if not people:
        return []
    together = unpack(np.bitwise_or.reduce(people), shape)
    return [together] if together.any() else []


class _SeededWay(NamedTuple):
    found_by: FoundBy
    why_not: EveryFrameReason
    make_seed: MakeSeed


def _seeded_way(target: Target, size: tuple[int, int]) -> _SeededWay | None:
    if target.at and _follows_from_first_frame(target):
        people = _people_at(target.at, size)
        return _SeededWay("first_frame", "nobody_at_first", people)
    if _takes_standout(target):
        return _SeededWay("stand_out", "nothing_stands_out", standout.find_seed)
    return None


@dataclass
class _Way:
    why: EveryFrameReason | None
    found_by: FoundBy = "every_frame"
    model: CutoutModel | None = None

    def took(self, found_by: FoundBy, model: CutoutModel) -> None:
        self.found_by, self.why, self.model = found_by, None, model

    def fell_back(self, why: EveryFrameReason) -> None:
        self.found_by, self.why, self.model = "every_frame", why, None


def _why_every_frame(target: Target) -> EveryFrameReason:
    if target.every_frame and sys.platform != "darwin":
        return "asked"
    return "no_point" if target.at is None else "not_with_sam"


@contextmanager
def _recorded_as_made(target: Target, start: Seconds, frames: int) -> Iterator[_Way]:
    way = _Way(_why_every_frame(target))
    began = time.monotonic()
    try:
        yield way
    finally:
        seconds = round(time.monotonic() - began, 3)
        note_cutout(
            CutoutMade(
                of=target.of.value,
                found_by=way.found_by,
                why=way.why,
                model=way.model,
                start=start,
                frames=frames,
                seconds=seconds,
            )
        )


def clip_cutouts(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds | None,
    target: Target,
) -> CutoutsReport:
    settings = folder_settings(folder).cutouts
    found = _located(folder, clip, start, end, target, "change --start or --end.")
    if found.path.exists() or _taken_from_longer(folder, found, target):
        return _saved_report(found.path)
    point = sam_point(target, settings)
    finder = point is None and sys.platform != "darwin"
    if finder and not subjects.installed():
        raise UserError(NEEDS_SUBJECT_FINDER)
    first, total = frame_range(found.start, found.end, found.rate)
    size = cut_out_size(found.video)

    def pictures() -> Iterator[NDArray[np.uint8]]:
        return pictures_of(found.proxy, size, first, total, found.rate)

    if point is not None:
        sam.check_ready(model=settings.model)
    elif finder:
        subjects.check_ready()
    with _recorded_as_made(target, found.start, total) as way:
        kept: list[Packed | None] | None = None
        if point is not None:
            way.took("points", settings.model)
            kept = _sam_mattes(folder, pictures(), size, total, target, settings)
        elif seeded := _seeded_way(target, size):
            way.took(seeded.found_by, "small")
            kept = _followed_from_seed(
                folder, pictures(), size, total, settings.detail, seeded.make_seed
            )
            if kept is None:
                way.fell_back(seeded.why_not)
        followed_by_sam = kept is not None
        if kept is None:
            if finder:
                mattes = _finder_mattes(folder, pictures(), size, total, target.of)
            else:
                mattes = mattes_in(pictures(), target.of, settings.quality)
            kept = follow(
                mattes,
                target.at,
                settings.follow,
                settings.fill,
            )
        kept = _steadied(found, size, first, kept, settings.steady)
        filled, count = (kept, 0) if followed_by_sam else fill_gaps(kept, settings.fill)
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
        was_found = np.array([each is not None for each in kept])
        save(
            found.path,
            filled,
            shape,
            report,
            asked_start=found.start,
            was_found=was_found,
        )
        return report
