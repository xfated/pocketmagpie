import math
import re
import sys
import tempfile
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from difflib import SequenceMatcher
from functools import cache
from importlib.util import find_spec
from itertools import groupby, pairwise
from pathlib import Path
from statistics import median
from time import monotonic
from typing import Any, Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import fonts as font_set
from pocketmagpie.captions import (
    Segment,
    chosen_language,
    chosen_transcriber,
    hearing_key,
)
from pocketmagpie.colour import LUMA
from pocketmagpie.framing import cg_image, vision_box
from pocketmagpie.ink import Ink, hex_colour, ink_of
from pocketmagpie.lettering import (
    Likeness,
    Word,
    closest_fonts,
    comparable_letters,
    letters_between,
    letters_by_colour,
)
from pocketmagpie.notes import brief, is_invisible, place_rule
from pocketmagpie.presets import fit, h264, presets
from pocketmagpie.project import project_settings
from pocketmagpie.scan import Video, read_video
from pocketmagpie.scenes import colour_histogram
from pocketmagpie.song import (
    RATE,
    Band,
    decode_song,
    find_beats,
    lag_on_hits,
    later_by,
    song_path,
    tempo_of,
)
from pocketmagpie.song_place import SongPlace, nearest_the_reel, same_song
from pocketmagpie.sound.onsets import Onset, find_onsets
from pocketmagpie.sound.timeline import Lufs, loudness
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import (
    Folder,
    ReferenceSettings,
    Seconds,
    State,
    UserError,
    ask_user_to,
    file_hash,
    folder_settings,
    locked,
    refuse_claude,
    refuse_devices,
    refuse_links,
    short_fingerprint,
)
from pocketmagpie.tools import ffmpeg_filters, run_tool

READING_VERSION = 12
NAME_RULE = r"[a-z0-9_]{1,40}"
LONGEST_SECONDS = 10 * 60
TIMEOUT_BASE_SECONDS = 60
TIMEOUT_SECONDS_PER_SECOND = 10
LOOK_SAMPLES = 5
# Frames of this long are held at once while text is read.
TEXT_DECODE_SECONDS = 1
# Between two samples the movement of signs, bibs and timers filmed by hand changed by
# 0.018 of the picture or more, and that of a still caption by at most 0.002.
SCENE_TEXT_JOLT = 0.005
SCENE_TEXT_LEAST_READINGS = 6
TOO_LONG_TO_READ = (
    "Reading the words of the two videos took longer than checks.reading_seconds"
)
# Without this, ffmpeg drops the silence before a sound track that starts late.
KEEP_START = ("-af", "aresample=async=1:first_pts=0")
SONG_NOT_FOUND = (
    "The reference's sound was not found in the project's song. It is another song, "
    "version or speed."
)
HIDDEN_PLACE = "[hidden: it looks like a location]"
LONGEST_READ_TEXT = 300
COMMAND_NAMES = {"add", "list", "keep", "parts", "forget"}
# Chosen on a test reel of seven stock clips joined by known cuts, mixes, dips and
# flashes, with pans and pushes inside the shots, and on those clips alone (spec 8.14).
MEASURE_EDGE = 96
CUT_LEAD = 2.0
JUMP_LEAD = 4.0
CUT_SIDE_FRAMES = 2
FLASH_SECONDS = 0.25
RAMP_STEP = 0.01
MIX_MISFIT = 0.35
MIX_RISE = 0.9
MIX_EDGE = 0.1
SAME_PICTURE = 0.002
# On one real reel a caption that swaps changed 0.08 to 0.17 of the picture, and every
# real cut over 0.5.
CUT_LEAST_SHARE = 0.2
# Levels out of 255. Pictures that span fewer than FULL_RANGE_LEVELS, such as a night
# shot, are judged by fewer, down to what encoding noise alone does not reach. The frames
# of that reel span 124 to 145.
CHANGED_LEVELS = 12
CHANGED_LEAST_LEVELS = 3
FULL_RANGE_LEVELS = 120
# On that reel, 90 % of what a swap changed lay within a third of the height, in a band
# wider than tall; the rest was the footage moving.
CAPTION_MOST_ROWS = 0.35
CAPTION_CHANGE_SHARE = 0.9
BOX_SPARE_SHARE = 0.1
# On a real reel and its draft, shots of one clip came to at most 0.142 apart, and shots of
# different clips to at least 0.152.
SAME_CLIP = 0.15
CLIP_FRAMES = 5
RUN_FRAMES = 1.5
RUN_SHARE = 0.15
# Chosen against the synthetic reels in tests/test_reference.py (tiles, wipes, blurred
# cuts, flat frames with a subject, built sounds). Not measured on real reels yet.
TILE_PIXEL_SPAN = 0.15
TILE_MIN_SHARE = 0.3
TILE_STAGES = 3
TILE_STAGE_SHARE = 0.05
TILE_ONE_STEP = 0.6
TILE_EDGE = 0.05
TILE_BETWEEN = 0.1
TILE_BACK = 0.01
TILE_SETTLED = 0.2
TILE_CELL = 8
WIPE_FIT = 0.8
BAR_STILL = 6
BAR_BLACK = 30
BLUR_REACH = 0.2
BLUR_CALM = 0.5
BLUR_SHARE = 0.4
BLUR_FRAMES = 2
BLUR_CALM_FRAMES = 3
BLUR_DIRECTION = 0.5
BLUR_LEAST = 0.01
CENTRE_HOLE = 0.1
FLAT_LEVELS = 16
FLAT_TOLERANCE = 10 / 255
FLAT_EDGE = 0.04
FLAT_LEAST = 0.3
FLAT_MOST = 0.9
CUT_OUT_LEAST = 0.05
BOX_FILL = 0.8
CUT_OUT_FRAMES = 3
SOUND_LEAD_SECONDS = 0.3
SOUND_NEAR_SECONDS = 0.1
SOUND_STANDOUT_DB = 6
SOUND_STANDOUT_REACH = 6.0
SOUND_STANDOUT_LEAST = 3
WHOOSH_RISE = 0.12
# A title whose font changes at each cut is read a little differently each time.
TITLE_LEAST_READINGS = 3
TITLE_LEAST_LETTERS = 5
TITLE_ALIKE = 0.7
TITLE_GAP_SAMPLES = 2
TITLE_REACH = 0.05

Kind = Literal["cut", "mix", "dip", "flash", "tiles", "wipe", "zoom", "whip"]
Role = Literal["whoosh", "hit", "click", "tick"]
ROLE_OF_BAND: dict[Band, Role] = {"low": "hit", "mid": "click", "high": "tick"}
Picture = NDArray[np.uint8]
Pictures = NDArray[np.uint8]
Box = tuple[slice, slice]


class Transition(State):
    kind: Kind
    start: Seconds
    end: Seconds
    sure: float = Field(ge=0, le=1)


class Look(State):
    light: float
    contrast: float
    saturation: float
    warmth: float


class CutOut(State):
    start: Seconds
    end: Seconds
    colour: str
    share: float = Field(ge=0, le=1)


class ReferenceShot(State):
    shot: int
    start: Seconds
    end: Seconds
    length: Seconds
    clip: int
    look: Look
    then: Transition | None
    cut_out: CutOut | None = None


class Run(State):
    start: Seconds
    end: Seconds
    first_shot: int
    shots: int
    length: Seconds
    beats: float | None
    clips: list[int]


class PacePart(State):
    start: Seconds
    end: Seconds
    cuts: int
    average_shot: Seconds | None


class CutOnBeat(State):
    shot: int
    at: Seconds
    from_beat: Seconds
    on_beat: bool


class Rhythm(State):
    tempo: float
    beats: int
    on_beat: float
    cuts: list[CutOnBeat]


class SeenText(NamedTuple):
    text: str
    x: float
    y: float
    height: float
    width: float


Recognise = Callable[[Picture], list[SeenText]]


class ReadText(NamedTuple):
    seen: SeenText
    first_sample: int
    after_last_sample: int
    moves: bool


class OnScreenText(State):
    start: Seconds
    end: Seconds
    text: str
    x: float
    y: float
    height: float
    width: float
    moves: bool = Field(default=False, exclude_if=lambda moves: not moves)
    reel: Seconds | None = None
    reel_end: Seconds | None = None
    ink: Ink | None = None
    fonts: list[Likeness] = Field(default=[], exclude_if=lambda fonts: not fonts)


class SameSong(SongPlace):
    reel: Seconds


class SongFound(State):
    places: list[SongPlace]


class Shots(State):
    shots: list[ReferenceShot]


class HeardSound(State):
    at: Seconds
    role: Role
    change: Kind
    shot: int
    from_beat: Seconds | None


class Motion(State):
    sheets: list[str]
    every: Seconds


class Reading(State):
    name: str
    length: Seconds
    width: int
    height: int
    fps: float
    shots: list[ReferenceShot]
    runs: list[Run]
    pace: list[PacePart]
    rhythm: Rhythm | None
    sounds: list[HeardSound] | None
    text: list[OnScreenText] | None
    speech: list[Segment] | None
    loudness: list[Lufs | None]
    storyboards: list[str]
    stills: int
    motion: Motion
    missing: dict[str, str]
    song: SameSong | None = None


class Beats(State):
    times: list[Seconds]


class Onsets(State):
    onsets: list[Onset]


class Texts(State):
    texts: list[OnScreenText]


class Speech(State):
    segments: list[Segment]


class Levels(State):
    levels: list[Lufs | None]


class Measures(NamedTuple):
    histograms: list[NDArray[np.float32]]
    light: NDArray[np.float64]
    grey: NDArray[np.float64]
    box: Box
    only_captions: NDArray[np.bool_]

    @property
    def change(self) -> list[float]:
        return [0.0] + [distance(a, b) for a, b in pairwise(self.histograms)]

    @property
    def picture_change(self) -> list[float]:
        steps = np.abs(np.diff(self.grey, axis=0)).mean(axis=(1, 2))
        return [0.0, *steps.tolist()]


def references_folder(folder: Folder) -> Path:
    return folder.state / "references"


def is_reference_name(name: str) -> bool:
    return bool(re.fullmatch(NAME_RULE, name))


def added_reference_file(folder: Folder, name: str) -> Path:
    return references_folder(folder) / f"{name}.mp4"


def is_added(folder: Folder, name: str) -> bool:
    if not is_reference_name(name):
        return False
    path = added_reference_file(folder, name)
    inside = folder.root.resolve() / path.relative_to(folder.root)
    return path.is_file() and path.resolve() == inside


def followed_reference(folder: Folder) -> str | None:
    with suppress(UserError, OSError):
        named = brief(folder).reference
        if is_added(folder, named):
            return named
    return newest_reference(folder)


def reference_path(folder: Folder, name: str) -> tuple[Path, Video]:
    path = added_reference_file(folder, name)
    video = read_video(path) if is_reference_name(name) and path.is_file() else None
    if video is None:
        found = ", ".join(each["name"] for each in list_references(folder))
        raise UserError(
            f"There is no reference called {name}. Fix: choose from "
            f"{found or 'none yet'}, or {ask_user_to('reference add <file>')}."
        )
    return path, video


def reference_videos(folder: Folder) -> list[tuple[str, Video]]:
    found = sorted(references_folder(folder).glob("*.mp4"))
    return [(path.stem, video) for path in found if (video := read_video(path))]


def reference_row(name: str, video: Video) -> dict[str, Any]:
    return {
        "name": name,
        "length": round(video.duration, 2),
        "width": video.width,
        "height": video.height,
    }


def list_references(folder: Folder) -> list[dict[str, Any]]:
    return [reference_row(*each) for each in reference_videos(folder)]


def newest_reference(folder: Folder) -> str | None:
    added = (
        path
        for path in references_folder(folder).glob("*.mp4")
        if is_reference_name(path.stem) and path.is_file()
    )
    newest = max(added, key=lambda path: path.stat().st_mtime, default=None)
    return newest.stem if newest else None


def may_be_added(name: str) -> bool:
    return is_reference_name(name) and name not in COMMAND_NAMES


def _name_from(source: Path) -> str:
    return re.sub(r"[^a-z0-9_]", "_", source.stem.lower())[:40]


def free_reference_name(folder: Folder, source: Path) -> str:
    wanted = _name_from(source)
    base = wanted if may_be_added(wanted) else "inspo"
    name, number = base, 1
    while (references_folder(folder) / f"{name}.mp4").exists():
        number += 1
        end = f"_{number}"
        name = base[: 40 - len(end)] + end
    return name


def add_reference(folder: Folder, source: Path, name: str | None) -> str:
    # An editor session that added a file from anywhere on this Mac could then look at a
    # private file through the storyboard, which sends it to the model.
    refuse_claude(
        "Only the user adds a reference video, from a file on their Mac. "
        f"Fix: {ask_user_to('reference add <file>')}."
    )
    source = source.expanduser().resolve()
    if not source.is_file():
        raise UserError(f"{source.name} is not a file. Fix: give the path of a video")
    refuse_devices(source)
    name = name or _name_from(source)
    if not may_be_added(name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with 1 to 40 letters, "
            f"digits or _, other than {', '.join(sorted(COMMAND_NAMES))}"
        )
    video = read_video(source)
    if video is None:
        raise UserError(f"{source.name} has no picture. Fix: give a video")
    if video.duration > LONGEST_SECONDS:
        raise UserError(
            f"{source.name} is longer than {LONGEST_SECONDS // 60} minutes. "
            "Fix: give a reel or a trailer"
        )
    target = references_folder(folder) / f"{name}.mp4"
    with locked(folder.state / "stamps/references.lock"):
        if target.exists():
            raise UserError(f"The name {name} is used. Fix: choose another --name")
        refuse_links(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy(folder, source, video, target)
    return name


def _copy(folder: Folder, source: Path, video: Video, target: Path) -> None:
    width, height = fit(
        video.width, video.height, folder_settings(folder).reference.long_edge
    )
    proxy = presets(folder).proxy
    fps = min(video.fps, proxy.max_fps)
    track = best_track(probe_sound(source))
    sound = ["-map", f"0:a:{track.number}", "-c:a", "aac"] if track else ["-an"]
    picture = f"scale={width}:{height}:flags=area,fps={fps:.6g},setsar=1,format=yuv420p"
    encoder = h264(proxy.bitrate_mbps, keyframe_every=max(1, round(fps / 2)))
    run_tool(
        "ffmpeg",
        "-i",
        source,
        *("-map", "0:V:0", *sound, "-vf", picture, *encoder),
        output=target,
        folder=target.parent,
        timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * video.duration,
    )


def read_reference(folder: Folder, name: str) -> Reading:
    # Deferred: sheets imports this module for the review pack's reference check.
    from pocketmagpie.sheets import motion_sheets, reference_sheet

    path, video = reference_path(folder, name)
    settings = folder_settings(folder).reference
    shots, length = find_shots(path, video, settings)
    storyboards, stills = reference_sheet(
        folder, name, path, (video.width, video.height), shots
    )
    moving, every = motion_sheets(
        folder, name, path, video, length, settings.motion_every
    )
    parts = Parts(folder, path)
    beats = parts.beats()
    onsets = parts.onsets()
    song = parts.song(folder, project_settings(folder).song.reel_start, length)
    text = parts.text(video, settings.text_every, shots)
    if text is not None:
        text = parts.fonts(text, video, settings.text_every, shots)
    found_rhythm = None if beats is None else rhythm(shots, beats, settings.on_beat)
    beat = 60 / found_rhythm.tempo if found_rhythm else None
    return Reading(
        name=name,
        length=round(length, 3),
        width=video.width,
        height=video.height,
        fps=round(video.fps, 3),
        shots=shots,
        runs=runs(shots, video.fps, beat),
        pace=pace(shots, length, settings.pace_seconds),
        rhythm=found_rhythm,
        sounds=None
        if onsets is None
        else heard_sounds(onsets, shots, beats, settings.on_beat),
        text=None if text is None else with_reel_times(text, song),
        speech=parts.speech(length),
        loudness=parts.loudness(length),
        storyboards=storyboards,
        stills=stills,
        motion=Motion(sheets=moving, every=every),
        missing=parts.missing,
        song=song,
    )


def with_reel_times(
    texts: list[OnScreenText], song: SameSong | None
) -> list[OnScreenText]:
    return [each.model_copy(update=_reel_times(each, song)) for each in texts]


def _reel_times(text: OnScreenText, song: SameSong | None) -> dict[str, Seconds]:
    if song is None or not song.start <= text.start < song.end:
        return {}
    reel = round(text.start + song.reel, 3)
    if reel < 0:
        return {}
    return {"reel": reel, "reel_end": round(text.end + song.reel, 3)}


def find_shots(
    path: Path, video: Video, settings: ReferenceSettings
) -> tuple[list[ReferenceShot], Seconds]:
    pictures = small_pictures(path, video)
    length = len(pictures) / video.fps
    measures = measure(pictures)
    found = find_transitions(measures, video.fps, settings)
    shots = shots_between(found, length, pictures, video.fps, measures)
    return shots, length


def small_pictures(path: Path, video: Video) -> Pictures:
    width, height = fit(video.width, video.height, MEASURE_EDGE)
    small = ["-vf", f"scale={width}:{height}:flags=area", "-pix_fmt", "rgb24"]
    raw = run_tool(
        "ffmpeg",
        "-i",
        path,
        *("-map", "0:V:0", *small, "-f", "rawvideo"),
        timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * video.duration,
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)


def measure(pictures: Pictures) -> Measures:
    light = pictures.reshape(len(pictures), -1, 3) @ LUMA / 255
    grey = light.reshape(pictures.shape[:3])
    box = active_box(pictures)
    return Measures(
        [colour_histogram(picture) for picture in pictures],
        light.mean(axis=1),
        grey,
        box,
        _caption_changes(pictures[:, *box]),
    )


def _caption_changes(pictures: Pictures) -> NDArray[np.bool_]:
    found = [_only_a_caption_changed(a, b) for a, b in pairwise(pictures)]
    return np.array([False, *found])


def changed_pixels(before: Picture, after: Picture) -> NDArray[np.bool_]:
    low, high = np.percentile(np.stack([before, after]), [1, 99])
    levels = CHANGED_LEVELS * (high - low) / FULL_RANGE_LEVELS
    levels = min(CHANGED_LEVELS, max(CHANGED_LEAST_LEVELS, levels))
    return np.asarray(cv2.absdiff(before, after).max(axis=-1) > levels)


def changed_share(before: Picture, after: Picture) -> float:
    return float(changed_pixels(before, after).mean())


def _only_a_caption_changed(before: Picture, after: Picture) -> bool:
    changed = changed_pixels(before, after)
    if changed.mean() >= CUT_LEAST_SHARE:
        return False
    if not changed.any():
        return True
    rows = _narrowest(changed.sum(axis=1), CAPTION_CHANGE_SHARE)
    columns = _narrowest(changed.sum(axis=0), CAPTION_CHANGE_SHARE)
    return rows <= CAPTION_MOST_ROWS * len(changed) and columns > rows


def _narrowest(counts: NDArray[np.int_], share: float) -> int:
    reached = np.concatenate([[0], np.cumsum(counts)])
    wanted = share * reached[-1]
    ends = np.searchsorted(reached, reached + wanted)
    widths = ends - np.arange(len(reached))
    return int(widths[ends < len(reached)].min())


def active_box(pictures: Pictures) -> Box:
    rows = _between_bars(pictures)
    columns = _between_bars(pictures[:, rows].swapaxes(1, 2))
    return rows, columns


def black_box(pictures: Pictures) -> Box:
    bars = _still_black(pictures)
    rows, columns = bars.all(axis=1), bars.all(axis=0)
    top, bottom = _leading(rows), _leading(rows[::-1])
    left, right = _leading(columns), _leading(columns[::-1])
    return slice(top, len(rows) - bottom), slice(left, len(columns) - right)


def _still_black(pictures: Pictures) -> NDArray[np.bool_]:
    still = np.ptp(pictures, axis=0).max(axis=-1) <= BAR_STILL
    black = pictures.max(axis=(0, -1)) <= BAR_BLACK
    return still & black


def _between_bars(pictures: Pictures) -> slice:
    rows = pictures.shape[1]
    top, bottom = _bar_depth(pictures), _bar_depth(pictures[:, ::-1])
    return slice(top, rows - bottom) if top + bottom < rows else slice(0, rows)


def _bar_depth(pictures: Pictures) -> int:
    highest = np.maximum.accumulate(pictures.max(axis=(0, 2)).astype(int))
    lowest = np.minimum.accumulate(pictures.min(axis=(0, 2)).astype(int))
    even = (highest - lowest).max(axis=-1) <= BAR_STILL
    return max(_leading(even), _leading(_still_black(pictures).all(axis=1)))


def _leading(mask: NDArray[np.bool_]) -> int:
    return int(np.argmin(mask))


def distance(a: NDArray[np.float32], b: NDArray[np.float32]) -> float:
    return float(cv2.compareHist(a, b, cv2.HISTCMP_BHATTACHARYYA))


def find_transitions(
    measures: Measures, fps: float, settings: ReferenceSettings
) -> list[Transition]:
    longest = max(2, round(settings.longest_transition * fps))
    found = light_transitions(measures, fps, settings, longest)
    taken = {frame for each in found for frame in _frames(each, fps)}
    changes = tile_changes(measures, taken, fps, settings.cut, longest)
    found += changes
    taken |= {frame for each in changes for frame in _frames(each, fps)}
    found += cuts(measures, taken, fps, settings.cut)
    taken |= {round(each.start * fps) for each in found}
    taken |= _caption_jumps(measures)
    found += mixes(measures, taken, fps, settings.cut, longest)
    return named_by_blur(sorted(found, key=lambda each: each.start), measures, fps)


def _caption_jumps(measures: Measures) -> set[int]:
    change = measures.picture_change
    return {
        frame
        for frame in np.flatnonzero(measures.only_captions).tolist()
        if change[frame] >= JUMP_LEAD * max(_side(change, frame), SAME_PICTURE)
    }


def _frames(transition: Transition, fps: float) -> range:
    return range(round(transition.start * fps), round(transition.end * fps) + 1)


def light_transitions(
    measures: Measures, fps: float, settings: ReferenceSettings, longest: int
) -> list[Transition]:
    light, count = measures.light, len(measures.light)
    found: list[Transition] = []
    after_last = 0
    for first, last, dark in _extreme_runs(light, settings):
        if first == 0 or last == count - 1 or last - first >= longest:
            continue
        start, end = _ramp(light, first, last, dark, longest)
        if start < after_last:
            continue
        before = np.mean(measures.histograms[max(0, start - 2) : start], axis=0)
        after = np.mean(measures.histograms[end + 1 : end + 3], axis=0)
        far = distance(before, after)
        if far < settings.cut:
            continue
        short = end - start + 1 <= max(1, round(FLASH_SECONDS * fps))
        kind: Kind = "flash" if short and not dark else "dip"
        found.append(
            Transition(
                kind=kind,
                start=round(start / fps, 3),
                end=round((end + 1) / fps, 3),
                sure=round(min(1.0, far / (2 * settings.cut)), 2),
            )
        )
        after_last = end + 1
    return found


def _extreme_runs(
    light: NDArray[np.float64], settings: ReferenceSettings
) -> list[tuple[int, int, bool]]:
    runs: list[tuple[int, int, bool]] = []
    for frame, value in enumerate(light):
        dark = bool(value <= settings.dark)
        if not dark and value < settings.bright:
            continue
        if runs and runs[-1][1] == frame - 1 and runs[-1][2] == dark:
            runs[-1] = (runs[-1][0], frame, dark)
        else:
            runs.append((frame, frame, dark))
    return runs


def _ramp(
    light: NDArray[np.float64], first: int, last: int, dark: bool, longest: int
) -> tuple[int, int]:
    toward = -1 if dark else 1
    start, end = first, last
    while (
        start > 1
        and last - start < longest
        and toward * (light[start - 1] - light[start - 2]) > RAMP_STEP
    ):
        start -= 1
    while (
        end < len(light) - 3
        and end - start < longest
        and toward * (light[end + 1] - light[end + 2]) > RAMP_STEP
    ):
        end += 1
    return start, end


def cuts(
    measures: Measures, taken: set[int], fps: float, threshold: float
) -> list[Transition]:
    colour, picture = measures.change, measures.picture_change
    moving = [n for n in range(1, len(picture)) if picture[n] > SAME_PICTURE]
    leads = {}
    for frame in moving:
        if frame in taken or measures.only_captions[frame]:
            continue
        colour_lead = colour[frame] / max(_side(colour, frame), 1e-6)
        picture_side = _side(picture, frame)
        if picture_side <= SAME_PICTURE:
            picture_side = _moving_side(picture, moving, frame)
            is_cut = (
                colour[frame] >= threshold or picture[frame] >= JUMP_LEAD * picture_side
            )
        else:
            by_colour = colour[frame] >= threshold and colour_lead >= CUT_LEAD
            is_cut = by_colour or picture[frame] / picture_side >= JUMP_LEAD
        if is_cut:
            leads[frame] = max(colour_lead, picture[frame] / max(picture_side, 1e-6))
    flashes = _flashes_inside_shots(sorted(leads), measures, fps, threshold)
    return [
        Transition(
            kind="cut",
            start=round(frame / fps, 3),
            end=round(frame / fps, 3),
            sure=round(1 - 1 / lead, 2),
        )
        for frame, lead in sorted(leads.items())
        if frame not in flashes
    ]


def _moving_side(change: list[float], moving: list[int], frame: int) -> float:
    place = bisect_left(moving, frame)
    near = moving[max(0, place - CUT_SIDE_FRAMES) : place]
    near += moving[place + 1 : place + 1 + CUT_SIDE_FRAMES]
    return max((change[n] for n in near), default=0.0)


def _side(change: list[float], frame: int) -> float:
    near = range(frame - CUT_SIDE_FRAMES, frame + CUT_SIDE_FRAMES + 1)
    return max(
        (change[n] for n in near if n != frame and 0 < n < len(change)), default=0.0
    )


def _flashes_inside_shots(
    frames: list[int], measures: Measures, fps: float, threshold: float
) -> set[int]:
    shortest = max(1, round(FLASH_SECONDS * fps))
    inside = set()
    for first, last in pairwise(frames):
        same = distance(measures.histograms[first - 1], measures.histograms[last])
        if last - first <= shortest and same < threshold:
            inside |= {first, last}
    return inside


def far_windows(measures: Measures, longest: int, threshold: float) -> list[range]:
    half = longest // 2
    count = len(measures.histograms)
    far = {
        middle: distance(
            measures.histograms[middle - half], measures.histograms[middle + half]
        )
        for middle in range(half, count - half)
    }
    return [
        range(middle - half, middle + half + 1)
        for middle in sorted(far, key=lambda m: (-far[m], m))
        if far[middle] >= threshold
    ]


def tile_changes(
    measures: Measures, taken: set[int], fps: float, threshold: float, longest: int
) -> list[Transition]:
    found: list[Transition] = []
    blocked = set(taken)
    for window in far_windows(measures, longest, threshold):
        if blocked & set(window):
            continue
        first, last = _around_change(measures.histograms, window)
        change = tile_change(measures.grey, first, last)
        if change is None:
            continue
        kind, start, end, sure = change
        if not _lasts(measures, start, end, longest, threshold):
            continue
        each = Transition(
            kind=kind,
            start=round(start / fps, 3),
            end=round((end + 1) / fps, 3),
            sure=sure,
        )
        found.append(each)
        blocked |= set(_frames(each, fps))
    return found


def _around_change(
    histograms: list[NDArray[np.float32]], window: range
) -> tuple[int, int]:
    first, last = window.start, window.stop - 1
    reach = TILE_SETTLED * distance(histograms[first], histograms[last])
    settled_first = _settled(histograms, window, first, reach)
    settled_last = _settled(histograms, window[::-1], last, reach)
    return first + max(settled_first - 1, 0), last - max(settled_last - 1, 0)


def _settled(
    histograms: list[NDArray[np.float32]], frames: range, anchor: int, reach: float
) -> int:
    near = [distance(histograms[each], histograms[anchor]) <= reach for each in frames]
    return _leading(np.array(near))


def _lasts(
    measures: Measures, start: int, end: int, longest: int, threshold: float
) -> bool:
    count = len(measures.histograms)
    before = measures.histograms[max(0, start - 1 - longest)]
    after = measures.histograms[min(count - 1, end + 1 + longest)]
    return distance(before, after) >= threshold


def tile_change(
    grey: NDArray[np.float64], first: int, last: int
) -> tuple[Kind, int, int, float] | None:
    span = np.abs(grey[last] - grey[first])
    changing = span >= TILE_PIXEL_SPAN
    if changing.mean() < TILE_MIN_SHARE:
        return None
    between = grey[first + 1 : last]
    to_first = np.abs(between - grey[first])[:, changing]
    to_last = np.abs(between - grey[last])[:, changing]
    closer_to_last = to_last < to_first
    went_back = (closer_to_last[:-1] & ~closer_to_last[1:]).any(axis=0).mean()
    if went_back > TILE_BACK:
        return None
    switched = closer_to_last.mean(axis=1)
    steps = np.diff(switched, prepend=0, append=1)
    if (steps >= TILE_STAGE_SHARE).sum() < TILE_STAGES or steps.max() >= TILE_ONE_STEP:
        return None
    off_ends = np.minimum(to_first, to_last) / span[changing]
    partly = np.flatnonzero((switched > TILE_EDGE) & (switched < 1 - TILE_EDGE))
    worst = float(off_ends.mean(axis=1)[partly].max())
    if worst > TILE_BETWEEN:
        return None
    start = first + 1 + int(np.flatnonzero(switched > TILE_EDGE)[0])
    end = first + 1 + int(np.flatnonzero(switched < 1 - TILE_EDGE)[-1])
    kind: Kind = (
        "wipe" if switch_follows_position(grey, first, last, changing) else "tiles"
    )
    return kind, start, end, round(max(0.0, 1 - 2 * worst), 2)


def switch_follows_position(
    grey: NDArray[np.float64], first: int, last: int, changing: NDArray[np.bool_]
) -> bool:
    frames = grey[first : last + 1]
    closer_to_last = np.abs(frames - grey[last]) < np.abs(frames - grey[first])
    switch_frame = closer_to_last.argmax(axis=0)[changing]
    rows, columns = np.nonzero(changing)
    cells = (rows // TILE_CELL) * changing.shape[1] + columns // TILE_CELL
    middles = []
    for cell in np.unique(cells):
        members = cells == cell
        middles.append(
            (
                columns[members].mean(),
                rows[members].mean(),
                median(switch_frame[members]),
            )
        )
    x, y, switched_at = np.array(middles).T
    return plane_fit(x, y, switched_at) >= WIPE_FIT


def plane_fit(
    x: NDArray[np.float64], y: NDArray[np.float64], z: NDArray[np.float64]
) -> float:
    design = np.stack([x, y, np.ones_like(x)], axis=1)
    coefficients = np.linalg.lstsq(design, z, rcond=None)[0]
    spread = float(((z - z.mean()) ** 2).sum())
    if spread == 0:
        return 0.0
    return 1 - float(((z - design @ coefficients) ** 2).sum()) / spread


def mixes(
    measures: Measures, taken: set[int], fps: float, threshold: float, longest: int
) -> list[Transition]:
    found = []
    for window in far_windows(measures, longest, threshold):
        if taken & set(window):
            continue
        bounds = mix_bounds(measures.grey, window.start, window.stop - 1)
        if bounds is None:
            continue
        start, end, misfit = bounds
        found.append(
            Transition(
                kind="mix",
                start=round(start / fps, 3),
                end=round((end + 1) / fps, 3),
                sure=round(max(0.0, 1 - misfit), 2),
            )
        )
        taken |= set(window)
    return found


def mix_bounds(
    grey: NDArray[np.float64], first: int, last: int
) -> tuple[int, int, float] | None:
    blend = blend_fit(grey, first, last)
    if blend is None or blend[1] > MIX_MISFIT:
        return None
    alphas, misfit = blend
    inside = np.flatnonzero((alphas > MIX_EDGE) & (alphas < 1 - MIX_EDGE))
    if not len(inside):
        return None
    return first + 1 + int(inside[0]), first + 1 + int(inside[-1]), misfit


def blend_fit(
    grey: NDArray[np.float64], first: int, last: int
) -> tuple[NDArray[np.float64], float] | None:
    start = grey[first].ravel()
    span = grey[last].ravel() - start
    size = float(span @ span)
    if size == 0 or last - first < 2:
        return None
    between = grey[first + 1 : last].reshape(last - first - 1, -1) - start
    alphas = between @ span / size
    rest = between - np.outer(alphas, span)
    misfit = float(np.linalg.norm(rest) / (math.sqrt(len(between)) * math.sqrt(size)))
    if np.ptp(alphas) == 0:
        return None
    rising = np.corrcoef(np.arange(len(alphas)), alphas)[0, 1]
    if rising < MIX_RISE:
        return None
    return alphas, misfit


def shots_between(
    found: list[Transition],
    length: Seconds,
    pictures: Pictures,
    fps: float,
    measures: Measures,
) -> list[ReferenceShot]:
    starts = [0.0, *(each.end for each in found)]
    ends = [*(each.start for each in found), length]
    thens: list[Transition | None] = [*found, None]
    spans = [
        (round(start * fps), max(round(end * fps), round(start * fps) + 1))
        for start, end in zip(starts, ends, strict=True)
    ]
    clips = clip_numbers(measures.grey[:, *measures.box], spans)
    black = black_box(pictures)
    shots = []
    for number, (start, end, then, clip, (first, last)) in enumerate(
        zip(starts, ends, thens, clips, spans, strict=True), 1
    ):
        shots.append(
            ReferenceShot(
                shot=number,
                start=round(start, 3),
                end=round(end, 3),
                length=round(end - start, 3),
                clip=clip,
                look=look(pictures, first, last),
                then=then,
                cut_out=cut_out(pictures, first, last, fps, black),
            )
        )
    return shots


def clip_numbers(
    grey: NDArray[np.float64], spans: Sequence[tuple[int, int]]
) -> list[int]:
    clips: list[NDArray[np.float64]] = []
    numbers = []
    for first, stop in spans:
        frames = _unit_frames(grey, first, stop)
        apart = [1 - float((frames @ seen.T).max()) for seen in clips]
        if apart and min(apart) < SAME_CLIP:
            number = int(np.argmin(apart))
            clips[number] = np.vstack([clips[number], frames])
        else:
            number = len(clips)
            clips.append(frames)
        numbers.append(number + 1)
    return numbers


def _unit_frames(
    grey: NDArray[np.float64], first: int, stop: int
) -> NDArray[np.float64]:
    chosen = np.linspace(first, max(stop, first + 1) - 1, CLIP_FRAMES).astype(int)
    frames = grey[np.unique(chosen.clip(0, len(grey) - 1))]
    flat = frames.reshape(len(frames), -1)
    flat = flat - flat.mean(axis=1, keepdims=True)
    size = np.linalg.norm(flat, axis=1, keepdims=True)
    return np.where(size > 1e-6, flat / np.maximum(size, 1e-6), 0.0)


def runs(shots: Sequence[ReferenceShot], fps: float, beat: Seconds | None) -> list[Run]:
    groups: list[list[ReferenceShot]] = []
    for shot in shots:
        if groups and _about_as_long(shot, groups[-1][0], fps):
            groups[-1].append(shot)
        else:
            groups.append([shot])
    return [_run(group, beat) for group in groups]


def _about_as_long(shot: ReferenceShot, first: ReferenceShot, fps: float) -> bool:
    allowed = max(RUN_FRAMES / fps, RUN_SHARE * first.length)
    return abs(shot.length - first.length) <= allowed + 0.001


def _run(shots: list[ReferenceShot], beat: Seconds | None) -> Run:
    length = median(shot.length for shot in shots)
    return Run(
        start=shots[0].start,
        end=shots[-1].end,
        first_shot=shots[0].shot,
        shots=len(shots),
        length=round(length, 3),
        beats=None if beat is None else round(length / beat, 2),
        clips=[shot.clip for shot in shots],
    )


def first_of_each_clip(clips: Sequence[int]) -> list[int]:
    return [place for place, clip in enumerate(clips) if clip not in clips[:place]]


def look(pictures: Pictures, first: int, last: int) -> Look:
    frames = np.linspace(first, min(last, len(pictures)) - 1, LOOK_SAMPLES).round()
    chosen = pictures[np.unique(frames.astype(int))]
    rgb = chosen.reshape(-1, 3) / 255
    light = rgb @ LUMA
    hsv = cv2.cvtColor(chosen.reshape(-1, 1, 3), cv2.COLOR_RGB2HSV)
    values = {
        "light": light.mean(),
        "contrast": np.percentile(light, 99) - np.percentile(light, 1),
        "saturation": hsv[:, 0, 1].mean() / 255,
        "warmth": (rgb[:, 0] - rgb[:, 2]).mean(),
    }
    return Look(**{name: round(float(value), 3) for name, value in values.items()})


class ShotSpan(NamedTuple):
    start: Seconds
    end: Seconds
    length: Seconds


def pace(
    shots: Sequence[ReferenceShot | ShotSpan], length: Seconds, part: Seconds
) -> list[PacePart]:
    parts = []
    for number in range(math.ceil(length / part - 1e-6)):
        start, end = number * part, min((number + 1) * part, length)
        inside = [s for s in shots if start <= (s.start + s.end) / 2 < end]
        cut_count = sum(start <= s.start < end for s in shots[1:])
        parts.append(
            PacePart(
                start=round(start, 3),
                end=round(end, 3),
                cuts=cut_count,
                average_shot=(
                    round(sum(s.length for s in inside) / len(inside), 3)
                    if inside
                    else None
                ),
            )
        )
    return parts


def rhythm(
    shots: list[ReferenceShot], beats: list[Seconds], near: Seconds
) -> Rhythm | None:
    if len(beats) < 2:
        return None
    found = [
        _on_beat(shot.shot + 1, shot.then.start, beats, near)
        for shot in shots
        if shot.then
    ]
    return Rhythm(
        tempo=tempo_of(beats),
        beats=len(beats),
        on_beat=round(sum(c.on_beat for c in found) / len(found), 2) if found else 0,
        cuts=found,
    )


def _on_beat(shot: int, at: Seconds, beats: list[Seconds], near: Seconds) -> CutOnBeat:
    gap = _beat_gap(at, beats)
    return CutOnBeat(
        shot=shot, at=at, from_beat=round(gap, 3), on_beat=abs(gap) <= near
    )


def _beat_gap(at: Seconds, beats: list[Seconds]) -> Seconds:
    return at - min(beats, key=lambda beat: abs(beat - at))


def heard_sounds(
    onsets: list[Onset],
    shots: list[ReferenceShot],
    beats: list[Seconds] | None,
    on_beat: Seconds,
) -> list[HeardSound]:
    changes = [(each.then, each.shot + 1) for each in shots if each.then]
    nearest = [_nearest_change(each, changes) for each in onsets]
    music = [each for each, change in zip(onsets, nearest, strict=True) if not change]
    heard = []
    for onset, lined_up in zip(onsets, nearest, strict=True):
        gap = _beat_gap(onset.at, beats) if beats else None
        if lined_up is None or (gap is not None and abs(gap) <= on_beat):
            continue
        if onset.strength < _standout_level(onset, music):
            continue
        change, shot = lined_up
        role: Role = "whoosh" if onset.rise >= WHOOSH_RISE else ROLE_OF_BAND[onset.band]
        heard.append(
            HeardSound(
                at=onset.at,
                role=role,
                change=change.kind,
                shot=shot,
                from_beat=None if gap is None else round(gap, 3),
            )
        )
    return heard


def _standout_level(onset: Onset, music: list[Onset]) -> float:
    same_band = [each for each in music if each.band == onset.band]
    nearby = [
        each for each in same_band if abs(each.at - onset.at) <= SOUND_STANDOUT_REACH
    ]
    usual = nearby if len(nearby) >= SOUND_STANDOUT_LEAST else same_band
    if not usual:
        return -math.inf
    return median(each.strength for each in usual) + SOUND_STANDOUT_DB


def _nearest_change(
    onset: Onset, changes: list[tuple[Transition, int]]
) -> tuple[Transition, int] | None:
    lead = SOUND_LEAD_SECONDS if onset.rise >= WHOOSH_RISE else SOUND_NEAR_SECONDS
    reached = [
        each
        for each in changes
        if each[0].start - lead <= onset.at <= each[0].end + SOUND_NEAR_SECONDS
    ]
    return min(reached, key=lambda each: _gap(onset.at, each[0]), default=None)


def _gap(at: Seconds, change: Transition) -> Seconds:
    return max(change.start - at, at - change.end, 0)


class Parts:
    def __init__(
        self, folder: Folder, path: Path, stop_reading_at: float | None = None
    ) -> None:
        self.path = path
        self.stop_reading_at = stop_reading_at
        self.settings = folder_settings(folder).reference
        self.missing: dict[str, str] = {}
        self.cache = folder.state / "cache/references"
        self.key = short_fingerprint([READING_VERSION, file_hash(path)])
        self.track = best_track(probe_sound(path))
        self._decoded: NDArray[np.float32] | None = None

    def _kept_path(self, part: str) -> Path:
        return self.cache / f"{self.path.stem}-{self.key}-{part}.json"

    def _read_part(self, part: str) -> str:
        if sys.platform == "darwin" or self._kept_path(part).exists():
            return part
        return f"{part}-rapidocr"

    def _kept[T: State](
        self, part: str, kind: type[T], make: Callable[[], T]
    ) -> T | None:
        path = self._kept_path(part)
        if path.exists():
            return kind.load(path)
        try:
            made = make()
        except UserError as error:
            self.missing[part.split("-")[0]] = str(error)
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        made.save(path)
        return made

    def _no_sound(self, part: str) -> bool:
        if self.track is None:
            self.missing[part] = "The reference has no sound."
        return self.track is None

    def beats(self) -> list[Seconds] | None:
        if self._no_sound("rhythm"):
            return None
        kept = self._kept("rhythm", Beats, self._find_beats)
        return kept.times if kept else None

    def _find_beats(self) -> Beats:
        samples = self._samples()
        beats, _ = find_beats(samples)
        return Beats(times=later_by(lag_on_hits(beats, samples), beats))

    def _samples(self) -> NDArray[np.float32]:
        if self._decoded is None:
            raw = run_tool(
                *("ffmpeg", "-i", self.path, "-map", "0:a:0", *KEEP_START),
                *("-ac", "1", "-ar", str(RATE), "-f", "f32le"),
                timeout=TIMEOUT_BASE_SECONDS + LONGEST_SECONDS,
            )
            self._decoded = np.frombuffer(raw, np.float32)
        return self._decoded

    def onsets(self) -> list[Onset] | None:
        if self._no_sound("sounds"):
            return None
        kept = self._kept(
            "sounds", Onsets, lambda: Onsets(onsets=find_onsets(self._samples()))
        )
        return kept.onsets if kept else None

    def loudness(self, length: Seconds) -> list[Lufs | None]:
        if self._no_sound("loudness"):
            return []
        kept = self._kept(
            "loudness", Levels, lambda: Levels(levels=self._levels(length))
        )
        return kept.levels if kept else []

    def _levels(self, length: Seconds) -> list[Lufs | None]:
        self.cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.cache, prefix="work-") as scratch:
            wav = Path(scratch) / "sound.wav"
            run_tool(
                *("ffmpeg", "-i", self.path, "-map", "0:a:0", *KEEP_START),
                *("-ac", "1", "-c:a", "pcm_s16le"),
                output=wav,
                folder=Path(scratch),
                timeout=TIMEOUT_BASE_SECONDS + length,
            )
            return loudness(wav, Path(scratch), length)

    def speech(self, length: Seconds) -> list[Segment] | None:
        if self._no_sound("speech"):
            return None
        transcriber = chosen_transcriber()
        language = chosen_language(None)
        source = short_fingerprint([*hearing_key(transcriber), language])

        def heard() -> Speech:
            transcriber.check_ready()
            self.cache.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.cache, prefix="work-") as scratch:
                said = transcriber.transcribe(
                    self.path, 0, length, language, Path(scratch)
                )
            return Speech(segments=[_cleaned_line(line) for line in said])

        kept = self._kept(f"speech-{source}", Speech, heard)
        return kept.segments if kept else None

    def text(
        self, video: Video, every: Seconds, shots: Sequence[ReferenceShot]
    ) -> list[OnScreenText] | None:
        if not can_read_text():
            self.missing["text"] = (
                "Reading text needs RapidOCR, which is not installed. Fix: just setup"
            )
            return None
        kept = self._kept(
            self._read_part(f"text-{every:g}-{short_fingerprint(_spans_of(shots))}"),
            Texts,
            lambda: Texts(
                texts=read_texts(self.path, video, every, shots, self._recognise)
            ),
        )
        return kept.texts if kept else None

    def _recognise(self, picture: Picture) -> list[SeenText]:
        if self.stop_reading_at is not None and monotonic() > self.stop_reading_at:
            raise UserError(TOO_LONG_TO_READ)
        return recognise_text(picture)

    def fonts(
        self,
        texts: list[OnScreenText],
        video: Video,
        every: Seconds,
        shots: Sequence[ReferenceShot],
    ) -> list[OnScreenText]:
        if " drawtext " not in ffmpeg_filters():
            self.missing["fonts"] = (
                "This ffmpeg can't draw text (no drawtext filter). Fix: just setup"
            )
            return texts
        if left := len(font_set.not_fetched_by_default()):
            self.missing["fonts"] = (
                f"Fonts of the set not downloaded, so not compared: {left}. "
                f"Fix: {font_set.FETCH_COMMAND}"
            )
        there = font_set.downloaded()
        if not there:
            return texts

        def frames(wanted: range) -> Pictures:
            return _window(self.path, video, wanted)

        count = round(video.duration * video.fps)
        compared = short_fingerprint([sorted(there), _spans_of(shots)])
        kept = self._kept(
            self._read_part(f"fonts-{every:g}-{compared}"),
            Texts,
            lambda: Texts(
                texts=with_fonts(texts, frames, count, video.fps, there, shots)
            ),
        )
        return kept.texts if kept else texts

    def song(
        self, folder: Folder, reel_start: Seconds, length: Seconds
    ) -> SameSong | None:
        if self._no_sound("song"):
            return None
        path = song_path(folder)
        if not path.is_file():
            self.missing["song"] = "The project has no song."
            return None
        kept = self._kept(
            f"song-{short_fingerprint(file_hash(path))}",
            SongFound,
            lambda: SongFound(places=same_song(self._samples(), decode_song(path))),
        )
        if kept is None:
            return None
        if not kept.places:
            self.missing["song"] = SONG_NOT_FOUND
            return None
        place = nearest_the_reel(kept.places, reel_start, length)
        return SameSong(**place.model_dump(), reel=round(place.at - reel_start, 3))

    def shots(self, video: Video) -> list[ReferenceShot]:
        settings = self.settings
        found = [
            settings.cut,
            settings.dark,
            settings.bright,
            settings.longest_transition,
        ]
        kept = self._kept(
            f"shots-{short_fingerprint(found)}",
            Shots,
            lambda: Shots(shots=find_shots(self.path, video, settings)[0]),
        )
        return kept.shots if kept else []


def _spans_of(shots: Sequence[ReferenceShot]) -> list[tuple[Seconds, Seconds]]:
    return [(shot.start, shot.end) for shot in shots]


def can_read_text() -> bool:
    return sys.platform == "darwin" or find_spec("rapidocr") is not None


def read_texts(
    path: Path,
    video: Video,
    every: Seconds,
    shots: Sequence[ReferenceShot | ShotSpan],
    recognise: Recognise | None = None,
) -> list[OnScreenText]:
    count = round(video.duration * video.fps)

    def frames(wanted: range) -> Pictures:
        return _window(path, video, wanted)

    found = find_texts(
        _sample_frames(count, every * video.fps),
        frames,
        count,
        video.fps,
        recognise or recognise_text,
    )
    return with_ink(merged_titles(found, every), frames, count, video.fps, shots)


def with_ink(
    texts: Sequence[OnScreenText],
    frames: Callable[[range], Pictures],
    count: int,
    fps: float,
    shots: Sequence[ReferenceShot | ShotSpan],
) -> list[OnScreenText]:
    return [
        text
        if text.moves
        else text.model_copy(
            update={"ink": _ink(text, texts, frames, count, fps, shots)}
        )
        for text in texts
    ]


def _ink(
    text: OnScreenText,
    texts: Sequence[OnScreenText],
    frames: Callable[[range], Pictures],
    count: int,
    fps: float,
    shots: Sequence[ReferenceShot | ShotSpan],
) -> Ink | None:
    for before, after in _at_its_edges(text, texts, frames, count, fps, shots):
        if found := ink_of(before, after, _rows_of(text, len(before))):
            return found
    return None


def _at_its_edges(
    text: OnScreenText,
    texts: Sequence[OnScreenText],
    frames: Callable[[range], Pictures],
    count: int,
    fps: float,
    shots: Sequence[ReferenceShot | ShotSpan],
) -> Iterator[tuple[Picture, Picture]]:
    start, end = round(text.start * fps), round(text.end * fps)
    appears, leaves = (start - 1, start), (end, end - 1)

    def other_words_behind(pair: tuple[int, int]) -> bool:
        return any(
            other is not text
            and abs(other.y - text.y) < (other.height + text.height) / 2
            and round(other.start * fps) <= pair[0] < round(other.end * fps)
            for other in texts
        )

    for behind, shown in sorted((appears, leaves), key=other_words_behind):
        if not 0 <= behind < count or not _in_one_shot(behind, shown, shots, fps):
            continue
        first = min(behind, shown)
        pictures = frames(range(first, first + 2))
        if len(pictures) < 2:
            continue
        yield pictures[behind - first], pictures[shown - first]


def with_fonts(
    texts: Sequence[OnScreenText],
    frames: Callable[[range], Pictures],
    count: int,
    fps: float,
    fonts: dict[str, Path],
    shots: Sequence[ReferenceShot | ShotSpan],
) -> list[OnScreenText]:
    words = [_letters_seen(text, texts, frames, count, fps, shots) for text in texts]
    return [
        text.model_copy(update={"fonts": found})
        for text, found in zip(texts, closest_fonts(words, fonts), strict=True)
    ]


# On a real reel only the first word had a clean frame beside it: the others swapped from
# one to the next. So letters are also told by their colour, at three places in their time.
def _letters_seen(
    text: OnScreenText,
    texts: Sequence[OnScreenText],
    frames: Callable[[range], Pictures],
    count: int,
    fps: float,
    shots: Sequence[ReferenceShot | ShotSpan],
) -> list[Word]:
    letters = None if text.moves else comparable_letters(text.text)
    if letters is None:
        return []
    found = [
        letters_between(before, after, _box_of(text, before), letters)
        for before, after in _at_its_edges(text, texts, frames, count, fps, shots)
    ]
    start, end = round(text.start * fps), round(text.end * fps)
    for frame in sorted({start, (start + end) // 2, end - 1}):
        for picture in frames(range(frame, frame + 1)):
            found.append(letters_by_colour(picture, _box_of(text, picture), letters))
    return [word for word in found if word]


def _box_of(text: OnScreenText, picture: Picture) -> Box:
    height, across = picture.shape[:2]
    left, right = text.x - text.width / 2, text.x + text.width / 2
    spare = BOX_SPARE_SHARE * text.height * height
    columns = slice(
        max(0, round(left * across - spare)),
        min(across, round(right * across + spare)),
    )
    return _rows_of(text, height), columns


def _rows_of(text: OnScreenText, height: int) -> slice:
    top, bottom = (text.y - text.height / 2, text.y + text.height / 2)
    return slice(max(0, round(top * height)), min(height, round(bottom * height)))


def _in_one_shot(
    one: int, other: int, shots: Sequence[ReferenceShot | ShotSpan], fps: float
) -> bool:
    return any(
        {one, other} <= set(range(round(shot.start * fps), round(shot.end * fps)))
        for shot in shots
    )


def merged_titles(texts: Sequence[OnScreenText], every: Seconds) -> list[OnScreenText]:
    chains: list[list[OnScreenText]] = []
    for text in texts:
        chain = next((c for c in chains if _goes_on(c, text, every)), None)
        if chain is None:
            chains.append([text])
        else:
            chain.append(text)
    merged = [text for chain in chains for text in _as_one(chain)]
    return sorted(merged, key=lambda span: (span.start, span.text))


def _goes_on(chain: list[OnScreenText], text: OnScreenText, every: Seconds) -> bool:
    last = chain[-1]
    same_again = text_key(text.text) == text_key(last.text)
    if same_again and text.start > last.end + 0.002:
        return False
    return (
        max(abs(text.x - last.x), abs(text.y - last.y)) <= TITLE_REACH
        and text.start - max(each.end for each in chain)
        <= TITLE_GAP_SAMPLES * every + 0.002
        and any(_read_alike(text.text, usual.text) for usual in _most_read(chain))
    )


def _read_alike(one: str, other: str) -> bool:
    keys = text_key(one), text_key(other)
    return (
        len(one.split()) == len(other.split())
        and re.findall(r"\d+", one) == re.findall(r"\d+", other)
        and min(map(len, keys)) >= TITLE_LEAST_LETTERS
        and SequenceMatcher(None, *keys).ratio() >= TITLE_ALIKE
    )


def _most_read(chain: list[OnScreenText]) -> list[OnScreenText]:
    readings = Counter(each.text for each in chain)
    most = max(readings.values())
    return [each for each in chain if readings[each.text] == most]


def _as_one(chain: list[OnScreenText]) -> list[OnScreenText]:
    if len(chain) < TITLE_LEAST_READINGS or not _flickers(chain):
        return chain
    span = {"start": chain[0].start, "end": max(each.end for each in chain)}
    return [_most_read(chain)[0].model_copy(update=span)]


def _flickers(chain: list[OnScreenText]) -> bool:
    turns = [key for key, _ in groupby(text_key(each.text) for each in chain)]
    return len(turns) > len(set(turns))


def _sample_frames(count: int, step: float) -> list[int]:
    return [
        frame
        for frame in range(count)
        if math.floor((frame + 1e-6) / step) > math.floor((frame - 1 + 1e-6) / step)
    ]


def _window(path: Path, video: Video, wanted: range) -> Pictures:
    # Half a frame early, so that rounding of the times can't skip the first one.
    seek = f"{max(0.0, (wanted.start - 0.5) / video.fps):.6f}"
    args: list[str | Path] = ["-ss", seek, "-i", path, "-map", "0:V:0"]
    args += ["-frames:v", str(len(wanted)), "-fps_mode", "passthrough"]
    args += ["-pix_fmt", "rgb24", "-f", "rawvideo"]
    raw = run_tool(
        "ffmpeg",
        *args,
        timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * video.duration,
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, video.height, video.width, 3)


class _FrameReader:
    def __init__(
        self, frames: Callable[[range], Pictures], recognise: Recognise
    ) -> None:
        self.frames = frames
        self.recognise = recognise
        self.window = range(0)
        self.pictures: Pictures = np.empty(0, np.uint8)
        self.readings: dict[int, dict[str, SeenText]] = {}

    def read(self, frame: int, picture: Picture) -> dict[str, SeenText]:
        if frame not in self.readings:
            found: dict[str, SeenText] = {}
            for each in self.recognise(picture):
                found.setdefault(text_key(each.text), each)
            self.readings[frame] = found
        return self.readings[frame]

    def first_frame_where(self, window: range, key: str, *, shown: bool) -> int:
        low, high = window.start, window.stop
        while low < high:
            middle = (low + high) // 2
            if (key in self.read_in(window, middle)) == shown:
                high = middle
            else:
                low = middle + 1
        return low

    def read_in(self, window: range, frame: int) -> dict[str, SeenText]:
        if frame in self.readings:
            return self.readings[frame]
        if window != self.window:
            self.window, self.pictures = window, self.frames(window)
        last = len(self.pictures) - 1
        return self.read(frame, self.pictures[min(frame - window.start, last)])


def find_texts(
    samples: Sequence[int],
    frames: Callable[[range], Pictures],
    count: int,
    fps: float,
    recognise: Recognise,
) -> list[OnScreenText]:
    reader = _FrameReader(frames, recognise)
    read, count = _read_samples(
        reader, samples, count, max(1, round(TEXT_DECODE_SECONDS * fps))
    )
    spans = _sample_spans(list(read.values()))
    every = [*read, count]

    def before(sample: int) -> range:
        return range(every[sample - 1] + 1, every[sample])

    changes = {
        (sample, text_key(text.text), shown)
        for text, first, stop, moves in spans
        for sample, shown in ((first, True), (stop, False))
        if sample and not moves
    }
    # In the order of the video, so that each window is decoded once and then dropped.
    found = {
        (sample, key, shown): reader.first_frame_where(before(sample), key, shown=shown)
        for sample, key, shown in sorted(changes)
    }
    texts = []
    for text, first, stop, moves in spans:
        if text.text.startswith("@"):
            continue
        key = text_key(text.text)
        start = found.get((first, key, True), every[first])
        end = found.get((stop, key, False), every[stop])
        texts.append(_span(text, start / fps, end / fps, moves))
    return sorted(texts, key=lambda span: (span.start, span.text))


def _read_samples(
    reader: _FrameReader, samples: Sequence[int], count: int, at_once: int
) -> tuple[dict[int, dict[str, SeenText]], int]:
    read = {}
    for first in range(0, count, at_once):
        window = range(first, min(first + at_once, count))
        pictures = reader.frames(window)
        for frame in samples:
            if first <= frame < first + len(pictures):
                read[frame] = reader.read(frame, pictures[frame - first])
        # A file can state more time than it has pictures.
        if len(pictures) < len(window):
            return read, first + len(pictures)
    return read, count


def text_key(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum()) or text


# One reading that misses a text, over a busy picture, doesn't split it in two.
def _sample_spans(seen: list[dict[str, SeenText]]) -> list[ReadText]:
    spans: list[ReadText] = []
    open_: dict[str, list[tuple[int, SeenText]]] = {}
    for number, found in enumerate([*seen, {}, {}]):
        for key, readings in list(open_.items()):
            last, _ = readings[-1]
            if key not in found and number - last > 1:
                first, text = readings[0]
                spans.append(ReadText(text, first, last + 1, _moves(readings)))
                del open_[key]
        for key, text in found.items():
            open_.setdefault(key, []).append((number, text))
    return spans


def _moves(readings: list[tuple[int, SeenText]]) -> bool:
    if len(readings) < SCENE_TEXT_LEAST_READINGS:
        return False
    speeds = [
        ((b.x - a.x) / (after - before), (b.y - a.y) / (after - before))
        for (before, a), (after, b) in pairwise(readings)
    ]
    speeds_between_entrance_and_exit = speeds[1:-1]
    return SCENE_TEXT_JOLT < median(
        max(abs(x - earlier_x), abs(y - earlier_y))
        for (earlier_x, earlier_y), (x, y) in pairwise(speeds_between_entrance_and_exit)
    )


def _span(seen: SeenText, start: Seconds, end: Seconds, moves: bool) -> OnScreenText:
    return OnScreenText(
        start=round(start, 3),
        end=round(end, 3),
        text=_cleaned_text(seen.text),
        x=seen.x,
        y=seen.y,
        height=seen.height,
        width=seen.width,
        moves=moves,
    )


def _cleaned_text(text: str) -> str:
    visible = " ".join("".join(" " if is_invisible(c) else c for c in text).split())
    return HIDDEN_PLACE if place_rule(visible) else visible[:LONGEST_READ_TEXT]


def _cleaned_line(line: Segment) -> Segment:
    return line.model_copy(update={"text": _cleaned_text(line.text), "words": []})


def recognise_text(picture: Picture) -> list[SeenText]:
    if sys.platform == "darwin":
        return _vision_text(picture)
    return _rapidocr_text(picture)


@cache
def _rapidocr() -> Any:
    # Imported here because it takes long to load, and a Mac doesn't install it.
    from rapidocr import RapidOCR

    # Titles scored 0.95 or more, and garbled print on clothes 0.55 to 0.69.
    return RapidOCR(params={"Global.log_level": "critical", "Global.text_score": 0.75})


def _rapidocr_text(picture: Picture) -> list[SeenText]:
    # RapidOCR takes an array to be BGR, and pictures here are RGB.
    found = _rapidocr()(picture[..., ::-1])
    if found.boxes is None or found.txts is None:
        return []
    height, width = picture.shape[:2]
    return [
        _seen_in_box(text.strip(), corners / (width, height))
        for corners, text in zip(found.boxes, found.txts, strict=True)
        if text.strip()
    ]


def _seen_in_box(text: str, corners: NDArray[np.float64]) -> SeenText:
    left, top = np.clip(corners.min(axis=0), 0, 1).round(3).tolist()
    right, bottom = np.clip(corners.max(axis=0), 0, 1).round(3).tolist()
    return _seen_at(text, left, top, round(right - left, 3), round(bottom - top, 3))


def _seen_at(
    text: str, left: float, top: float, width: float, height: float
) -> SeenText:
    return SeenText(
        text,
        round(left + width / 2, 3),
        round(top + height / 2, 3),
        height,
        width,
    )


def _vision_text(picture: Picture) -> list[SeenText]:
    # Imported here because they take long to load.
    import objc
    import Vision

    with objc.autorelease_pool():
        image = cg_image(picture)
        request = Vision.VNRecognizeTextRequest.alloc().init()
        handler = Vision.VNImageRequestHandler.alloc()
        handler = handler.initWithCGImage_options_(image, None)
        done, error = handler.performRequests_error_([request], None)
        if not done:
            raise UserError(f"Apple Vision could not read text: {error}")
        return [
            _seen_text(found)
            for found in request.results() or []
            if found.topCandidates_(1)
        ]


def _seen_text(found: Any) -> SeenText:
    text = str(found.topCandidates_(1)[0].string()).strip()
    return _seen_at(text, *vision_box(found))


def sharpness(grey: NDArray[np.float64]) -> list[float]:
    return [float((_gradient(frame) ** 2).mean()) for frame in grey]


def _gradient(frame: NDArray[np.float64]) -> NDArray[np.float64]:
    across = cv2.Sobel(frame, cv2.CV_64F, 1, 0)
    down = cv2.Sobel(frame, cv2.CV_64F, 0, 1)
    return np.stack([across, down])


def named_by_blur(
    found: list[Transition], measures: Measures, fps: float
) -> list[Transition]:
    grey = measures.grey[:, *measures.box]
    sharp = sharpness(grey)
    ends = [0, *(round(each.end * fps) for each in found)]
    starts = [*(round(each.start * fps) for each in found), len(sharp)]
    return [
        _named_by_blur(each, sharp, grey, fps, range(floor, ceiling))
        if each.kind in ("cut", "mix")
        else each
        for each, floor, ceiling in zip(found, ends[:-1], starts[1:], strict=True)
    ]


def _named_by_blur(
    each: Transition,
    sharp: list[float],
    grey: NDArray[np.float64],
    fps: float,
    room: range,
) -> Transition:
    first = round(each.start * fps)
    after = max(round(each.end * fps), first)
    blurred: list[int] = []
    calm_frames: list[int] = []
    for near, calm in _blur_sides(first, after, room, fps):
        if len(calm) >= BLUR_CALM_FRAMES:
            usual = median(sharp[n] for n in calm)
            blurred += _blurred_run(sharp, near, usual)
            calm_frames += calm
    if len(blurred) < BLUR_FRAMES:
        return each
    kind = blur_kind(grey[blurred], grey[calm_frames])
    return each if kind is None else each.model_copy(update={"kind": kind})


def _blur_sides(
    first: int, after: int, room: range, fps: float
) -> list[tuple[range, range]]:
    reach, calm = round(BLUR_REACH * fps), round(BLUR_CALM * fps)
    before_end = max(room.start, first - reach)
    after_end = min(room.stop, after + reach)
    return [
        (
            range(first - 1, before_end - 1, -1),
            range(max(room.start, before_end - calm), before_end),
        ),
        (
            range(after, after_end),
            range(after_end, min(room.stop, after_end + calm)),
        ),
    ]


def _blurred_run(sharp: list[float], frames: range, usual: float) -> list[int]:
    run = []
    for frame in frames:
        if not BLUR_LEAST * usual < sharp[frame] < BLUR_SHARE * usual:
            break
        run.append(frame)
    return run


class BlurRatios(NamedTuple):
    radial_to_tangential: float
    across_to_down: float


def blur_ratios(frames: NDArray[np.float64]) -> BlurRatios:
    gradients = np.stack([_gradient(frame) for frame in frames])
    across, down = gradients[:, 0], gradients[:, 1]
    height, width = frames.shape[1:]
    rows, columns = np.mgrid[:height, :width]
    x, y = columns - (width - 1) / 2, rows - (height - 1) / 2
    radius = np.hypot(x, y)
    outside = radius > CENTRE_HOLE * min(height, width)
    x, y = x[outside] / radius[outside], y[outside] / radius[outside]
    along_radius = across[:, outside] * x + down[:, outside] * y
    around = -across[:, outside] * y + down[:, outside] * x
    return BlurRatios(
        _ratio((along_radius**2).sum(), (around**2).sum()),
        _ratio((across**2).sum(), (down**2).sum()),
    )


def _ratio(top: float, bottom: float) -> float:
    return float(top) / max(float(bottom), 1e-9)


def _moved(now: float, usual: float) -> float:
    return min(_ratio(now, usual), _ratio(usual, now))


def blur_kind(blurred: NDArray[np.float64], calm: NDArray[np.float64]) -> Kind | None:
    now, usual = blur_ratios(blurred), blur_ratios(calm)
    zoom = min(1.0, _ratio(now.radial_to_tangential, usual.radial_to_tangential))
    whip = _moved(now.across_to_down, usual.across_to_down)
    if min(zoom, whip) > BLUR_DIRECTION:
        return None
    return "zoom" if zoom < whip else "whip"


def flat_with_cut_out(picture: Picture) -> tuple[str, float] | None:
    rgb = picture / 255
    step = 256 // FLAT_LEVELS
    levels = (picture // step).astype(int)
    codes = (levels * [FLAT_LEVELS * FLAT_LEVELS, FLAT_LEVELS, 1]).sum(axis=-1)
    common = np.bincount(codes.ravel()).argmax()
    colour = rgb[codes == common].mean(axis=0)
    near = (np.abs(rgb - colour) <= FLAT_TOLERANCE).all(axis=-1)
    edges = np.hypot(*_gradient(rgb @ LUMA))
    flat = near & (edges < FLAT_EDGE)
    share = float(flat.mean())
    if not FLAT_LEAST <= share <= FLAT_MOST or not _has_subject(~flat):
        return None
    return hex_colour(colour * 255), share


def _has_subject(detail: NDArray[np.bool_]) -> bool:
    _, _, stats, _ = cv2.connectedComponentsWithStats(
        detail.astype(np.uint8), connectivity=8
    )
    if len(stats) < 2:
        return False
    parts = stats[1:]
    largest = parts[parts[:, cv2.CC_STAT_AREA].argmax()]
    area = largest[cv2.CC_STAT_AREA]
    box = largest[cv2.CC_STAT_WIDTH] * largest[cv2.CC_STAT_HEIGHT]
    return bool(area >= CUT_OUT_LEAST * detail.size and area / box < BOX_FILL)


def cut_out(
    pictures: Pictures, first: int, last: int, fps: float, box: Box
) -> CutOut | None:
    seen = {
        frame: flat
        for frame in range(first, min(last, len(pictures)))
        if (flat := flat_with_cut_out(pictures[frame][box]))
    }
    if len(seen) < min(CUT_OUT_FRAMES, last - first):
        return None
    colours = Counter(colour for colour, _ in seen.values())
    return CutOut(
        start=round(min(seen) / fps, 3),
        end=round((max(seen) + 1) / fps, 3),
        colour=colours.most_common(1)[0][0],
        share=round(median(share for _, share in seen.values()), 3),
    )
