from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import combinations
from math import ceil, floor
from statistics import median
from typing import Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import Features, Shot, clip_features, load_shots
from pocketmagpie.cutouts import NoSubject, Of, clip_cutouts
from pocketmagpie.framing import Box, Kind, Subject
from pocketmagpie.motion import segments_of
from pocketmagpie.presets import fit
from pocketmagpie.project import project_folder, project_settings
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
from pocketmagpie.sound.onsets import reel_onsets
from pocketmagpie.state import (
    FitsSettings,
    Folder,
    HitsSettings,
    MotionSettings,
    Seconds,
    State,
    UserError,
    clip_fix,
    folder_settings,
    short_fingerprint,
)

CANNY_BAND = 0.33
CANNY_FLOOR = 25
MISSING = {
    "cut_outs": "Needs cut-outs, which are not built yet, for a matte on most "
    "frames, free space beside the subject and one clear close object.",
    "crossings": "Needs cut-outs, which are not built yet, for a foreground "
    "object crossing the frame.",
}


class FitSubject(State):
    kind: Kind
    seen: float
    height: float
    centre: tuple[float, float]


class FreeSide(State):
    side: Literal["above", "left", "right"]
    share: float
    detail: float


class CutOut(State):
    of: Of
    start: Seconds
    end: Seconds
    matte_share: float
    cover: float
    box: Box
    free: list[FreeSide]


class Still(State):
    clip: str
    start: Seconds
    end: Seconds
    subject: FitSubject | None
    light: float | None
    cut_out: CutOut | None = None
    busy_scenery: bool = False


class Pair(State):
    a: str
    b: str
    match: float


class Place(State):
    shots: list[str]
    clips: int


class Busy(State):
    start: Seconds
    end: Seconds
    hits: int
    level_db: float


class SongFacts(State):
    tempo: float | None
    beat: Seconds | None
    downbeats: list[Seconds]
    loud_bars: list[tuple[Seconds, Seconds]]
    gaps: list[tuple[Seconds, Seconds]]
    busy: list[Busy]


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
    places = [
        Place(
            shots=sorted(each.shot for each in group),
            clips=len({each.clip for each in group}),
        )
        for group in groups
        if len(group) >= settings.place_shots
    ]
    return sorted(places, key=lambda place: place.shots[0])


def song_facts(
    song: Song,
    wave: Waveform,
    hit_times: Sequence[Seconds],
    settings: FitsSettings,
    hit_settings: HitsSettings,
    steps: int,
    song_start: Seconds,
) -> SongFacts:
    tempo, beat, stretches = None, None, []
    if len(song.beats) >= 2:
        length = beat_of(song.beats)
        tempo, beat = tempo_of(song.beats), round(length, 3)
        stretches = _busy(wave, hit_times, length / steps, hit_settings, song_start)
    return SongFacts(
        tempo=tempo,
        beat=beat,
        downbeats=song.downbeats,
        loud_bars=[(bar.start, bar.end) for bar in song.bars if bar.band == "high"],
        gaps=_gaps(wave, settings),
        busy=stretches,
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
        missing=MISSING
        if song
        else {"song": "Run pmag song <file> for the song facts.", **MISSING},
    )


def still_cut_out(
    folder: Folder, file: File, still: Still, settings: FitsSettings
) -> Still:
    length = still.end - still.start
    seconds = min(length, settings.cutout_seconds)
    start = round(still.start + (length - seconds) / 2, 3)
    end = round(start + seconds, 3)
    of = Of.people if still.subject and still.subject.kind == "person" else Of.things
    try:
        report = clip_cutouts(folder, still.clip, start, end, of, None)
    except NoSubject:
        return still.model_copy(update={"busy_scenery": True})
    edges = _edge_map(_frame(folder, file, (start + end) / 2, settings.look_edge))
    return still.model_copy(
        update={
            "cut_out": CutOut(
                of=of,
                start=start,
                end=end,
                matte_share=round(1 - report.empty_share, 3),
                cover=report.cover,
                box=report.box,
                free=_free_sides(report.box, edges, settings.free_share),
            )
        }
    )


def _free_sides(box: Box, edges: NDArray[np.bool_], least: float) -> list[FreeSide]:
    height, width = edges.shape
    left, top, across, down = box
    strips = {
        "above": (top, edges[: floor(top * height)]),
        "left": (left, edges[:, : floor(left * width)]),
        "right": (1 - left - across, edges[:, ceil((left + across) * width) :]),
    }
    return [
        FreeSide(side=side, share=round(share, 3), detail=round(float(strip.mean()), 3))
        for side, (share, strip) in strips.items()
        if share >= least - 1e-9 and strip.size
    ]


def _subject_of(
    seconds: Sequence[Sequence[Subject]], settings: FitsSettings
) -> FitSubject | None:
    people = sum(any(s.kind == "person" for s in second) for second in seconds)
    kind: Kind = (
        "person"
        if seconds and people / len(seconds) >= settings.subject_seen
        else "object"
    )
    mains = [
        main
        for second in seconds
        if (main := max((s for s in second if s.kind == kind), key=_area, default=None))
    ]
    if not mains:
        return None
    seen = len(mains) / len(seconds)
    if seen < settings.subject_seen:
        return None
    boxes = [main.box for main in mains]
    return FitSubject(
        kind=kind,
        seen=round(seen, 3),
        height=round(float(median(box[3] for box in boxes)), 3),
        centre=(
            round(float(median(b[0] + b[2] / 2 for b in boxes)), 3),
            round(float(median(b[1] + b[3] / 2 for b in boxes)), 3),
        ),
    )


def _area(subject: Subject) -> float:
    return subject.box[2] * subject.box[3]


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
    parent = list(range(count))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first, second in linked:
        parent[root(second)] = root(first)
    members: dict[int, list[int]] = {}
    for index in range(count):
        members.setdefault(root(index), []).append(index)
    return list(members.values())


def _overlap(layouts: NDArray[np.float32]) -> NDArray[np.float32]:
    both = layouts @ layouts.T
    sizes = layouts.sum(axis=1)
    either = sizes[:, None] + sizes[None, :] - both
    overlap = np.divide(both, either, out=np.zeros_like(both), where=either > 0)
    density = sizes / layouts.shape[1]
    by_chance = density[:, None] * density[None, :]
    expected = np.divide(
        by_chance,
        density[:, None] + density[None, :] - by_chance,
        out=np.ones_like(both),
        where=by_chance > 0,
    )
    match: NDArray[np.float32] = np.divide(
        np.maximum(overlap - expected, 0),
        1 - expected,
        out=np.zeros_like(both),
        where=expected < 1,
    )
    return match


def _layout(picture: Picture) -> NDArray[np.float32]:
    return _edge_map(picture).astype(np.float32).ravel()


def _edge_map(picture: Picture) -> NDArray[np.bool_]:
    grey = cv2.GaussianBlur(cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY), (3, 3), 0)
    middle = float(np.median(grey))
    low = round(middle * (1 - CANNY_BAND))
    high = max(CANNY_FLOOR, min(255, round(middle * (1 + CANNY_BAND))))
    edges = cv2.Canny(grey, min(low, high), high)
    thick: NDArray[np.bool_] = cv2.dilate(edges, np.ones((3, 3), np.uint8)) > 0
    return thick


def _gaps(wave: Waveform, settings: FitsSettings) -> list[tuple[Seconds, Seconds]]:
    rate = wave.peaks_per_second
    peaks = np.array(wave.peaks)
    if not len(peaks):
        return []
    quiet = peaks < np.median(peaks) * 10 ** (-settings.gap_db / 20)
    edges = np.flatnonzero(np.diff(np.concatenate([[False], quiet, [False]])))
    shortest = round(settings.gap_seconds * rate)
    return [
        (round(start / rate, 3), round(end / rate, 3))
        for start, end in zip(edges[::2], edges[1::2])
        if end - start >= shortest and start >= rate and end <= len(peaks) - rate
    ]


def _busy(
    wave: Waveform,
    hits: Sequence[Seconds],
    step: Seconds,
    settings: HitsSettings,
    song_start: Seconds,
) -> list[Busy]:
    runs: list[list[Seconds]] = []
    for at in sorted(hits):
        if runs and at - runs[-1][-1] <= settings.busy_steps * step + 1e-9:
            runs[-1].append(at)
        else:
            runs.append([at])
    return [
        Busy(
            start=run[0],
            end=run[-1],
            hits=len(run),
            level_db=_level_db(wave, song_start + run[0], song_start + run[-1]),
        )
        for run in runs
        if len(run) >= 2 and run[-1] - run[0] >= settings.busy_seconds - 1e-9
    ]


def _level_db(wave: Waveform, start: Seconds, end: Seconds) -> float:
    peaks = np.array(wave.peaks)
    rate = wave.peaks_per_second
    inside = peaks[floor(start * rate) : ceil(end * rate) + 1]
    typical = float(np.median(peaks))
    if not len(inside) or typical <= 0:
        return 0.0
    return round(20 * float(np.log10(max(inside.mean(), 1e-9) / typical)), 1)


def _look(folder: Folder, shot: Shot, file: File, settings: FitsSettings) -> Look:
    key = short_fingerprint(
        [proxy_path(folder, file).stem, shot.in_, shot.out, settings.look_edge, "look1"]
    )
    path = folder.state / "cache/fits" / f"{shot.id}-{key}.npy"
    if path.exists():
        picture = np.load(path)
    else:
        picture = _frame(folder, file, (shot.in_ + shot.out) / 2, settings.look_edge)
        path.parent.mkdir(exist_ok=True)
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
    song = project_settings(folder).song
    return song_facts(
        load_song(folder),
        load_waveform(folder),
        [each.at for each in reel_onsets(folder, song.start)],
        settings,
        folder_settings(folder).hits,
        song.steps_per_beat,
        song.start,
    )
