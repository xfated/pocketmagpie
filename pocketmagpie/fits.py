from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import combinations
from math import ceil, floor
from statistics import median
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import Features, Shot, clip_features, load_shots
from pocketmagpie.framing import Kind, Subject
from pocketmagpie.motion import main_subject, segments_of
from pocketmagpie.presets import fit
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import clips, proxy_path, ready_proxy
from pocketmagpie.reference import distance
from pocketmagpie.scan import File
from pocketmagpie.scenes import Picture, colour_histogram
from pocketmagpie.sheets import first_frame
from pocketmagpie.song import (
    Song,
    Waveform,
    beat_of,
    load_song,
    load_waveform,
    tempo_of,
)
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

LOOK_VERSION = 1
CANNY_BAND = 0.33
MISSING = {
    "cut_outs": "Needs cut-outs, which are not built yet, for a matte on most "
    "frames, free space beside the subject and one clear close object.",
    "crossings": "Needs cut-outs, which are not built yet, for a foreground "
    "object crossing the frame.",
}
NO_SONG = "Run pmag song <file> for the song facts."


class FitSubject(State):
    kind: Kind
    seen: float
    height: float
    centre: tuple[float, float]


class Still(State):
    clip: str
    start: Seconds
    end: Seconds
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
    tempo: float | None
    beat: Seconds | None
    downbeats: list[Seconds]
    loud_bars: list[tuple[Seconds, Seconds]]
    gaps: list[Gap]


class Fits(State):
    stills: list[Still]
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
            subject=_subject_of(
                features.subjects[floor(run.start) : ceil(run.end)], settings
            ),
            light=_still_light(features, run.start, run.end),
        )
        for run in runs
        if run.move == "static" and run.end - run.start >= settings.still_seconds
    ]


def same_framing_of(
    looks: Sequence[Look], settings: FitsSettings, clip: str | None = None
) -> list[Pair]:
    pairs = []
    for same in _by_shape(looks):
        overlap = _overlap(np.stack([_layout(each.picture) for each in same]))
        for first, second in combinations(range(len(same)), 2):
            a, b = same[first], same[second]
            match = overlap[first, second]
            if (
                a.clip != b.clip
                and clip in (None, a.clip, b.clip)
                and match >= settings.same_framing
            ):
                pairs.append(Pair(a=a.shot, b=b.shot, match=round(float(match), 3)))
    pairs.sort(key=lambda pair: (-pair.match, pair.a, pair.b))
    return pairs[: settings.most_pairs]


def places_of(looks: Sequence[Look], settings: FitsSettings) -> list[Place]:
    histograms = [colour_histogram(each.picture) for each in looks]
    close = [
        (first, second)
        for first, second in combinations(range(len(looks)), 2)
        if distance(histograms[first], histograms[second]) < settings.same_place
    ]
    groups = [
        [looks[index] for index in group] for group in _components(len(looks), close)
    ]
    return [
        Place(
            shots=sorted(each.shot for each in group),
            clips=len({each.clip for each in group}),
        )
        for group in sorted(groups, key=lambda g: min(e.shot for e in g))
        if len(group) >= settings.place_shots
    ]


def song_facts(song: Song, wave: Waveform, settings: FitsSettings) -> SongFacts:
    enough = len(song.beats) >= 2
    return SongFacts(
        tempo=tempo_of(song.beats) if enough else None,
        beat=round(beat_of(song.beats), 3) if enough else None,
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
    stills = [
        found
        for file in files.values()
        if clip in (None, file.clip)
        for found in stills_of(
            str(file.clip), clip_features(folder, file), settings.motion, settings.fits
        )
    ]
    looks = [
        _look(folder, shot, files[shot.file], settings.fits)
        for shot in shots
        if shot.file in files
    ]
    taken = {each.shot for each in looks if clip in (None, each.clip)}
    places = places_of(looks, settings.fits)
    song = _song(folder, settings.fits)
    return Fits(
        stills=stills,
        same_framing=same_framing_of(looks, settings.fits, clip),
        places=[p for p in places if set(p.shots) & taken],
        song=song,
        missing=MISSING if song else {"song": NO_SONG, **MISSING},
    )


def _subject_of(
    seconds: Sequence[Sequence[Subject]], settings: FitsSettings
) -> FitSubject | None:
    mains = [main for second in seconds if (main := main_subject(second))]
    seen = len(mains) / len(seconds) if seconds else 0
    if not mains or seen < settings.subject_seen:
        return None
    boxes = [main.box for main in mains]
    return FitSubject(
        kind=Counter(main.kind for main in mains).most_common(1)[0][0],
        seen=round(seen, 3),
        height=round(float(median(box[3] for box in boxes)), 3),
        centre=(
            round(float(median(b[0] + b[2] / 2 for b in boxes)), 3),
            round(float(median(b[1] + b[3] / 2 for b in boxes)), 3),
        ),
    )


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


def _components(count: int, linked: Iterable[tuple[int, int]]) -> list[list[int]]:
    group = list(range(count))
    for first, second in linked:
        old, new = group[second], group[first]
        group = [new if each == old else each for each in group]
    members: dict[int, list[int]] = {}
    for index, each in enumerate(group):
        members.setdefault(each, []).append(index)
    return list(members.values())


def _overlap(layouts: NDArray[np.float32]) -> NDArray[np.float32]:
    both = layouts @ layouts.T
    sizes = layouts.sum(axis=1)
    either = sizes[:, None] + sizes[None, :] - both
    match: NDArray[np.float32] = np.divide(
        both, either, out=np.zeros_like(both), where=either > 0
    )
    return match


def _layout(picture: Picture) -> NDArray[np.float32]:
    grey = cv2.GaussianBlur(cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY), (3, 3), 0)
    middle = float(np.median(grey))
    low, high = (round(middle * (1 + sign * CANNY_BAND)) for sign in (-1, 1))
    edges = cv2.Canny(grey, max(0, low), min(255, high))
    thick = cv2.dilate(edges, np.ones((3, 3), np.uint8)) > 0
    return thick.astype(np.float32).ravel()


def _gaps(wave: Waveform, settings: FitsSettings) -> list[Gap]:
    rate = wave.peaks_per_second
    peaks = np.array(wave.peaks)
    if len(peaks) <= 2 * rate:
        return []
    quiet = peaks < np.median(peaks) * 10 ** (-settings.gap_db / 20)
    edges = np.flatnonzero(np.diff(np.concatenate([[False], quiet, [False]])))
    shortest = ceil(settings.gap_seconds * rate)
    return [
        Gap(start=round(start / rate, 3), end=round(end / rate, 3))
        for start, end in zip(edges[::2], edges[1::2], strict=True)
        if end - start >= shortest and start >= rate and end <= len(peaks) - rate
    ]


def _look(folder: Folder, shot: Shot, file: File, settings: FitsSettings) -> Look:
    key = short_fingerprint(
        [proxy_path(folder, file).stem, shot.in_, shot.out, settings.look_edge]
    )
    path = folder.state / "cache/fits" / f"{shot.id}-{LOOK_VERSION}-{key}.npy"
    if path.exists():
        picture = np.load(path)
    else:
        picture = _frame(folder, file, (shot.in_ + shot.out) / 2, settings.look_edge)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, picture)
    return Look(shot=shot.id, clip=str(file.clip), picture=picture)


def _frame(folder: Folder, file: File, time: Seconds, edge: int) -> Picture:
    assert file.video
    width, height = fit(file.video.width, file.video.height, edge)
    small = ["-vf", f"scale={width}:{height}:flags=area"]
    return first_frame(
        ready_proxy(folder, file), time, small, (width, height), pix_fmt="rgb24"
    )


def _song(folder: Folder, settings: FitsSettings) -> SongFacts | None:
    if not (project_folder(folder) / "beats.json").exists():
        return None
    return song_facts(load_song(folder), load_waveform(folder), settings)
