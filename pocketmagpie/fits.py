from collections import Counter
from collections.abc import Sequence
from itertools import combinations, pairwise
from math import ceil, floor
from statistics import median
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import Features, Shot, clip_features, load_shots
from pocketmagpie.framing import Kind, Subject
from pocketmagpie.motion import segments_of
from pocketmagpie.presets import fit
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import clips, proxy_path, ready_proxy
from pocketmagpie.reference import distance
from pocketmagpie.scan import File
from pocketmagpie.scenes import Picture, colour_histogram
from pocketmagpie.song import Song, Waveform, load_song
from pocketmagpie.state import (
    FitsSettings,
    Folder,
    MotionSettings,
    Seconds,
    State,
    UserError,
    clip_fix,
    folder_settings,
    short_fingerprint,
)
from pocketmagpie.tools import run_tool

STILLS_VERSION = 1
CANNY_SPREAD = 0.33
KINDS: tuple[Kind, ...] = ("person", "object")
MISSING = {
    "cut_outs": "Needs cut-outs, which are not built yet: a matte on most frames, "
    "free space beside "
    "the subject and one clear close object are not listed yet.",
    "crossings": "Needs cut-outs, which are not built yet: a foreground object "
    "crossing the frame "
    "is not listed yet.",
}


class FitSubject(State):
    kind: Kind
    count: int
    seen: float
    height: float
    centre: tuple[float, float]


class Still(State):
    clip: str
    start: Seconds
    end: Seconds
    length: Seconds
    subject: FitSubject | None
    light: float | None


class Pair(State):
    a: str
    b: str
    match: float


class Place(State):
    shots: list[str]
    clips: int


class Gap(State):
    start: Seconds
    end: Seconds


class SongFacts(State):
    tempo: float
    beat: Seconds
    sixteenth: Seconds
    downbeats: list[Seconds]
    loud_bars: list[tuple[Seconds, Seconds]]
    gaps: list[Gap]


class Fits(State):
    still: list[Still]
    same_framing: list[Pair]
    places: list[Place]
    song: SongFacts | None
    missing: dict[str, str]


class Look(NamedTuple):
    shot: str
    clip: str
    picture: Picture


def stills_of(
    clip: str, features: Features, motion: MotionSettings, settings: FitsSettings
) -> list[Still]:
    runs = segments_of(features.steps, motion, 0, features.length)
    return [
        Still(
            clip=clip,
            start=run.start,
            end=run.end,
            length=round(run.end - run.start, 3),
            subject=_still_subject(
                features.subjects[floor(run.start) : ceil(run.end)], settings
            ),
            light=_still_light(features, run.start, run.end),
        )
        for run in runs
        if run.move == "static" and run.end - run.start >= settings.still_seconds
    ]


def same_framing_of(looks: Sequence[Look], settings: FitsSettings) -> list[Pair]:
    pairs = []
    for same in _by_shape(looks):
        layouts = np.stack([_layout(each.picture).ravel() for each in same])
        floats = layouts.astype(np.float32)
        both = floats @ floats.T
        sizes = floats.sum(axis=1)
        either = sizes[:, None] + sizes[None, :] - both
        for first, second in combinations(range(len(same)), 2):
            a, b = same[first], same[second]
            match = both[first, second] / either[first, second]
            if a.clip != b.clip and match >= settings.same_framing:
                pairs.append(Pair(a=a.shot, b=b.shot, match=round(float(match), 3)))
    pairs.sort(key=lambda pair: (-pair.match, pair.a, pair.b))
    return pairs[: settings.most_pairs]


def places_of(looks: Sequence[Look], settings: FitsSettings) -> list[Place]:
    histograms = [colour_histogram(each.picture) for each in looks]
    parent = list(range(len(looks)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first, second in combinations(range(len(looks)), 2):
        if distance(histograms[first], histograms[second]) < settings.same_place:
            parent[root(second)] = root(first)
    groups: dict[int, list[Look]] = {}
    for index, each in enumerate(looks):
        groups.setdefault(root(index), []).append(each)
    return [
        Place(
            shots=sorted(each.shot for each in group),
            clips=len({each.clip for each in group}),
        )
        for group in sorted(groups.values(), key=lambda g: min(e.shot for e in g))
        if len(group) >= settings.place_shots
    ]


def song_facts(song: Song, wave: Waveform, settings: FitsSettings) -> SongFacts:
    beat = float(median(b - a for a, b in pairwise(song.beats)))
    return SongFacts(
        tempo=round(60 / beat, 1),
        beat=round(beat, 3),
        sixteenth=round(beat / 4, 3),
        downbeats=song.downbeats,
        loud_bars=[(bar.start, bar.end) for bar in song.bars if bar.band == "high"],
        gaps=_gaps(wave, settings),
    )


def clip_fits(folder: Folder, clip: str | None) -> Fits:
    shots = load_shots(folder).shots
    files = {file.id: file for file in clips(folder)}
    names = {str(file.clip) for file in files.values()}
    if clip is not None and clip not in names:
        raise UserError(f"{clip} isn't a clip. Fix: {clip_fix(sorted(names))}")
    settings = folder_settings(folder)
    still = [
        found
        for file in files.values()
        if clip in (None, file.clip)
        for found in stills_of(
            str(file.clip), clip_features(folder, file), settings.motion, settings.fits
        )
    ]
    looks = [_look(folder, shot, files[shot.file], settings.fits) for shot in shots]
    taken = {each.shot for each in looks if clip in (None, each.clip)}
    pairs = same_framing_of(looks, settings.fits)
    places = places_of(looks, settings.fits)
    song = _song(folder, settings.fits)
    return Fits(
        still=still,
        same_framing=[p for p in pairs if {p.a, p.b} & taken],
        places=[p for p in places if set(p.shots) & taken],
        song=song,
        missing=MISSING if song else {"song": "pmag song <file>", **MISSING},
    )


def _still_subject(
    seconds: Sequence[Sequence[Subject]], settings: FitsSettings
) -> FitSubject | None:
    for kind in KINDS:
        found = [[s.box for s in second if s.kind == kind] for second in seconds]
        present = [boxes for boxes in found if boxes]
        seen = len(present) / len(seconds) if seconds else 0
        if present and seen >= settings.subject_seen:
            mains = [max(boxes, key=lambda box: box[2] * box[3]) for boxes in present]
            return FitSubject(
                kind=kind,
                count=round(median(len(boxes) for boxes in present)),
                seen=round(seen, 3),
                height=round(float(median(box[3] for box in mains)), 3),
                centre=(
                    round(float(median(b[0] + b[2] / 2 for b in mains)), 3),
                    round(float(median(b[1] + b[3] / 2 for b in mains)), 3),
                ),
            )
    return None


def _still_light(features: Features, start: Seconds, end: Seconds) -> float | None:
    lights = [tone.light for tone in features.tones[floor(start) : ceil(end)]]
    return round(float(median(lights)), 3) if lights else None


def _by_shape(looks: Sequence[Look]) -> list[list[Look]]:
    shapes = Counter(each.picture.shape for each in looks)
    return [
        [each for each in looks if each.picture.shape == shape]
        for shape, count in shapes.items()
        if count > 1
    ]


def _layout(picture: Picture) -> NDArray[np.bool_]:
    grey = cv2.GaussianBlur(cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY), (3, 3), 0)
    middle = float(np.median(grey))
    low, high = (round(middle * (1 + sign * CANNY_SPREAD)) for sign in (-1, 1))
    edges = cv2.Canny(grey, max(0, low), min(255, high))
    return cv2.dilate(edges, np.ones((3, 3), np.uint8)) > 0


def _gaps(wave: Waveform, settings: FitsSettings) -> list[Gap]:
    rate = wave.peaks_per_second
    peaks = np.array(wave.peaks)
    if len(peaks) <= 2 * rate:
        return []
    quiet = peaks < np.median(peaks) * 10 ** (-settings.gap_db / 20)
    quiet[:rate] = False
    quiet[len(peaks) - rate :] = False
    edges = np.flatnonzero(np.diff(np.concatenate([[False], quiet, [False]])))
    return [
        Gap(start=round(start / rate, 3), end=round(end / rate, 3))
        for start, end in zip(edges[::2], edges[1::2], strict=True)
        if (end - start) / rate >= settings.gap_seconds - 1e-9
    ]


def _look(folder: Folder, shot: Shot, file: File, settings: FitsSettings) -> Look:
    key = short_fingerprint(
        [proxy_path(folder, file).stem, shot.in_, shot.out, settings.still_edge]
    )
    path = folder.state / "cache/fits" / f"{shot.id}-{STILLS_VERSION}-{key}.npy"
    if path.exists():
        picture = np.load(path)
    else:
        picture = _still(folder, file, (shot.in_ + shot.out) / 2, settings.still_edge)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, picture)
    return Look(shot=shot.id, clip=str(file.clip), picture=picture)


def _still(folder: Folder, file: File, time: Seconds, edge: int) -> Picture:
    assert file.video
    width, height = fit(file.video.width, file.video.height, edge)
    small = f"scale={width}:{height}:flags=area"
    show = ["-vf", small, "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo"]
    proxy = ready_proxy(folder, file)
    raw = run_tool("ffmpeg", "-ss", f"{time:.6f}", "-i", proxy, *show)
    if not raw:  # The time is after the last frame of a very short clip.
        raw = run_tool("ffmpeg", "-i", proxy, *show)
    return np.frombuffer(raw, np.uint8).reshape(height, width, 3)


def _song(folder: Folder, settings: FitsSettings) -> SongFacts | None:
    if not (project_folder(folder) / "beats.json").exists():
        return None
    wave = Waveform.load(project_folder(folder) / "waveform.json")
    return song_facts(load_song(folder), wave, settings)
