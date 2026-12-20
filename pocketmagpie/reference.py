import math
import re
import sys
import tempfile
from bisect import bisect_left
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import Any, Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.captions import Segment, chosen_language, chosen_transcriber
from pocketmagpie.colour import LUMA
from pocketmagpie.framing import cg_image
from pocketmagpie.notes import invisible, place_rule
from pocketmagpie.presets import fit, h264, presets
from pocketmagpie.scan import Video, read_video
from pocketmagpie.scenes import colour_histogram
from pocketmagpie.sheets import reference_sheet
from pocketmagpie.song import RATE, find_beats
from pocketmagpie.sound.timeline import Lufs, loudness
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import (
    Folder,
    ReferenceSettings,
    Seconds,
    State,
    UserError,
    file_hash,
    folder_settings,
    locked,
    refuse_claude,
    refuse_devices,
    refuse_links,
    short_fingerprint,
)
from pocketmagpie.tools import run_tool

READING_VERSION = 2
NAME_RULE = r"[a-z0-9_]{1,40}"
LONGEST_SECONDS = 10 * 60
TIMEOUT_BASE_SECONDS = 60
TIMEOUT_SECONDS_PER_SECOND = 10
LOOK_SAMPLES = 5
HIDDEN_PLACE = "[hidden: it looks like a location]"
READ_TEXT_CHARACTERS = 300
COMMAND_NAMES = {"add", "list"}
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

Kind = Literal["cut", "mix", "dip", "flash"]
Pictures = NDArray[np.uint8]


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


class ReferenceShot(State):
    shot: int
    start: Seconds
    end: Seconds
    length: Seconds
    look: Look
    then: Transition | None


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


class OnScreenText(State):
    start: Seconds
    end: Seconds
    text: str


class Reading(State):
    name: str
    length: Seconds
    width: int
    height: int
    fps: float
    shots: list[ReferenceShot]
    pace: list[PacePart]
    rhythm: Rhythm | None
    text: list[OnScreenText] | None
    speech: list[Segment] | None
    loudness: list[Lufs | None]
    storyboard: str
    stills: int
    missing: dict[str, str]


class Beats(State):
    times: list[Seconds]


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

    @property
    def change(self) -> list[float]:
        return [0.0] + [distance(a, b) for a, b in pairwise(self.histograms)]

    @property
    def picture_change(self) -> list[float]:
        steps = np.abs(np.diff(self.grey, axis=0)).mean(axis=(1, 2))
        return [0.0, *steps.tolist()]


def references_folder(folder: Folder) -> Path:
    return folder.state / "references"


def _valid_name(name: str) -> bool:
    return bool(re.fullmatch(NAME_RULE, name)) and name not in COMMAND_NAMES


def reference_path(folder: Folder, name: str) -> tuple[Path, Video]:
    path = references_folder(folder) / f"{name}.mp4"
    video = read_video(path) if _valid_name(name) and path.is_file() else None
    if video is None:
        found = ", ".join(each["name"] for each in list_references(folder))
        raise UserError(
            f"There is no reference called {name}. Fix: choose from "
            f"{found or 'none yet'}, or ask the user to run pmag reference add <file>"
        )
    return path, video


def list_references(folder: Folder) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(references_folder(folder).glob("*.mp4")):
        if video := read_video(path):
            rows.append(
                {
                    "name": path.stem,
                    "length": round(video.duration, 2),
                    "width": video.width,
                    "height": video.height,
                }
            )
    return rows


def add_reference(folder: Folder, source: Path, name: str | None) -> str:
    # An editor session that added a file from anywhere on this Mac could then look at a
    # private file through the storyboard, which sends it to the model.
    refuse_claude(
        "Only the user adds a reference video, from a file on their Mac. Fix: ask "
        "them to run pmag reference add <file> in their own terminal."
    )
    source = source.expanduser().resolve()
    if not source.is_file():
        raise UserError(f"{source.name} is not a file. Fix: give the path of a video")
    refuse_devices(source)
    name = name or re.sub(r"[^a-z0-9_]", "_", source.stem.lower())[:40]
    if not _valid_name(name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with 1 to 40 letters, "
            "digits or _, other than add and list"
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
    path, video = reference_path(folder, name)
    settings = folder_settings(folder).reference
    pictures = small_pictures(path, video)
    fps = video.fps
    length = len(pictures) / fps
    found = find_transitions(measure(pictures), fps, settings)
    shots = shots_between(found, length, pictures, fps)
    storyboard, stills = reference_sheet(
        folder,
        name,
        path,
        (video.width, video.height),
        [(s.start, s.end) for s in shots],
    )
    parts = Parts(folder, path)
    beats = parts.beats()
    return Reading(
        name=name,
        length=round(length, 3),
        width=video.width,
        height=video.height,
        fps=round(fps, 3),
        shots=shots,
        pace=pace(shots, length, settings.pace_seconds),
        rhythm=None if beats is None else rhythm(shots, beats, settings.on_beat),
        text=parts.text(video, settings.text_every),
        speech=parts.speech(length),
        loudness=parts.loudness(length),
        storyboard=storyboard,
        stills=stills,
        missing=parts.missing,
    )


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
    return Measures(
        [colour_histogram(picture) for picture in pictures], light.mean(axis=1), grey
    )


def distance(a: NDArray[np.float32], b: NDArray[np.float32]) -> float:
    return float(cv2.compareHist(a, b, cv2.HISTCMP_BHATTACHARYYA))


def find_transitions(
    measures: Measures, fps: float, settings: ReferenceSettings
) -> list[Transition]:
    longest = max(2, round(settings.longest_transition * fps))
    found = light_transitions(measures, fps, settings, longest)
    taken = {frame for each in found for frame in _frames(each, fps)}
    found += cuts(measures, taken, fps, settings.cut)
    taken |= {round(each.start * fps) for each in found}
    found += mixes(measures, taken, fps, settings.cut, longest)
    return sorted(found, key=lambda each: each.start)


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
        if frame in taken:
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


def mixes(
    measures: Measures, taken: set[int], fps: float, threshold: float, longest: int
) -> list[Transition]:
    half = longest // 2
    count = len(measures.histograms)
    far = {
        middle: distance(
            measures.histograms[middle - half], measures.histograms[middle + half]
        )
        for middle in range(half, count - half)
    }
    found = []
    for middle in sorted(far, key=lambda m: (-far[m], m)):
        if far[middle] < threshold:
            break
        window = range(middle - half, middle + half + 1)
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
    found: list[Transition], length: Seconds, pictures: Pictures, fps: float
) -> list[ReferenceShot]:
    starts = [0.0, *(each.end for each in found)]
    ends = [*(each.start for each in found), length]
    thens: list[Transition | None] = [*found, None]
    return [
        ReferenceShot(
            shot=number,
            start=round(start, 3),
            end=round(end, 3),
            length=round(end - start, 3),
            look=look(
                pictures,
                round(start * fps),
                max(round(end * fps), round(start * fps) + 1),
            ),
            then=then,
        )
        for number, (start, end, then) in enumerate(
            zip(starts, ends, thens, strict=True), 1
        )
    ]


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


def pace(shots: list[ReferenceShot], length: Seconds, part: Seconds) -> list[PacePart]:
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
        tempo=round(60 / median(b - a for a, b in pairwise(beats)), 1),
        beats=len(beats),
        on_beat=round(sum(c.on_beat for c in found) / len(found), 2) if found else 0,
        cuts=found,
    )


def _on_beat(shot: int, at: Seconds, beats: list[Seconds], near: Seconds) -> CutOnBeat:
    nearest = min(beats, key=lambda beat: abs(beat - at))
    return CutOnBeat(
        shot=shot,
        at=at,
        from_beat=round(at - nearest, 3),
        on_beat=abs(at - nearest) <= near,
    )


class Parts:
    def __init__(self, folder: Folder, path: Path) -> None:
        self.path = path
        self.missing: dict[str, str] = {}
        self.cache = folder.state / "cache/references"
        self.key = short_fingerprint([READING_VERSION, file_hash(path)])
        self.track = best_track(probe_sound(path))

    def _kept[T: State](
        self, part: str, kind: type[T], make: Callable[[], T]
    ) -> T | None:
        path = self.cache / f"{self.path.stem}-{self.key}-{part}.json"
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
        raw = run_tool(
            *("ffmpeg", "-i", self.path, "-map", "0:a:0", "-ac", "1"),
            *("-ar", str(RATE), "-f", "f32le"),
            timeout=TIMEOUT_BASE_SECONDS + LONGEST_SECONDS,
        )
        beats, _ = find_beats(np.frombuffer(raw, np.float32))
        return Beats(times=[round(b, 3) for b in beats])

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
                *("ffmpeg", "-i", self.path, "-map", "0:a:0", "-ac", "1"),
                *("-c:a", "pcm_s16le"),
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
        source = short_fingerprint([transcriber.name, str(transcriber.model), language])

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

    def text(self, video: Video, every: Seconds) -> list[OnScreenText] | None:
        if sys.platform != "darwin":
            self.missing["text"] = "Reading text needs a Mac (Apple Vision)."
            return None
        kept = self._kept(
            f"text-{every:g}",
            Texts,
            lambda: Texts(texts=read_texts(self.path, video, every)),
        )
        return kept.texts if kept else None


def read_texts(path: Path, video: Video, every: Seconds) -> list[OnScreenText]:
    width, height = video.width, video.height
    raw = run_tool(
        *("ffmpeg", "-i", path, "-map", "0:V:0", "-vf", f"fps=1/{every:g}"),
        *("-pix_fmt", "rgb24", "-f", "rawvideo"),
        timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * video.duration,
    )
    pictures = np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)
    seen = [recognise_text(picture) for picture in pictures]
    return text_spans(seen, every)


def text_spans(seen: list[list[str]], every: Seconds) -> list[OnScreenText]:
    spans: list[OnScreenText] = []
    open_: dict[str, OnScreenText] = {}
    for number, texts in enumerate([*seen, []]):
        at = round(number * every, 3)
        for text in list(open_):
            if text not in texts:
                spans.append(open_.pop(text).model_copy(update={"end": at}))
        for text in texts:
            open_.setdefault(
                text, OnScreenText(start=at, end=at, text=_cleaned_text(text))
            )
    return sorted(spans, key=lambda span: (span.start, span.text))


def _cleaned_text(text: str) -> str:
    visible = " ".join("".join(" " if invisible(c) else c for c in text).split())
    visible = visible[:READ_TEXT_CHARACTERS]
    return HIDDEN_PLACE if place_rule(visible) else visible


def _cleaned_line(line: Segment) -> Segment:
    return line.model_copy(update={"text": _cleaned_text(line.text)})


def recognise_text(picture: Pictures) -> list[str]:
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
            str(found.topCandidates_(1)[0].string()).strip()
            for found in request.results() or []
            if found.topCandidates_(1)
        ]
