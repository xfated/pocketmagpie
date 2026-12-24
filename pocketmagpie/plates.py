from collections.abc import Callable, Collection, Iterable, Sequence
from itertools import batched
from pathlib import Path
from typing import NamedTuple, NoReturn

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import camera_hold, shape_follow
from pocketmagpie.cutouts import (
    SavedCutouts,
    cut_out_hash,
    grown_matte,
    load_saved,
    resized,
)
from pocketmagpie.layers import cached_layer, layer_path
from pocketmagpie.pointed import SoftObject
from pocketmagpie.proxies import ready_proxy
from pocketmagpie.state import Seconds, UserError
from pocketmagpie.tools import run_tool
from pocketmagpie.zones import Filmed, cut_out_of_shot

PLATE_VERSION = 2
MOST_SAMPLES = 25
CLEAR_OF_THE_OBJECT = 0.01
WELL_CLEAR_OF_THE_OBJECT = 0.03
LEAST_FREE = 0.25
AROUND_THE_OBJECT = 0.03
# A camera on a tripod measured up to 0.0006 of the height on real clips, a careful hand
# 0.0015 to 0.005.
MOST_CAMERA_SHIFT = 0.002
# After this blur, 640 pixels wide, grain on a plain wall leaves corners of up to 8e-6. Soft
# scenery measured over 6e-5 and real clips far more.
GRAIN_SIGMA = 3
LEAST_CORNER = 2e-5
LIGHT_AROUND_A_POINT = (9, 9)
MOST_TIMES_THE_USUAL_ERROR = 3
MOST_UNSEEN = 0.02
# In a MOV with open GOPs, a seek to a frame just before a keyframe lands on that keyframe.
# Starting from a keyframe also finds the frame that a long gap holds on to.
SEEK_EARLIER_SECONDS = 1
LIGHT_STEP = 8
FEWEST_TO_MATCH_LIGHT = 100
ROWS_AT_A_TIME = 128
FILL_RADIUS = 5
PIXELS = "gbrp16le"
BRIGHTEST = 65535
UNLIKE = "the picture is unlike the rest of the shot"

Mask = NDArray[np.bool_]
Deep = NDArray[np.uint16]
Gray = NDArray[np.uint8]
Points = NDArray[np.float32]


class Source(NamedTuple):
    path: Path
    clip_starts_at: Seconds
    to_rgb: str
    size: tuple[int, int]

    @property
    def at_full_size(self) -> str:
        # Only RGB can have the odd width that a video with wide pixels plays at.
        width, height = self.size
        return f"{self.to_rgb},scale={width}:{height}"


class PixelBox(NamedTuple):
    left: int
    top: int
    wide: int
    high: int

    def of[Kind: np.generic](self, picture: NDArray[Kind]) -> NDArray[Kind]:
        rows = slice(self.top, self.top + self.high)
        return picture[..., rows, self.left : self.left + self.wide]


class HeldView(NamedTuple):
    moment: str
    enlarge: float
    picture: Callable[[], Gray]


class _HeldCamera:
    def __init__(self, filmed: Filmed, view: HeldView) -> None:
        self._filmed = filmed
        self._enlarge = view.enlarge
        held = view.picture()
        self._size = held.shape[1], held.shape[0]
        self._scene = camera_hold.Scene(held)
        self._moves: dict[int, camera_hold.Similarity | None] = {}

    def look_at(self, frames: Iterable[int]) -> None:
        new = sorted(set(frames) - self._moves.keys())
        for some in batched(new, MOST_SAMPLES):
            pictures = _proxy_grays(self._filmed, some, self._size)
            for frame, picture in zip(some, pictures, strict=False):
                self._moves[frame] = self._scene.seen_in(picture)

    def sees(self, frame: int) -> bool:
        return self._moves.get(frame) is not None

    def held[Kind: (np.uint8, np.uint16)](
        self,
        picture: NDArray[Kind],
        frame: int,
        size: tuple[int, int],
        box: PixelBox | None = None,
        *,
        flags: int = cv2.INTER_NEAREST,
        outside: int = 0,
    ) -> NDArray[Kind]:
        moved = self._moves[frame]
        assert moved is not None
        box = box or PixelBox(0, 0, *size)
        moved = np.column_stack([moved[:, :2], moved[:, 2] * size[0] / self._size[0]])
        found = camera_hold.held_points_in_the_picture(moved, size, self._enlarge)
        found[:, 2] += found[:, :2] @ (box.left, box.top)
        drawn = cv2.warpAffine(
            picture,
            found,
            (box.wide, box.high),
            flags=flags | cv2.WARP_INVERSE_MAP,
            borderValue=(outside,) * 3,
        )
        return np.asarray(drawn, picture.dtype)


class _CutObject(NamedTuple):
    cut_out: SavedCutouts
    size: tuple[int, int]
    grow: float
    camera: _HeldCamera | None = None

    def covers(self, frame: int, further: float = 0) -> Mask:
        matte = resized(self.cut_out.matte(self.cut_out.number_of(frame)), self.size)
        grown = np.asarray(grown_matte(matte, self.grow + further) > 0)
        if self.camera is None:
            return grown
        return self.camera.held(grown.astype(np.uint8), frame, self.size) > 0

    def beyond_the_picture(self, frame: int) -> Mask:
        nothing = np.zeros(self.size[::-1], np.uint8)
        if self.camera is None:
            return nothing > 0
        return self.camera.held(nothing, frame, self.size, outside=1) > 0


class _Views(NamedTuple):
    still: int
    background: list[int]
    empty: bool


def clean_plate(
    filmed: Filmed,
    thing: SoftObject,
    empty: tuple[Seconds, Seconds] | None,
    needed: Collection[int],
    source: Source,
    held: HeldView | None = None,
) -> Path:
    cut_out = cut_out_of_shot(filmed, thing)
    of_shot = _spread(_frames_between(filmed, filmed.in_, filmed.out))
    of_empty = _empty_frames(filmed, empty) if empty else None
    stat = source.path.stat()
    made_from = [
        PLATE_VERSION,
        cut_out_hash(cut_out),
        thing.model_dump(mode="json"),
        [filmed.file.id, stat.st_size, source.clip_starts_at, source.to_rgb],
        source.size,
        [of_shot, of_empty, sorted(needed)],
        *([[held.moment, held.enlarge]] if held else []),
    ]
    cache = filmed.folder.state / "cache/effects/plates"
    path = layer_path(cache, "plate", made_from)
    if path.exists():
        return path
    camera = _HeldCamera(filmed, held) if held else None
    cut_object = _CutObject(
        load_saved(cut_out), filmed.size, thing.grow + thing.soft, camera
    )
    if camera:
        views = _held_views(filmed, camera, of_shot, of_empty, needed)
    else:
        views = _lined_up(filmed, cut_object, of_shot, of_empty)
    plate = _painted(filmed, cut_object, views, needed, source)
    return cached_layer(
        "plate", made_from, [plate.tobytes()], source.size, filmed.rate, cache, PIXELS
    )


def chroma_step(video: Path, turned: bool) -> tuple[int, int]:
    found = run_tool(
        "ffprobe",
        *("-select_streams", "V:0", "-show_entries", "stream=pix_fmt"),
        *("-of", "csv=p=0", video),
    ).decode()
    if "420" in found or found.startswith(("nv12", "p01")):
        return 2, 2
    # ffmpeg turns 4:2:2 upright as 4:4:4.
    return (2, 1) if "422" in found and not turned else (1, 1)


def _frames_between(filmed: Filmed, start: Seconds, end: Seconds) -> list[int]:
    first = filmed.frame(start)
    if filmed.freeze:
        return [first]
    return list(range(first, max(first, filmed.frame(end) - 1) + 1))


def _empty_frames(filmed: Filmed, empty: tuple[Seconds, Seconds]) -> list[int]:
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
    seek = max(0.0, frames[0] / rate - SEEK_EARLIER_SECONDS) + clip_starts_at
    from_first_frame = f"setpts=round(PTS-{clip_starts_at:.6f}/TB)"
    counted_as_in_the_proxy = f"{from_first_frame},fps={rate}:start_time=0"
    wanted = "+".join(f"eq(n,{frame})" for frame in frames)
    return run_tool(
        "ffmpeg",
        *("-noaccurate_seek", "-ss", f"{seek:.6f}"),
        *("-copyts", "-start_at_zero", "-i", path),
        *("-map", "0:V:0", "-an", "-frames:v", str(len(frames))),
        *("-vf", f"{counted_as_in_the_proxy},select='{wanted}',{filters}"),
        *("-fps_mode", "passthrough", "-pix_fmt", pixels, "-f", "rawvideo"),
        timeout=60 + 10 * (frames[-1] - frames[0]) / rate,
    )


def picture_at(source: Source, rate: float, frame: int) -> NDArray[np.uint8]:
    width, height = source.size
    raw = _decoded(
        source.path, source.clip_starts_at, rate, [frame], source.at_full_size, "rgb24"
    )
    return np.frombuffer(raw, np.uint8).reshape(height, width, 3)


def _grays(filmed: Filmed, frames: Sequence[int]) -> Gray:
    pictures = _proxy_grays(filmed, frames, filmed.size)
    return np.stack([_without_grain(picture) for picture in pictures])


def _proxy_grays(filmed: Filmed, frames: Sequence[int], size: tuple[int, int]) -> Gray:
    width, height = size
    proxy = ready_proxy(filmed.folder, filmed.file)
    scaled = f"scale={width}:{height}:flags=area"
    raw = _decoded(proxy, 0, filmed.rate, frames, scaled, "gray")
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width)


def _without_grain(picture: Gray) -> Gray:
    return np.asarray(cv2.GaussianBlur(picture, (0, 0), GRAIN_SIGMA), np.uint8)


def _usual_light(pictures: Gray) -> int:
    light = pictures.mean(axis=(1, 2))
    return int(np.argmin(abs(light - np.median(light))))


def _clear_corners(picture: Gray, covered: Mask) -> Points:
    clear = np.where(covered, 0, 255).astype(np.uint8)
    found = shape_follow.corners(picture, clear)
    if found is None:
        return np.zeros((0, 1, 2), np.float32)
    strength = cv2.cornerMinEigenVal(picture, blockSize=3)
    return np.asarray(found[strength[_pixels(found)] > LEAST_CORNER])


def _pixels(points: Points) -> tuple[NDArray[np.intp], NDArray[np.intp]]:
    across, down = points.reshape(-1, 2).astype(np.intp).T
    return down, across


def _held_views(
    filmed: Filmed,
    camera: _HeldCamera,
    of_shot: list[int],
    of_empty: list[int] | None,
    needed: Collection[int],
) -> _Views:
    camera.look_at([*of_shot, *(of_empty or []), *needed])
    shot = [frame for frame in of_shot if camera.sees(frame)]
    background = [frame for frame in of_empty or shot if camera.sees(frame)]
    for frames, seen, where in (
        (of_shot, shot, "the shot"),
        (of_empty or of_shot, background, "empty"),
    ):
        if not seen:
            _refuse_unsteady(filmed, UNLIKE, frames[0], where)
    still = shot[_usual_light(_grays(filmed, shot))]
    return _Views(still, background, bool(of_empty))


def _lined_up(
    filmed: Filmed,
    cut_object: _CutObject,
    of_shot: list[int],
    of_empty: list[int] | None,
) -> _Views:
    pictures = _grays(filmed, of_shot)
    usual = _usual_light(pictures)
    still, picture_of_still = of_shot[usual], pictures[usual]
    points = _clear_corners(
        picture_of_still, cut_object.covers(still, WELL_CLEAR_OF_THE_OBJECT)
    )
    if not shape_follow.enough(points):
        return _Views(still, of_empty or of_shot, bool(of_empty))

    def same_view(frame: int, picture: Gray, free: Points, where: str) -> bool:
        shift = _camera_shift(free, picture_of_still, picture)
        if shift is not None and shift > MOST_CAMERA_SHIFT:
            _refuse_unsteady(filmed, "the camera moves", frame, where)
        return shift is not None

    shot = []
    ends = of_shot[0], of_shot[len(pictures) - 1]
    for frame, picture in zip(of_shot, pictures, strict=False):
        behind = cut_object.covers(frame, WELL_CLEAR_OF_THE_OBJECT)
        free = points[~behind[_pixels(points)]]
        if not shape_follow.enough(free) or len(free) < LEAST_FREE * len(points):
            continue
        if same_view(frame, picture, free, "the shot"):
            shot.append(frame)
        # A flash hides the view for a moment, but a cut inside the clip changes it for good.
        elif frame in ends:
            _refuse_unsteady(filmed, UNLIKE, frame, "the shot")
    if not of_empty:
        return _Views(still, shot, False)
    empty = [
        frame
        for frame, picture in zip(of_empty, _grays(filmed, of_empty), strict=False)
        if same_view(frame, picture, points, "empty")
    ]
    if not empty:
        _refuse_unsteady(filmed, UNLIKE, of_empty[0], "empty")
    return _Views(still, empty, True)


def _camera_shift(points: Points, still: Gray, picture: Gray) -> float | None:
    motion = shape_follow.motion_of(points, still, _lit_as(still, picture, points))
    if motion is None:
        return None
    height, width = still.shape
    ends = np.array([(0, 0), (width, 0), (0, height), (width, height)], float)
    moved = np.linalg.norm(shape_follow.moved(ends, motion) - ends, axis=1)
    return float(np.max(moved)) / float(height)


def _lit_as(still: Gray, picture: Gray, points: Points) -> Gray:
    wanted, given = (
        cv2.blur(each, LIGHT_AROUND_A_POINT)[_pixels(points)].astype(float)
        for each in (still, picture)
    )
    across, down = points.reshape(-1, 2).T
    parts = np.stack([given, given * across, given * down, np.ones_like(given)], 1)
    fit = np.linalg.lstsq(parts, wanted, rcond=None)[0]
    off = abs(parts @ fit - wanted)
    close = off <= np.median(off) * MOST_TIMES_THE_USUAL_ERROR
    gain, more_across, more_down, haze = np.linalg.lstsq(
        parts[close], wanted[close], rcond=None
    )[0]
    rows, columns = np.ogrid[: picture.shape[0], : picture.shape[1]]
    lit = picture * (gain + more_across * columns + more_down * rows) + haze
    return np.asarray(lit.clip(0, 255), np.uint8)


def _refuse_unsteady(filmed: Filmed, what: str, frame: int, where: str) -> NoReturn:
    raise UserError(
        f"erase: {what} in {filmed.file.clip} at {frame / filmed.rate:.2f} s, so the "
        "background behind the object may not line up. Fix: hold the camera still with "
        'steady {"hold": seconds of the clip} on the shot, use a shot from a camera '
        f"that stands still, or make {where} a shorter stretch where it does"
    )


def _in_rgb(source: Source, rate: float, frames: Sequence[int], box: PixelBox) -> Deep:
    crop = f"crop={box.wide}:{box.high}:{box.left}:{box.top}"
    filters = f"{source.at_full_size},{crop},format={PIXELS}"
    raw = _decoded(source.path, source.clip_starts_at, rate, frames, filters, PIXELS)
    return np.frombuffer(raw, "<u2").reshape(-1, 3, box.high, box.wide)


def _seen_in_rgb(
    source: Source,
    rate: float,
    frames: Sequence[int],
    box: PixelBox,
    camera: _HeldCamera | None,
) -> Deep:
    if camera is None:
        return _in_rgb(source, rate, frames, box)
    whole = PixelBox(0, 0, *source.size)
    held = np.empty((len(frames), 3, box.high, box.wide), np.uint16)
    for number, frame in enumerate(frames):
        [picture] = _in_rgb(source, rate, [frame], whole)
        for channel, drawn in zip(picture, held[number], strict=True):
            drawn[:] = camera.held(
                channel, frame, source.size, box, flags=cv2.INTER_CUBIC
            )
    return held


def _painted(
    filmed: Filmed,
    cut_object: _CutObject,
    views: _Views,
    needed: Collection[int],
    source: Source,
) -> Deep:
    whole = PixelBox(0, 0, *source.size)
    camera = cut_object.camera
    plate: Deep = _seen_in_rgb(source, filmed.rate, [views.still], whole, camera)[
        0
    ].copy()
    seen = [frame for frame in needed if camera is None or camera.sees(frame)]
    shown = np.logical_or.reduce([cut_object.covers(frame) for frame in seen])
    if not shown.any():
        return plate
    box = _box_around(shown, source.size)

    def in_box(mask: Mask) -> Mask:
        full = cv2.resize(
            mask.astype(np.uint8), source.size, interpolation=cv2.INTER_NEAREST
        )
        return box.of(full) > 0

    def hidden_on(frame: int) -> Mask:
        covered = cut_object.covers(frame, CLEAR_OF_THE_OBJECT)
        return in_box(covered | cut_object.beyond_the_picture(frame))

    samples = _seen_in_rgb(source, filmed.rate, views.background, box, camera)
    covered = np.stack(
        [
            in_box(cut_object.beyond_the_picture(frame))
            if views.empty
            else hidden_on(frame)
            for frame in views.background[: len(samples)]
        ]
    )
    here = box.of(plate)
    unseen = _put_in_background(here, samples, covered, hidden_on(views.still))
    wanted = in_box(shown)
    unseen &= wanted
    _refuse_unseen(filmed, float(unseen.sum()) / float(wanted.sum()))
    _fill_in(here, unseen)
    return plate


def _put_in_background(
    here: Deep, samples: Deep, covered: Mask, hidden_here: Mask
) -> Mask:
    lights = [
        _light_change(sample, here, hidden | hidden_here)
        for sample, hidden in zip(samples, covered, strict=True)
    ]
    background, unseen = _median_of_seen(samples, covered, np.stack(lights))
    here[:] = np.where(unseen, here, background)
    return unseen


def _fill_in(here: Deep, unseen: Mask) -> None:
    if unseen.any():
        for channel in here:
            channel[:] = cv2.inpaint(
                channel.copy(), unseen.astype(np.uint8), FILL_RADIUS, cv2.INPAINT_TELEA
            )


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
