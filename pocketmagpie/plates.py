from collections.abc import Collection, Sequence
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import shape_follow
from pocketmagpie.cutouts import (
    SavedCutouts,
    cut_out_hash,
    grown_matte,
    load_saved,
    resized,
)
from pocketmagpie.layers import cached_layer
from pocketmagpie.pointed import SoftObject
from pocketmagpie.proxies import ready_proxy
from pocketmagpie.state import Seconds, UserError, short_fingerprint
from pocketmagpie.tools import run_tool
from pocketmagpie.zones import Filmed, cut_out_of_shot

PLATE_VERSION = 1
MOST_SAMPLES = 25
CLEAR_OF_THE_OBJECT = 0.01
AROUND_THE_OBJECT = 0.03
MOST_CAMERA_SHIFT = 0.002
MOST_UNSEEN = 0.02
LIGHT_STEP = 8
FEWEST_TO_MATCH_LIGHT = 100
ROWS_AT_A_TIME = 128
FILL_RADIUS = 5
PIXELS = "gbrp16le"
BRIGHTEST = 65535

Mask = NDArray[np.bool_]
Deep = NDArray[np.uint16]


class Source(NamedTuple):
    path: Path
    clip_starts_at: Seconds
    to_rgb: str
    size: tuple[int, int]


class PixelBox(NamedTuple):
    left: int
    top: int
    wide: int
    high: int

    def of[Kind: np.generic](self, picture: NDArray[Kind]) -> NDArray[Kind]:
        rows = slice(self.top, self.top + self.high)
        return picture[..., rows, self.left : self.left + self.wide]


class _Object(NamedTuple):
    cut_out: SavedCutouts
    size: tuple[int, int]
    grow: float

    def covers(self, frame: int, further: float = 0) -> Mask:
        matte = resized(self.cut_out.matte(self.cut_out.number_of(frame)), self.size)
        return np.asarray(grown_matte(matte, self.grow + further) > 0)


def clean_plate(
    filmed: Filmed,
    thing: SoftObject,
    empty: tuple[Seconds, Seconds] | None,
    needed: Collection[int],
    source: Source,
) -> Path:
    cut_out = cut_out_of_shot(filmed, thing)
    seen = _sampled_frames(filmed, empty)
    of_shot = _frames_between(filmed, filmed.in_, filmed.out)
    middle = of_shot[len(of_shot) // 2]
    stat = source.path.stat()
    made_from = [
        PLATE_VERSION,
        cut_out_hash(cut_out),
        thing.model_dump(mode="json"),
        [filmed.file.id, stat.st_size, source.clip_starts_at, source.to_rgb],
        source.size,
        [seen, middle, bool(empty), sorted(needed)],
    ]
    cache = filmed.folder.state / "cache/effects/plates"
    path = cache / f"plate-{short_fingerprint(made_from, 24)}.mkv"
    if path.exists():
        return path
    found = _Object(load_saved(cut_out), filmed.size, thing.grow + thing.soft)
    _refuse_moving_camera(filmed, found, seen, middle, bool(empty))
    plate = _painted(filmed, found, seen, middle, bool(empty), needed, source)
    return cached_layer(
        "plate", made_from, [plate.tobytes()], source.size, filmed.rate, cache, PIXELS
    )


def chroma_step(video: Path) -> tuple[int, int]:
    found = run_tool(
        "ffprobe",
        *("-select_streams", "V:0", "-show_entries", "stream=pix_fmt"),
        *("-of", "csv=p=0", video),
    ).decode()
    if "420" in found or found.startswith(("nv12", "p01")):
        return 2, 2
    return (2, 1) if "422" in found else (1, 1)


def _frames_between(filmed: Filmed, start: Seconds, end: Seconds) -> list[int]:
    first = filmed.frame(start)
    if filmed.freeze:
        return [first]
    return list(range(first, max(first, filmed.frame(end) - 1) + 1))


def _sampled_frames(filmed: Filmed, empty: tuple[Seconds, Seconds] | None) -> list[int]:
    if empty is None:
        return _spread(_frames_between(filmed, filmed.in_, filmed.out))
    assert filmed.file.video
    start, end = empty
    length = filmed.file.video.duration
    if not start < end <= length:
        raise UserError(
            f"erase: empty is {start:g} to {end:g} s, but {filmed.file.clip} is "
            f"{length:.2f} s long. Fix: give [from, to] in seconds of the clip"
        )
    return _spread(_frames_between(filmed._replace(freeze=False), start, end))


def _spread(frames: list[int]) -> list[int]:
    chosen = np.linspace(0, len(frames) - 1, min(MOST_SAMPLES, len(frames)))
    return [frames[round(each)] for each in chosen]


def _decoded(
    path: Path,
    clip_starts_at: Seconds,
    rate: float,
    frames: Sequence[int],
    filters: str,
    pixels: str,
) -> bytes:
    first = frames[0]
    wanted = "+".join(f"eq(n,{frame - first})" for frame in frames)
    return run_tool(
        "ffmpeg",
        *("-ss", f"{first / rate + clip_starts_at:.6f}", "-i", path),
        *("-map", "0:V:0", "-an", "-frames:v", str(len(frames))),
        *("-vf", f"fps={rate}:start_time=0,select='{wanted}',{filters}"),
        *("-fps_mode", "passthrough", "-pix_fmt", pixels, "-f", "rawvideo"),
        timeout=60 + 10 * (frames[-1] - first) / rate,
    )


def _refuse_moving_camera(
    filmed: Filmed, found: _Object, seen: list[int], middle: int, empty: bool
) -> None:
    width, height = filmed.size
    proxy = ready_proxy(filmed.folder, filmed.file)

    def gray(frames: Sequence[int]) -> NDArray[np.uint8]:
        scaled = f"scale={width}:{height}:flags=area"
        raw = _decoded(proxy, 0, filmed.rate, frames, scaled, "gray")
        return np.frombuffer(raw, np.uint8).reshape(-1, height, width)

    [still] = gray([middle])
    clear = np.where(found.covers(middle, CLEAR_OF_THE_OBJECT), 0, 255)
    points = shape_follow.corners(still, clear.astype(np.uint8))
    if not shape_follow.enough(points):
        return
    ends = np.array([(0, 0), (width, 0), (0, height), (width, height)], float)
    for frame, picture in zip(seen, gray(seen), strict=False):
        motion = shape_follow.motion_of(points, still, picture)
        if motion is not None:
            shift = np.linalg.norm(shape_follow.moved(ends, motion) - ends, axis=1)
            if shift.max() <= MOST_CAMERA_SHIFT * height:
                continue
        where = "empty" if empty else "the shot"
        raise UserError(
            f"erase: the camera moves in {filmed.file.clip}, seen at "
            f"{frame / filmed.rate:.2f} s of the clip, so the background behind the "
            f"object would not line up. Fix: use a shot from a camera that stands "
            f"still, or make {where} a shorter stretch where it does"
        )


def _painted(
    filmed: Filmed,
    found: _Object,
    seen: list[int],
    middle: int,
    empty: bool,
    needed: Collection[int],
    source: Source,
) -> Deep:
    width, height = source.size
    shown = np.logical_or.reduce([found.covers(frame) for frame in needed])

    def decoded(frames: Sequence[int], box: PixelBox) -> Deep:
        crop = f"crop={box.wide}:{box.high}:{box.left}:{box.top}"
        filters = f"{crop},{source.to_rgb},format={PIXELS}"
        raw = _decoded(
            source.path, source.clip_starts_at, filmed.rate, frames, filters, PIXELS
        )
        return np.frombuffer(raw, "<u2").reshape(-1, 3, box.high, box.wide)

    def in_box(mask: Mask) -> Mask:
        full = cv2.resize(
            mask.astype(np.uint8), source.size, interpolation=cv2.INTER_NEAREST
        )
        return box.of(full) > 0

    plate: Deep = decoded([middle], PixelBox(0, 0, width, height))[0].copy()
    if not shown.any():
        return plate
    box = _box_around(shown, source.size)
    samples = decoded(seen, box)
    covered = np.stack(
        [
            np.zeros((box.high, box.wide), bool)
            if empty
            else in_box(found.covers(frame, CLEAR_OF_THE_OBJECT))
            for frame in seen[: len(samples)]
        ]
    )
    here = box.of(plate)
    behind_middle = in_box(found.covers(middle, CLEAR_OF_THE_OBJECT))
    lights = [
        _light_change(sample, here, hidden | behind_middle)
        for sample, hidden in zip(samples, covered, strict=True)
    ]
    background, unseen = _median_of_seen(samples, covered, np.stack(lights))
    unseen &= in_box(shown)
    _refuse_unseen(filmed, float(unseen.sum()) / float(in_box(shown).sum()))
    here[:] = np.where(covered.all(axis=0), here, background)
    if unseen.any():
        for channel in here:
            channel[:] = cv2.inpaint(
                channel.copy(), unseen.astype(np.uint8), FILL_RADIUS, cv2.INPAINT_TELEA
            )
    return plate


def _box_around(shown: Mask, size: tuple[int, int]) -> PixelBox:
    width, height = size

    def reach(along: Mask, edge: int) -> tuple[int, int]:
        first, stop = int(along.argmax()), len(along) - int(along[::-1].argmax())
        margin = AROUND_THE_OBJECT * height
        low = first / len(along) * edge - margin
        high = stop / len(along) * edge + margin
        even_low = max(0, int(low) // 2 * 2)
        return even_low, min(edge, int(high) // 2 * 2 + 2) - even_low

    left, wide = reach(shown.any(axis=0), width)
    top, high = reach(shown.any(axis=1), height)
    return PixelBox(left, top, wide, high)


def _light_change(sample: Deep, still: Deep, hidden: Mask) -> NDArray[np.int32]:
    every = (slice(None, None, LIGHT_STEP),) * 2
    free = ~hidden[every]
    if free.sum() < FEWEST_TO_MATCH_LIGHT:
        return np.zeros(3, np.int32)
    change = still[:, *every].astype(np.int32) - sample[:, *every]
    return np.asarray(np.median(change[:, free], axis=1), np.int32)


def _median_of_seen(
    samples: Deep, covered: Mask, lights: NDArray[np.int32]
) -> tuple[Deep, Mask]:
    background = np.zeros(samples.shape[1:], np.uint16)
    times_seen = (~covered).sum(axis=0)
    for top in range(0, samples.shape[2], ROWS_AT_A_TIME):
        rows = slice(top, top + ROWS_AT_A_TIME)
        lit = samples[:, :, rows] + lights[:, :, None, None]
        lit = np.clip(lit, 0, BRIGHTEST)
        hidden = np.broadcast_to(covered[:, None, rows], lit.shape)
        ordered = np.sort(np.where(hidden, BRIGHTEST + 1, lit), axis=0)
        seen = np.maximum(times_seen[None, None, rows], 1)
        seen = np.broadcast_to(seen, (1, *ordered.shape[1:]))
        low = np.take_along_axis(ordered, (seen - 1) // 2, axis=0)[0]
        high = np.take_along_axis(ordered, seen // 2, axis=0)[0]
        background[:, rows] = np.minimum((low + high) // 2, BRIGHTEST)
    return background, times_seen == 0


def _refuse_unseen(filmed: Filmed, share: float) -> None:
    if share > MOST_UNSEEN:
        raise UserError(
            f"erase: {share:.0%} of the place behind the object is never seen in "
            f"{filmed.file.clip} from {filmed.in_:g} to {filmed.out:g} s. Fix: give "
            "settings.empty, [from, to] in seconds of the clip when the place is free, "
            "or use a shot in which the object moves away"
        )
