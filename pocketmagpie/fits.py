import io
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import combinations
from math import ceil, floor
from pathlib import Path
from statistics import median
from typing import Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import TypeAdapter

from pocketmagpie.analyse import (
    Features,
    Shot,
    clip_features,
    load_shots,
)
from pocketmagpie.cutouts import (
    NoSubject,
    Of,
    clip_cutouts,
    frame_range,
    pictures_of,
)
from pocketmagpie.framing import Box, Kind, Subject
from pocketmagpie.motion import segments_of
from pocketmagpie.presets import fit
from pocketmagpie.project import project_folder, project_settings
from pocketmagpie.proxies import clips, kept_clips, proxy_path, ready_proxy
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
    folder_settings,
    refuse_unknown_clip,
    replace_file,
    short_fingerprint,
)

FULL_RANGE = 255
MOST_FRAMES_APART = 2
CANNY_BAND = 0.33
CANNY_FLOOR = 25
NEEDS_A_MAC = (
    "Needs a Mac (Apple Vision) for a matte on most frames, free space beside the "
    "subject and one clear close object."
)


class FitSubject(State):
    kind: Kind
    seen: float
    height: float
    centre: tuple[float, float]


Side = Literal["left", "right", "top", "bottom"]
FreeName = Literal["above", "left", "right"]
ACROSS: tuple[Side, Side] = ("left", "right")
DOWN: tuple[Side, Side] = ("top", "bottom")
Frames = NDArray[np.uint8]
CROSSING_SETTINGS = {
    "look_edge",
    "crossing_fps",
    "crossing_level",
    "crossing_exposure_share",
    "crossing_cover",
    "crossing_gap",
    "crossing_jump",
    "crossing_travel",
}


class FreeSide(State):
    side: FreeName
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
    busy_scenery: bool | None = None


class Crossing(State):
    clip: str
    start: Seconds
    end: Seconds
    entry: Side
    exit: Side
    widest: Seconds
    cover: float


CROSSINGS = TypeAdapter(list[Crossing])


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
    crossings: list[Crossing]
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
    reel_start: Seconds,
) -> SongFacts:
    tempo, beat, stretches = None, None, []
    if len(song.beats) >= 2:
        length = beat_of(song.beats)
        tempo, beat = tempo_of(song.beats), round(length, 3)
        stretches = _busy(wave, hit_times, length / steps, hit_settings, reel_start)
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
    kept = {file.id for file in kept_clips(folder)}
    names = {str(file.clip) for file in clips(folder)}
    if clip is not None:
        refuse_unknown_clip(clip, names)
    files = {
        file.id: file for file in clips(folder) if file.id in kept or file.clip == clip
    }
    settings = folder_settings(folder)
    on_a_mac = sys.platform == "darwin"
    stills: list[Still] = []
    crossings: list[Crossing] = []
    for file in files.values():
        if clip not in (None, file.clip):
            continue
        for found in stills_of(
            str(file.clip), clip_features(folder, file), settings.motion, settings.fits
        ):
            stills.append(
                still_cut_out(folder, file, found, settings.fits) if on_a_mac else found
            )
            crossings += _crossings(folder, file, found, settings.fits)
    looks = [
        _look(folder, shot, files[shot.file], settings.fits)
        for shot in shots
        if shot.file in files
    ]
    taken = {each.shot for each in looks if clip in (None, each.clip)}
    places = places_of(looks, settings.fits)
    song = _song(folder, settings.fits)
    missing = {}
    if not song:
        missing["song"] = "Run pmag song <file> for the song facts."
    if not on_a_mac:
        missing["cut_outs"] = NEEDS_A_MAC
    return Fits(
        stills=stills,
        crossings=crossings,
        same_framing=same_framing_of(looks, settings.fits, clip),
        places=[p for p in places if set(p.shots) & taken],
        song=song,
        missing=missing,
    )


def still_cut_out(
    folder: Folder, file: File, still: Still, settings: FitsSettings
) -> Still:
    length = still.end - still.start
    seconds = min(length, settings.cutout_seconds)
    start = round(still.start + (length - seconds) / 2, 3)
    end = round(start + seconds, 3)
    person = still.subject and still.subject.kind == "person"
    for of in (Of.people, Of.things) if person else (Of.things,):
        try:
            report = clip_cutouts(folder, still.clip, start, end, of, None)
            break
        except NoSubject:
            continue
    else:
        return still.model_copy(update={"busy_scenery": True})
    edges = _edge_map(_frame(folder, file, (start + end) / 2, settings.look_edge))
    return still.model_copy(
        update={
            "busy_scenery": False,
            "cut_out": CutOut(
                of=of,
                start=start,
                end=end,
                matte_share=round(1 - report.empty_share, 3),
                cover=report.cover,
                box=report.box,
                free=_free_sides(report.box, edges, settings.free_share),
            ),
        }
    )


def _free_sides(box: Box, edges: NDArray[np.bool_], least: float) -> list[FreeSide]:
    height, width = edges.shape
    left, top, across = box[:3]
    strips: dict[FreeName, tuple[float, NDArray[np.bool_]]] = {
        "above": (top, edges[: ceil(top * height)]),
        "left": (left, edges[:, : ceil(left * width)]),
        "right": (1 - left - across, edges[:, floor((left + across) * width) :]),
    }
    return [
        FreeSide(side=side, share=round(share, 3), detail=round(float(strip.mean()), 3))
        for side, (share, strip) in strips.items()
        if round(share, 3) >= least
    ]


class Span(NamedTuple):
    entry: Side
    exit: Side
    first: int
    last: int


class Touch(NamedTuple):
    first: int
    last: int
    side: Side


class Ends(NamedTuple):
    first: int
    last: int
    top: tuple[int, int]
    bottom: tuple[int, int]


def _still_frames(
    proxy: Path, start: Seconds, end: Seconds, size: tuple[int, int], fps: float
) -> Frames:
    first, total = frame_range(start, end, fps)
    width, height = size
    pictures = pictures_of(proxy, size, first, total, fps, "gray", resample=True)
    return np.array(list(pictures), np.uint8).reshape(-1, height, width)


def _crossings_in(
    frames: Frames, clip: str, start: Seconds, settings: FitsSettings
) -> list[Crossing]:
    if len(frames) < 2:
        return []
    moving = _moving(frames, settings)
    found = [
        crossing
        for along, sides in ((2, ACROSS), (1, DOWN))
        for crossing in _passes(
            np.moveaxis(moving, along, 1), sides, clip, start, settings
        )
    ]
    return sorted(found, key=lambda each: each.start)


def _moving(frames: Frames, settings: FitsSettings) -> NDArray[np.bool_]:
    level = settings.crossing_level * FULL_RANGE
    pictures = frames.astype(np.float32)
    pictures -= _background(frames, level)
    offsets = _exposure_offsets(pictures, level, settings.crossing_exposure_share)
    pictures -= offsets[:, None, None]
    moving: NDArray[np.bool_] = np.abs(pictures, out=pictures) > level
    return moving


def _background(frames: Frames, level: float) -> NDArray[np.float32]:
    brightness = np.median(frames, axis=(1, 2)).astype(np.float32)[:, None, None]
    first = frames[0] - brightness[0]
    last = frames[-1] - brightness[-1]
    background: NDArray[np.float32] = np.where(
        np.abs(first - last) <= level,
        (first + last) / 2,
        np.median(frames - brightness, axis=0),
    )
    return background


def _exposure_offsets(
    differences: NDArray[np.float32], level: float, least: float
) -> NDArray[np.float32]:
    guesses = np.median(differences, axis=(1, 2)).astype(np.float32)
    shares = _moving_shares(differences, guesses, level)
    busiest = int(shares.argmax())
    stillest_before = int(shares[: busiest + 1].argmin())
    stillest_after = busiest + int(shares[busiest:].argmin())
    one, other = (
        _offsets_from(anchor, differences, guesses, level, least)
        for anchor in (stillest_before, stillest_after)
    )
    other_is_stiller = _moving_shares(differences, other, level) < _moving_shares(
        differences, one, level
    )
    return np.where(other_is_stiller, other, one)


def _moving_shares(
    differences: NDArray[np.float32], offsets: NDArray[np.float32], level: float
) -> NDArray[np.float64]:
    moving = np.abs(differences - offsets[:, None, None]) > level
    shares: NDArray[np.float64] = moving.mean(axis=(1, 2))
    return shares


def _offsets_from(
    anchor: int,
    differences: NDArray[np.float32],
    guesses: NDArray[np.float32],
    level: float,
    least: float,
) -> NDArray[np.float32]:
    offsets = guesses.copy()
    for walk in (range(anchor + 1, len(differences)), range(anchor - 1, -1, -1)):
        offset = float(guesses[anchor])
        for number in walk:
            offset = _follow_offset(differences[number], offset, level, least)
            offsets[number] = offset
    return offsets


def _follow_offset(
    picture: NDArray[np.float32], previous: float, level: float, least: float
) -> float:
    agree = np.abs(picture - previous) <= level
    if agree.mean() < least:
        previous = _nearest_peak(picture, previous, level, least)
        agree = np.abs(picture - previous) <= level
    return float(np.median(picture[agree])) if agree.mean() >= least else previous


def _nearest_peak(
    picture: NDArray[np.float32], previous: float, level: float, least: float
) -> float:
    width = level / 2
    lowest = int(np.floor((picture.min() - previous) / width + 0.5))
    highest = int(np.floor((picture.max() - previous) / width + 0.5))
    edges = previous + width * (np.arange(lowest, highest + 2) - 0.5)
    counts, _ = np.histogram(picture, bins=edges)
    centres = ((edges[:-1] + edges[1:]) / 2)[counts >= least * picture.size]
    if not len(centres):
        return previous
    return float(centres[np.abs(centres - previous).argmin()])


def _heights(moving: NDArray[np.bool_]) -> NDArray[np.float32]:
    run = np.zeros(moving.shape[:2], np.int32)
    longest = run.copy()
    for each in np.moveaxis(moving, 2, 0):
        run = (run + 1) * each
        longest = np.maximum(longest, run)
    heights: NDArray[np.float32] = (longest / moving.shape[2]).astype(np.float32)
    return heights


def _passes(
    moving: NDArray[np.bool_],
    sides: tuple[Side, Side],
    clip: str,
    start: Seconds,
    settings: FitsSettings,
) -> list[Crossing]:
    heights = _heights(moving)
    seen = moving.any(axis=2)
    positions = heights.shape[1]
    reaches = (heights >= settings.crossing_cover).astype(np.uint8)
    gap = round(positions * settings.crossing_gap)
    closed = cv2.morphologyEx(
        reaches, cv2.MORPH_CLOSE, np.ones((1, 2 * gap + 1), np.uint8)
    )
    count, labels = cv2.connectedComponents(closed)
    objects = _linked(
        np.asarray(labels, np.int32), count, round(positions * settings.crossing_jump)
    )
    found = []

    def at(index: int) -> Seconds:
        return round(start + index / settings.crossing_fps, 3)

    for label in range(1, int(objects.max()) + 1):
        inside = objects == label
        area = np.where(inside, heights, 0).sum(axis=1)
        for span in _spans(inside, sides, settings.crossing_travel):
            if not _comes_from_outside(seen, span, sides, settings.crossing_jump):
                continue
            rows = slice(span.first, span.last + 1)
            found.append(
                Crossing(
                    clip=clip,
                    start=at(span.first),
                    end=at(span.last + 1),
                    entry=span.entry,
                    exit=span.exit,
                    widest=at(span.first + int(area[rows].argmax())),
                    cover=round(float(heights[rows][inside[rows]].max()), 3),
                )
            )
    return found


def _linked(labels: NDArray[np.int32], count: int, jump: int) -> NDArray[np.int32]:
    ends = [_ends_of(labels == label) for label in range(1, count)]
    close = [
        (before, after)
        for before, earlier in enumerate(ends)
        for after, later in enumerate(ends)
        if earlier.last < later.first <= earlier.last + MOST_FRAMES_APART
        and _distance(earlier.bottom, later.top) <= jump
    ]
    objects = np.zeros(count, np.int32)
    for number, group in enumerate(_components(len(ends), close), 1):
        objects[[label + 1 for label in group]] = number
    return objects[labels]


def _distance(one: tuple[int, int], other: tuple[int, int]) -> int:
    return max(other[0] - one[1], one[0] - other[1], 0)


def _ends_of(inside: NDArray[np.bool_]) -> Ends:
    rows = np.flatnonzero(inside.any(axis=1))
    first, last = int(rows[0]), int(rows[-1])
    return Ends(first, last, _extent(inside[first]), _extent(inside[last]))


def _extent(row: NDArray[np.bool_]) -> tuple[int, int]:
    columns = np.flatnonzero(row)
    return int(columns[0]), int(columns[-1])


def _comes_from_outside(
    seen: NDArray[np.bool_], span: Span, sides: tuple[Side, Side], jump: float
) -> bool:
    ends = ((span.first, span.entry), (span.last, span.exit))
    return all(_reach(seen[frame], side == sides[0]) <= jump for frame, side in ends)


def _reach(row: NDArray[np.bool_], from_start: bool) -> float:
    parts = runs(row)
    far = parts[0][1] + 1 if from_start else len(row) - parts[-1][0]
    return far / len(row)


def _spans(
    inside: NDArray[np.bool_], sides: tuple[Side, Side], travel: float
) -> list[Span]:
    touches = sorted(
        Touch(first, last, side)
        for side, column in zip(sides, (inside[:, 0], inside[:, -1]))
        for first, last in runs(column)
    )
    return _by_touching(touches) or _by_travel(inside, sides, travel)


def runs(rows: NDArray[np.bool_]) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[False], rows, [False]])))
    return [(int(start), int(end) - 1) for start, end in zip(edges[::2], edges[1::2])]


def _by_touching(touches: list[Touch]) -> list[Span]:
    left_over = list(touches)
    spans = []
    for entry in touches:
        for leave in left_over:
            if (
                leave.side != entry.side
                and leave.first > entry.first
                and leave.last > entry.last
            ):
                left_over.remove(leave)
                spans.append(Span(entry.side, leave.side, entry.first, leave.last))
                break
    return spans


def _by_travel(
    inside: NDArray[np.bool_], sides: tuple[Side, Side], least: float
) -> list[Span]:
    ends = _ends_of(inside)
    width = inside.shape[1]
    if ends.last == ends.first:
        return []
    moved = (sum(ends.bottom) - sum(ends.top)) / 2
    if abs(moved) < least * width:
        return []
    step = moved / (ends.last - ends.first)
    if step > 0 and ends.top[0] - step <= 0 and ends.bottom[1] + step >= width - 1:
        return [Span(sides[0], sides[1], ends.first, ends.last)]
    if step < 0 and ends.top[1] - step >= width - 1 and ends.bottom[0] + step <= 0:
        return [Span(sides[1], sides[0], ends.first, ends.last)]
    return []


def _crossings(
    folder: Folder, file: File, still: Still, settings: FitsSettings
) -> list[Crossing]:
    assert file.video
    path = _cache_path(
        folder,
        f"{still.clip}-crossings",
        [
            proxy_path(folder, file).stem,
            still.start,
            still.end,
            *settings.model_dump(include=CROSSING_SETTINGS).values(),
            "crossings3",
        ],
        "json",
    )
    if path.exists():
        return CROSSINGS.validate_json(path.read_bytes())
    size = fit(file.video.width, file.video.height, settings.look_edge)
    frames = _still_frames(
        ready_proxy(folder, file), still.start, still.end, size, settings.crossing_fps
    )
    first, _ = frame_range(still.start, still.end, settings.crossing_fps)
    found = _crossings_in(frames, still.clip, first / settings.crossing_fps, settings)
    replace_file(path, CROSSINGS.dump_json(found))
    return found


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
    high = max(CANNY_FLOOR, min(FULL_RANGE, round(middle * (1 + CANNY_BAND))))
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
    reel_start: Seconds,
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
            level_db=_level_db(wave, reel_start + run[0], reel_start + run[-1]),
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


def _cache_path(
    folder: Folder, name: str, parts: Sequence[object], suffix: str
) -> Path:
    return folder.state / "cache/fits" / f"{name}-{short_fingerprint(parts)}.{suffix}"


def _look(folder: Folder, shot: Shot, file: File, settings: FitsSettings) -> Look:
    path = _cache_path(
        folder,
        shot.id,
        [
            proxy_path(folder, file).stem,
            shot.in_,
            shot.out,
            settings.look_edge,
            "look1",
        ],
        "npy",
    )
    if path.exists():
        picture = np.load(path)
    else:
        picture = _frame(folder, file, (shot.in_ + shot.out) / 2, settings.look_edge)
        saved = io.BytesIO()
        np.save(saved, picture)
        replace_file(path, saved.getvalue())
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
        [each.at for each in reel_onsets(folder, song)],
        settings,
        folder_settings(folder).hits,
        song.steps_per_beat,
        song.reel_start,
    )
