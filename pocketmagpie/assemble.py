"""Cutting a reel: which moment of which clip plays during which beats of the song."""

from collections.abc import Iterator
from itertools import groupby, pairwise
from pathlib import Path
from typing import Literal

from pydantic import Field

from pocketmagpie.analyse import Shot, load_shots
from pocketmagpie.outings import (
    Outing,
    OutingSettings,
    Pacing,
    outing_folder,
    outing_settings,
)
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips
from pocketmagpie.song import Band, Song, load_song
from pocketmagpie.state import Folder, State, Step, UserError, file_hash

SHORTEST = 0.25  # Seconds. A shorter piece of a bar joins its neighbour.


class Slot(State):
    """A part of the song that shows one shot. Times are in seconds of the song."""

    start: float
    end: float
    band: Band


class Clip(State):
    """One shot of the reel. Times are in seconds from the first frame of the file."""

    slot: int
    shot: str
    file: str
    in_: float = Field(alias="in")
    out: float
    why: str


class Head(State):
    """`edits/head.json`: the current revision."""

    alternative: Literal["a", "b", "c"]
    revision: int


class Revision(Head):
    """`edits/<alternative>/r0001.json`. It is never changed, only followed by others."""

    parent: int | None
    command: str
    settings: OutingSettings
    clips: list[Clip]


def _edits(folder: Folder, outing: Outing) -> Path:
    return outing_folder(folder, outing) / "edits"


def _revision_path(folder: Folder, outing: Outing, head: Head) -> Path:
    name = f"r{head.revision:04}.json"
    return _edits(folder, outing) / head.alternative / name


def load_revision(folder: Folder, outing: Outing) -> Revision:
    """The current revision."""
    path = _edits(folder, outing) / "head.json"
    if not path.exists():
        raise UserError(f"There is no cut yet. Fix: pmag assemble {outing.id}")
    return Revision.load(_revision_path(folder, outing, Head.load(path)))


def last_revision(folder: Folder, outing: Outing) -> Revision | None:
    """The current revision, or none if its file is gone, for example deleted."""
    path = _edits(folder, outing) / "head.json"
    head = Head.load(path) if path.exists() else None
    known = head and _revision_path(folder, outing, head).exists()
    return load_revision(folder, outing) if known else None


def assemble_step(folder: Folder, outing: Outing) -> Step:
    place = outing_folder(folder, outing)

    def inputs() -> dict[str, str]:
        found = {
            name: file_hash(place / name) if (place / name).exists() else "missing"
            for name in ("shots.json", "beats.json")
        }
        settings = outing_settings(folder, outing)
        return found | {
            **{f"settings.{k}": str(v) for k, v in settings.model_dump().items()},
            "fps": str(presets(folder).defaults.fps),
        }

    return Step("assemble", place / "stamps", inputs)


def assemble(folder: Folder, outing: Outing) -> Revision:
    """Cut the reel. It is a new revision only if something changed."""

    def work() -> tuple[Revision, list[Path]]:
        place = outing_folder(folder, outing)
        found = load_shots(folder, outing)
        settings = outing_settings(folder, outing)
        here = {file.id for file in clips(folder, outing)}
        lengths = {id: length for id, length in found.lengths.items() if id in here}
        chosen = fill(
            cut_points(
                load_song(folder, outing),
                settings,
                presets(folder).defaults.fps,
                longest=max(lengths.values(), default=0),
            ),
            found.shots,
            lengths,
        )
        head = place / "edits/head.json"
        old = last_revision(folder, outing)
        if old and (old.clips, old.settings) == (chosen, settings):
            return old, [_revision_path(folder, outing, old), head]
        numbers = [
            int(path.stem[1:]) for path in (place / "edits/a").glob("r[0-9]*[0-9].json")
        ]
        new = Revision(
            alternative="a",
            revision=max(numbers, default=0) + 1,
            parent=old.revision if old else None,
            command="assemble",
            settings=settings,
            clips=chosen,
        )
        path = _revision_path(folder, outing, new)
        new.save(path)
        Head(alternative="a", revision=new.revision).save(head)
        return new, [path, head]

    return assemble_step(folder, outing).run(work)


def cut_points(
    song: Song, settings: OutingSettings, fps: float, longest: float
) -> list[Slot]:
    """Divide the song into slots, with every cut on a beat and on a frame."""
    first = settings.song.start
    last = min(first + settings.length, song.duration)
    if last - first < SHORTEST:
        raise UserError(
            f"The song is {song.duration:.1f} s long, so a reel can't start at "
            f"{first:g} s. Fix: pmag set <outing> song.start=0"
        )
    starts = [
        (max(start, first), band)
        for start, band in _starts(song, settings.pacing)
        if start < last - SHORTEST
    ]
    # Cuts before the reel starts are now all at `first`, so only the last one counts.
    places: list[tuple[float, Band]] = []
    for start, band in starts:
        if places and start - places[-1][0] < SHORTEST:
            places[-1] = (places[-1][0], band)
        else:
            places.append((start, band))
    slots = []
    for (start, band), (end, _) in pairwise([*places, (last, "mid")]):
        edges = _split(start, end, song.beats, longest - 1 / fps)
        slots += [Slot(start=a, end=b, band=band) for a, b in pairwise(edges)]

    frames = int((last - first) * fps + 0.001)  # Never more than the song has.

    def on_frame(time: float) -> float:
        return round(first + min(frames, round((time - first) * fps)) / fps, 6)

    return [
        Slot(start=on_frame(s.start), end=on_frame(s.end), band=s.band) for s in slots
    ]


def _starts(song: Song, pacing: Pacing) -> Iterator[tuple[float, Band]]:
    """Where a new shot starts in the whole song."""
    for band, run in groupby(song.bars, key=lambda bar: bar.band):
        number, unit = getattr(pacing, band).split()
        every = int(number)
        for place, bar in enumerate(run):
            if unit.startswith("beat"):
                yield bar.start, band
                # The first beat of the bar can be a little off its start.
                inside = [b for b in song.beats if bar.start + 0.1 <= b < bar.end]
                for beat in inside[every - 1 :: every]:
                    if bar.start + SHORTEST <= beat <= bar.end - SHORTEST:
                        yield beat, band
            elif place % every == 0:
                yield bar.start, band


def _split(start: float, end: float, beats: list[float], longest: float) -> list[float]:
    """Cut a slot that is longer than every clip, on the beat nearest to its middle."""
    if end - start <= longest:
        return [start, end]
    inside = [b for b in beats if start + SHORTEST <= b <= end - SHORTEST]
    if not inside:
        raise UserError(
            f"No clip is long enough for the {end - start:.1f} s from {start:.1f} s "
            "in the song. Fix: add a longer clip to the outing, or start at a later "
            "part of the song with: pmag set <outing> song.start=<seconds>"
        )
    middle = min(inside, key=lambda beat: abs(beat - (start + end) / 2))
    before = _split(start, middle, beats, longest)
    return before[:-1] + _split(middle, end, beats, longest)


def fill(
    slots: list[Slot], shots: list[Shot], durations: dict[str, float]
) -> list[Clip]:
    """Give each slot, in order, the best shot that is left.

    A moment of a clip is shown again only when nothing new is long enough.
    """
    shots = [shot for shot in shots if shot.file in durations]
    by_motion = sorted(shots, key=lambda shot: (shot.scores.motion, shot.id))
    # From 0 for the calmest shot to 1 for the liveliest one.
    liveliness = {
        shot.id: place / max(1, len(shots) - 1) for place, shot in enumerate(by_motion)
    }
    chosen: list[Clip] = []
    for number, slot in enumerate(slots, 1):
        length = slot.end - slot.start
        options = []
        for shot in shots:
            room = durations[shot.file] - length
            if room < 0:
                continue
            used = [(clip.in_, clip.out) for clip in chosen if clip.file == shot.file]
            centre = min(max(0, (shot.in_ + shot.out - length) / 2), room)
            # If that was shown already, try right before and after what was shown.
            starts = [centre, 0, room, *(x for a, b in used for x in (a - length, b))]
            start, repeated = min(
                (
                    (
                        start,
                        sum(
                            max(0, min(start + length, b) - max(start, a))
                            for a, b in used
                        ),
                    )
                    for start in starts
                    if 0 <= start <= room
                ),
                key=lambda place: (round(place[1], 3), abs(place[0] - centre)),
            )
            fit = _fit(slot.band, liveliness[shot.id])
            score = 0.6 * shot.total + 0.4 * fit
            away = round(abs(start - centre), 3)
            rank = (round(repeated, 3), away, -score, shot.id)
            options.append((rank, shot, start, fit))
        if not options:
            raise UserError("There are no shots to use. Fix: add clips to the outing.")
        _, shot, start, fit = min(options, key=lambda option: option[0])
        chosen.append(
            Clip(
                slot=number,
                shot=shot.id,
                file=shot.file,
                **{"in": round(start, 6)},
                out=round(start + length, 6),
                why=f"quality {shot.total:.2f}, {fit:.0%} fit for a {slot.band}-energy "
                "part",
            )
        )
    return chosen


def _fit(band: Band, liveliness: float) -> float:
    """How well a shot suits the music: calm for quiet bars, lively for loud ones."""
    wanted = {"low": 0, "mid": 0.5, "high": 1}[band]
    return 1 - abs(liveliness - wanted)
