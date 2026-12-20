import io
import sys
from collections.abc import Iterable, Iterator, Sequence
from enum import StrEnum
from itertools import pairwise
from math import ceil
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import CHUNK_SECONDS, SUBJECT_EDGE
from pocketmagpie.framing import Box, cg_image
from pocketmagpie.presets import fit
from pocketmagpie.proxies import clips, proxy_fps, ready_proxy
from pocketmagpie.scan import File, moving_video
from pocketmagpie.state import (
    CutoutsSettings,
    Folder,
    Seconds,
    State,
    UserError,
    clamp_range,
    clip_fix,
    folder_settings,
    refuse_links,
    replace_file,
    short_fingerprint,
)
from pocketmagpie.tools import run_tool

FORMAT_VERSION = 1
HALF = 127

Matte = NDArray[np.bool_]
Packed = NDArray[np.uint8]
Point = tuple[float, float]


class Of(StrEnum):
    people = "people"
    things = "things"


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


def parse_point(text: str) -> Point:
    try:
        x, y = (float(part) for part in text.split(","))
    except ValueError:
        raise _not_a_point(text) from None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise _not_a_point(text)
    return x, y


def _not_a_point(text: str) -> UserError:
    return UserError(
        f"--at {text} is not a point in the frame. Fix: give two parts of the "
        "frame from 0 to 1, left to right and top to bottom, such as 0.5,0.4"
    )


def overlap(a: Matte, b: Matte) -> float:
    union = np.count_nonzero(a | b)
    return np.count_nonzero(a & b) / union if union else 0.0


def box_of(matte: Matte) -> Box:
    height, width = matte.shape
    rows, columns = np.flatnonzero(matte.any(axis=1)), np.flatnonzero(matte.any(axis=0))
    left, top = float(columns[0]) / width, float(rows[0]) / height
    right, bottom = float(columns[-1] + 1) / width, float(rows[-1] + 1) / height
    return round(left, 3), round(top, 3), round(right - left, 3), round(bottom - top, 3)


def pick(candidates: Sequence[Matte], at: Point | None) -> Matte:
    if at is None:
        return max(candidates, key=np.count_nonzero)
    height, width = candidates[0].shape
    column, row = (
        min(int(at[0] * width), width - 1),
        min(int(at[1] * height), height - 1),
    )
    for each in candidates:
        if each[row, column]:
            return each
    found = "; ".join(f"{n}: {box_of(each)}" for n, each in enumerate(candidates, 1))
    raise UserError(
        f"Nothing is at {at[0]:g},{at[1]:g} on the first frame with a subject. "
        f"Found (left, top, width, height as parts of the frame) {found}. "
        "Fix: put --at inside one of them, or leave it out."
    )


def follow_on(last: Matte, candidates: Sequence[Matte], least: float) -> Matte | None:
    if not candidates:
        return None
    best = max(candidates, key=lambda each: overlap(last, each))
    return best if overlap(last, best) >= least else None


def follow(
    frames: Iterable[Sequence[Matte]], at: Point | None, least: float
) -> list[Packed | None]:
    kept: list[Packed | None] = []
    last: Matte | None = None
    for candidates in frames:
        if last is None:
            found = pick(candidates, at) if candidates else None
        else:
            found = follow_on(last, candidates, least)
        if found is None:
            kept.append(None)
            continue
        last = found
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


def unpack(packed: Packed, shape: tuple[int, int]) -> Matte:
    size = shape[0] * shape[1]
    return np.unpackbits(packed, count=size).reshape(shape).astype(bool)


def report_of(
    kept: list[Packed | None],
    shape: tuple[int, int],
    filled: int,
    fps: float,
    made: dict[str, Any],
) -> CutoutsReport:
    present = [
        (number, unpack(each, shape))
        for number, each in enumerate(kept)
        if each is not None
    ]
    if not present:
        raise UserError(
            f"No clear subject in {made['clip']} {made['start']:g}-{made['end']:g} s. "
            "Fix: try the other --of, or another range."
        )
    jumps = [
        overlap(a, b)
        for (first, a), (second, b) in pairwise(present)
        if second == first + 1
    ]
    spread = (
        IouSpread(
            median=round(float(np.median(jumps)), 3),
            p10=round(float(np.percentile(jumps, 10)), 3),
        )
        if jumps
        else None
    )
    cover = float(
        np.median([np.count_nonzero(each) / each.size for _, each in present])
    )
    union = np.any([each for _, each in present], axis=0)
    return CutoutsReport(
        frames=len(kept),
        fps=fps,
        empty_share=round(1 - len(present) / len(kept), 3),
        filled=filled,
        jump=spread,
        cover=round(cover, 3),
        box=box_of(union),
        **made,
    )


def _label_mattes(labels: NDArray[Any]) -> list[Matte]:
    return [labels == each for each in np.unique(labels) if each]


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
    return _label_mattes(scaled)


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


def pictures_of(
    proxy: Path, file: File, start: Seconds, end: Seconds, rate: float
) -> Iterator[NDArray[np.uint8]]:
    assert file.video
    width, height = fit(file.video.width, file.video.height, SUBJECT_EDGE)
    total = max(1, round((end - start) * rate))
    per_chunk = max(1, round(CHUNK_SECONDS * rate))
    raw = ["-vf", f"scale={width}:{height}:flags=area", "-pix_fmt", "rgb24"]
    for first in range(0, total, per_chunk):
        count = min(per_chunk, total - first)
        part = ["-ss", f"{start + first / rate:.6f}", "-t", f"{count / rate:.6f}"]
        data = run_tool("ffmpeg", *part, "-i", proxy, *raw, "-f", "rawvideo")
        pictures = np.frombuffer(data, np.uint8).reshape(-1, height, width, 3)
        yield from pictures[:count]
        if len(pictures) < count:
            return


def cache_path(
    folder: Folder,
    proxy: Path,
    start: Seconds,
    end: Seconds,
    of: Of,
    at: Point | None,
    settings: CutoutsSettings,
) -> Path:
    stat = proxy.stat()
    wanted = [
        FORMAT_VERSION,
        proxy.name,
        stat.st_size,
        stat.st_mtime_ns,
        start,
        end,
        of.value,
        at,
        settings.quality,
        settings.follow,
        settings.fill,
    ]
    return folder.state / "cache/masks" / f"{short_fingerprint(wanted, 24)}.npz"


def save(
    path: Path, kept: list[Packed | None], shape: tuple[int, int], report: CutoutsReport
) -> None:
    empty = np.zeros(ceil(shape[0] * shape[1] / 8), np.uint8)
    bits = np.stack([empty if each is None else each for each in kept])
    present = np.array([each is not None for each in kept])
    out = io.BytesIO()
    np.savez_compressed(
        out,
        bits=bits,
        present=present,
        shape=np.array(shape),
        fps=report.fps,
        start=report.start,
        report=report.model_dump_json(),
    )
    refuse_links(path)
    replace_file(path, out.getvalue())


def load_mattes(path: Path) -> tuple[NDArray[np.uint8], float, Seconds]:
    with np.load(path) as saved:
        height, width = saved["shape"]
        shape = (int(height), int(width))
        mattes = np.stack(
            [
                unpack(bits, shape) * 255 if there else np.zeros(shape, bool)
                for bits, there in zip(saved["bits"], saved["present"], strict=True)
            ]
        ).astype(np.uint8)
        return mattes, float(saved["fps"]), float(saved["start"])


def clip_cutouts(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds | None,
    of: Of,
    at: Point | None,
) -> CutoutsReport:
    if sys.platform != "darwin":
        raise UserError("Cut-outs need a Mac (Apple Vision).")
    files = {file.clip: file for file in clips(folder)}
    if clip not in files:
        raise UserError(f"{clip} isn't a clip. Fix: {clip_fix(files)}")
    file = files[clip]
    video = moving_video(file)
    start, end = clamp_range(start, end, video.duration, "no cut-out", clip)
    settings = folder_settings(folder).cutouts
    proxy = ready_proxy(folder, file)
    path = cache_path(folder, proxy, start, end, of, at, settings)
    if path.exists():
        with np.load(path) as saved:
            return CutoutsReport.model_validate_json(str(saved["report"]))
    rate = proxy_fps(folder, file)
    pictures = pictures_of(proxy, file, start, end, rate)
    kept = follow(mattes_in(pictures, of, settings.quality), at, settings.follow)
    filled, count = fill_gaps(kept, settings.fill)
    width, height = fit(video.width, video.height, SUBJECT_EDGE)
    made = {
        "clip": clip,
        "start": start,
        "end": end,
        "of": of,
        "path": str(path.relative_to(folder.root)),
    }
    report = report_of(filled, (height, width), count, rate, made)
    save(path, filled, (height, width), report)
    return report
