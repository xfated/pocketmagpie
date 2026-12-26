import math
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.held_pictures import can_hold_pictures
from pocketmagpie.presets import decoder, fit
from pocketmagpie.proxies import (
    clips,
    keeps_every_frame,
    proxy_fps,
    proxy_path,
    reads_original,
    ready_proxy,
)
from pocketmagpie.scan import File, moving_video, original
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    clamp_range,
    refuse_links,
    refuse_unknown_clip,
    short_fingerprint,
)
from pocketmagpie.timing import MeanOfPictures
from pocketmagpie.tools import colour_tags, run_tool

type Hertz = float
type Pictures = NDArray[np.float32]
type Pixels = NDArray[np.bool_]

AUTO: Literal["auto"] = "auto"
OFF: Literal["off"] = "off"
REMOVE_FLICKER = (
    "Evens out lamps and LEDs that flicker, by taking the mean of neighbouring "
    "pictures of the clip. auto looks for it and evens only footage that flickers and hardly "
    "moves, because the mean shows a passing background several times; off "
    "leaves it as it was filmed; a number is the seconds of the clip that each mean covers, at "
    "least 2 and at most 63 pictures. "
    "Things that move fast get softer."
)
type RemoveFlicker = Annotated[
    Literal["auto", "off"] | Annotated[float, Field(ge=0.01, le=0.25, strict=True)],
    Field(description=REMOVE_FLICKER),
]


# A file of 239.76 pictures a second states a nominal 240, and one with uneven times can
# state ten times what was filmed.
PICTURES_MISSING_FROM, MOST_TIMES_THE_AVERAGE = 1.01, 1.5
MEASURING_VERSION = 2
# A made-up clip of 5,000 pictures a second took 10 GB of memory. Phones film up to 240.
MOST_PICTURES_A_SECOND = 250
# Lamps go dark twice in each turn of the mains, which has 50 or 60 Hz.
LAMPS: tuple[Hertz, ...] = (100, 120)
LONG_EDGE = 640
WINDOW_SECONDS = 1.0
MOST_WINDOWS = 5
FEWEST_PICTURES_TO_MEASURE = 24
# A slower pulse looks like a cloud passing, and moving things change at that pace too.
SLOWEST_PACE: Hertz = 6
# How far from that pace movement is measured, which changes at every pace alike. A window
# of a second can't tell paces apart that are closer. Where leaves pass the camera, one pace
# stands out by chance in 0.13% of the picture with four paces to compare with, and in 0.003%
# with ten.
BESIDE_THE_PACE: tuple[Hertz, ...] = (
    *(-9.5, -8, -6.5, -5, -3.5),
    *(3.5, 5, 6.5, 8, 9.5),
)
# A lamp that is lit for a short part of its turn also pulses at twice its pace: at 50 pictures
# a second a lamp of 120 Hz shows at 20 Hz and at 10 Hz.
CLOSE_TO_THE_OVERTONE: Hertz = 2
LEVELS_OF_A_PULSE = 3
TIMES_THE_MOVEMENT = 3
# In footage without lamps, most with a moving camera, at most 0.00003 of the picture seemed
# to pulse. 0.0014 or more did where a clip showed a tree full of small LEDs.
SHARE_OF_THE_PICTURE = 0.001
# The mean keeps 0.94 or more of the edges of a hand-held clip of LEDs, and 0.70 or less where
# a camera follows a train and the leaves behind it show three times.
LEAST_EDGES_KEPT = 0.8
# Sensor noise in dark clips measured 1 to 15, clips with things to see 190 or more. A mean
# takes noise away, which is no sign of movement.
EDGES_OF_NOISE = 40
# Rows that an LED leaves nearly black hold little but noise. Brightened ten times, that noise
# looked like movement in made-up clips of a still room.
MOST_BRIGHTENING = 2

# A longer mean shows moving things more than once.
LONGEST_MEAN: Seconds = 0.06
MOST_PULSE_LEFT = 0.25
AS_GOOD_AS_THE_BEST = 0.06


class Flicker(State):
    lamp: Hertz | None = Field(
        description="How often a second the lamps go dark. null: no flicker found."
    )
    share: float = Field(
        description="The part of the picture that flickers, from 0 to 1."
    )
    edges_kept: float = Field(
        description="How sharp the mean leaves the seconds that move most, from 0 to 1. Under "
        f"{LEAST_EDGES_KEPT} auto leaves the clip as it was filmed.",
    )


class ClipFlicker(Flicker):
    clip: str
    start: Seconds
    end: Seconds
    looked: bool = Field(
        description="false: the clip has too few or too many pictures a second to look for "
        "flicker."
    )
    pictures: int | None = Field(
        description="How many pictures of the clip auto takes the mean of in a "
        "final. null: it leaves the clip as it was filmed."
    )


def pace_seen(lamp: Hertz, fps: float) -> Hertz:
    return abs(lamp - round(lamp / fps) * fps)


def pulse_left(lamp: Hertz, fps: float, pictures: int) -> float:
    turn = math.pi * lamp / fps
    if math.isclose(math.sin(turn), 0, abs_tol=1e-9):
        return 1.0
    return abs(math.sin(pictures * turn) / (pictures * math.sin(turn)))


def pictures_to_even(lamp: Hertz, fps: float) -> int | None:
    longest = math.floor(LONGEST_MEAN * fps + 0.01)
    left = {n: pulse_left(lamp, fps, n) for n in range(2, longest + 1)}
    best = min(left.values(), default=1.0)
    if best > MOST_PULSE_LEFT:
        return None
    return min(n for n, pulse in left.items() if pulse <= best + AS_GOOD_AS_THE_BEST)


# tmix hands on pictures without their colour labels, and zscale refuses those or takes
# them for something else.
LABELS_LOST = {
    "color_range": "range",
    "color_space": "colorspace",
    "color_transfer": "color_trc",
    "color_primaries": "color_primaries",
}


@cache
def _colour_labels(movie: Path, _changed: int) -> str:
    tags = colour_tags(movie)
    kept = [
        f"{name}={tags[tag]}"
        for tag, name in LABELS_LOST.items()
        if tags.get(tag, "unknown") not in ("unknown", "reserved")
    ]
    return f"setparams={':'.join(kept)}," if kept else ""


def _pulses(pictures: Pictures, fps: float, paces: list[Hertz]) -> Pictures:
    window = np.hanning(len(pictures))
    turns = 2 * np.pi * np.outer(paces, np.arange(len(pictures))) / fps
    waves = np.stack([np.cos(turns), np.sin(turns)]) * window * 2 / window.sum()
    flat = pictures.reshape(len(pictures), -1)
    across, along = waves.astype(np.float32) @ (flat - flat.mean(axis=0))
    strength: Pictures = np.hypot(across, along)
    return strength


def pulsing_pixels(pictures: Pictures, fps: float, lamp: Hertz) -> Pixels:
    pace = pace_seen(lamp, fps)
    if pace < SLOWEST_PACE or len(pictures) < FEWEST_PICTURES_TO_MEASURE:
        return np.zeros(pictures.shape[1:], bool)
    overtone = pace_seen(2 * lamp, fps)
    beside = [
        other
        for other in (pace + away for away in BESIDE_THE_PACE)
        if 2 < other < fps / 2 and abs(other - overtone) > CLOSE_TO_THE_OVERTONE
    ]
    found, *others = _pulses(pictures, fps, [pace, *beside])
    movement = np.max(others, axis=0)
    pulsing = (found > LEVELS_OF_A_PULSE) & (found > TIMES_THE_MOVEMENT * movement)
    pixels: Pixels = pulsing.reshape(pictures.shape[1:])
    return pixels


def _rows_evened(pictures: Pictures) -> Pictures:
    # A phone's camera reads one row after another, so a lamp that lights a whole room
    # dims each row at its own time.
    rows = pictures.mean(axis=2, keepdims=True) + 1
    brighter = np.minimum(rows.mean(axis=0) / rows, MOST_BRIGHTENING)
    evened: Pictures = pictures * brighter
    return evened


def _edges(pictures: Pictures, looked_at: Pixels) -> float:
    across, down = looked_at[:, 1:] & looked_at[:, :-1], looked_at[1:] & looked_at[:-1]
    total = sum(
        float(np.square(np.diff(picture, axis=1))[across].sum())
        + float(np.square(np.diff(picture, axis=0))[down].sum())
        for picture in pictures
    )
    compared = len(pictures) * int(across.sum() + down.sum())
    return total / max(compared, 1)


def edges_kept(pictures: Pictures, fps: float, lamp: Hertz, in_a_mean: int) -> float:
    means = len(pictures) // in_a_mean
    if not means:
        return 1.0
    pictures = _rows_evened(pictures)
    steady = ~pulsing_pixels(pictures, fps, lamp)
    filmed = pictures[: means * in_a_mean]
    evened = filmed.reshape(means, in_a_mean, *filmed.shape[1:]).mean(axis=1)
    kept = _edges(evened, steady) + EDGES_OF_NOISE
    return min(1.0, kept / (_edges(filmed, steady) + EDGES_OF_NOISE))


def _pictures_in_a_mean_by_lamp(fps: float) -> dict[Hertz, int]:
    if fps > MOST_PICTURES_A_SECOND:
        return {}
    return {lamp: n for lamp in LAMPS if (n := pictures_to_even(lamp, fps))}


def _windows(start: Seconds, end: Seconds) -> list[Seconds]:
    last = max(start, end - WINDOW_SECONDS)
    count = min(MOST_WINDOWS, math.ceil((last - start) / WINDOW_SECONDS) + 1)
    return [float(at) for at in np.linspace(start, last, count)]


def _pictures(
    folder: Folder, file: File, start: Seconds, end: Seconds, fps: float
) -> Iterator[Pictures]:
    video = moving_video(file)
    path, begins = original(folder, file), video.start
    proxy = proxy_path(folder, file)
    if fps <= proxy_fps(folder, file) and proxy.exists():
        path, begins = proxy, 0.0
    size = fit(video.width, video.height, LONG_EDGE)
    for at in _windows(start, end):
        raw = run_tool(
            "ffmpeg",
            *decoder(),
            *("-ss", f"{at + begins:.6f}", "-t", str(WINDOW_SECONDS), "-i", path),
            *("-map", "0:V:0", "-an"),
            *("-vf", f"fps={fps},scale={size[0]}:{size[1]}:flags=area"),
            *("-pix_fmt", "gray", "-f", "rawvideo"),
            timeout=300,
        )
        yield np.frombuffer(raw, np.uint8).reshape(-1, *size[::-1]).astype(np.float32)


def _measured(
    folder: Folder, file: File, start: Seconds, end: Seconds, fps: float
) -> Flicker:
    in_a_mean_by_lamp = _pictures_in_a_mean_by_lamp(fps)
    shares = dict.fromkeys(in_a_mean_by_lamp, 0.0)
    kept = dict.fromkeys(in_a_mean_by_lamp, 1.0)
    for pictures in _pictures(folder, file, start, end, fps):
        for lamp, in_a_mean in in_a_mean_by_lamp.items():
            share = float(pulsing_pixels(pictures, fps, lamp).mean())
            shares[lamp] = max(shares[lamp], share)
            kept[lamp] = min(kept[lamp], edges_kept(pictures, fps, lamp, in_a_mean))
    lamp = max(shares, key=shares.__getitem__)
    return Flicker(
        lamp=lamp if shares[lamp] >= SHARE_OF_THE_PICTURE else None,
        share=round(shares[lamp], 5),
        edges_kept=round(kept[lamp], 3),
    )


def _auto_pictures_in_a_mean(found: Flicker, fps: float) -> int | None:
    if not found.lamp or found.edges_kept < LEAST_EDGES_KEPT:
        return None
    return pictures_to_even(found.lamp, fps)


def _seconds_reused_when_a_cut_moves(
    start: Seconds, end: Seconds, length: Seconds
) -> tuple[Seconds, Seconds]:
    last = min(max(math.ceil(end), math.floor(start) + 1), length)
    return max(0, min(math.floor(start), last - WINDOW_SECONDS)), last


def flicker_in(
    folder: Folder, file: File, start: Seconds, end: Seconds, fps: float
) -> Flicker:
    if not _pictures_in_a_mean_by_lamp(fps):
        return Flicker(lamp=None, share=0, edges_kept=1)
    first, last = _seconds_reused_when_a_cut_moves(
        start, end, moving_video(file).duration
    )
    made_from = [file.id, first, last, fps, MEASURING_VERSION]
    path = folder.state / "cache/flicker" / f"{short_fingerprint(made_from, 24)}.json"
    if path.exists():
        return Flicker.load(path)
    found = _measured(folder, file, first, last, fps)
    refuse_links(path)
    found.save(path)
    return found


def _original_fps(folder: Folder, file: File) -> float:
    if keeps_every_frame(folder, file):
        return proxy_fps(folder, file)
    video = moving_video(file)
    skips_pictures = (
        PICTURES_MISSING_FROM < video.nominal_fps / video.fps < MOST_TIMES_THE_AVERAGE
    )
    return video.nominal_fps if skips_pictures else video.fps


def mean_of_pictures(
    folder: Folder,
    file: File,
    start: Seconds,
    end: Seconds,
    final: bool,
    chosen: RemoveFlicker = AUTO,
) -> MeanOfPictures | None:
    if file.kind != "video" or file.is_gif or chosen == OFF:
        return None
    if reads_original(file, final):
        movie, fps = original(folder, file), _original_fps(folder, file)
        skips_pictures = can_hold_pictures(file.path, moving_video(file))
    else:
        movie, fps = ready_proxy(folder, file), proxy_fps(folder, file)
        skips_pictures = False
    if chosen == AUTO:
        pictures = _auto_pictures_in_a_mean(
            flicker_in(folder, file, start, end, fps), fps
        )
    else:
        pictures = max(2, round(chosen * min(fps, MOST_PICTURES_A_SECOND)))
    if pictures is None:
        return None
    labels = _colour_labels(movie, movie.stat().st_mtime_ns)
    return MeanOfPictures(pictures, fps, labels, start, end - start, skips_pictures)


def clip_flicker(
    folder: Folder, clip: str, start: Seconds, end: Seconds | None
) -> ClipFlicker:
    files = {str(file.clip): file for file in clips(folder)}
    refuse_unknown_clip(clip, files)
    file = files[clip]
    start, end = clamp_range(
        start, end, moving_video(file).duration, "no picture", clip
    )
    fps = _original_fps(folder, file)
    found = flicker_in(folder, file, start, end, fps)
    return ClipFlicker(
        **found.model_dump(),
        clip=clip,
        start=start,
        end=end,
        looked=bool(_pictures_in_a_mean_by_lamp(fps)),
        pictures=_auto_pictures_in_a_mean(found, fps),
    )
