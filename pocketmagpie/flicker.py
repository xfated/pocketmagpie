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

AUTO: Literal["auto"] = "auto"
OFF: Literal["off"] = "off"
REMOVE_FLICKER = (
    "Evens out lamps and LEDs that flicker, by taking the mean of neighbouring "
    "pictures of the clip. auto looks for it and evens only footage that flickers; off "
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
MEASURING_VERSION = 1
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
# of a second can't tell paces apart that are closer.
BESIDE_THE_PACE: tuple[Hertz, ...] = (-5, -3.5, 3.5, 5)
LEVELS_OF_A_PULSE = 3
TIMES_THE_MOVEMENT = 3
# On two 60 fps clips without lamps at most 0.0005 of the picture seemed to pulse, and 0.002
# or more did in each second of a clip with a tree full of small LEDs in one corner.
SHARE_OF_THE_PICTURE = 0.001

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


def share_flickering(pictures: Pictures, fps: float, lamp: Hertz) -> float:
    pace = pace_seen(lamp, fps)
    if pace < SLOWEST_PACE or len(pictures) < FEWEST_PICTURES_TO_MEASURE:
        return 0.0
    beside = [pace + away for away in BESIDE_THE_PACE if 2 < pace + away < fps / 2]
    found, *others = _pulses(pictures, fps, [pace, *beside])
    movement = np.max(others, axis=0)
    pulsing = (found > LEVELS_OF_A_PULSE) & (found > TIMES_THE_MOVEMENT * movement)
    return float(pulsing.mean())


def _lamps_to_look_for(fps: float) -> list[Hertz]:
    if fps > MOST_PICTURES_A_SECOND:
        return []
    return [lamp for lamp in LAMPS if pictures_to_even(lamp, fps)]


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
    lamps = _lamps_to_look_for(fps)
    most = dict.fromkeys(lamps, 0.0)
    for pictures in _pictures(folder, file, start, end, fps):
        for lamp in lamps:
            most[lamp] = max(most[lamp], share_flickering(pictures, fps, lamp))
    lamp = max(lamps, key=most.__getitem__)
    found = most[lamp] >= SHARE_OF_THE_PICTURE
    return Flicker(lamp=lamp if found else None, share=round(most[lamp], 5))


def _seconds_reused_when_a_cut_moves(
    start: Seconds, end: Seconds, length: Seconds
) -> tuple[Seconds, Seconds]:
    last = min(max(math.ceil(end), math.floor(start) + 1), length)
    return max(0, min(math.floor(start), last - WINDOW_SECONDS)), last


def flicker_in(
    folder: Folder, file: File, start: Seconds, end: Seconds, fps: float
) -> Flicker:
    if not _lamps_to_look_for(fps):
        return Flicker(lamp=None, share=0)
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
        lamp = flicker_in(folder, file, start, end, fps).lamp
        pictures = pictures_to_even(lamp, fps) if lamp else None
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
        looked=bool(_lamps_to_look_for(fps)),
        pictures=pictures_to_even(found.lamp, fps) if found.lamp else None,
    )
