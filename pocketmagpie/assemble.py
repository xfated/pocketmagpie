"""Cutting a reel: which moment of which clip plays during which beats of the song."""

from collections.abc import Iterator
from datetime import datetime
from itertools import combinations, groupby, pairwise
from math import ceil
from pathlib import Path
from random import Random
from typing import Any, Literal, NamedTuple, get_args

import numpy as np
from pydantic import AwareDatetime, Field

from pocketmagpie.analyse import Shot, load_shots
from pocketmagpie.colour import Gamma, match, middle
from pocketmagpie.effects import Use
from pocketmagpie.framing import Box, Crop, main_subject
from pocketmagpie.outings import (
    Outing,
    OutingSettings,
    Pacing,
    outing_folder,
    outing_settings,
)
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips
from pocketmagpie.scan import Video
from pocketmagpie.song import Band, Song, analyse_song, load_song, song_path, song_step
from pocketmagpie.state import Folder, State, Step, UserError, actor, file_hash

HISTORY = "history.jsonl"
SHORTEST = 0.25  # Seconds. A shorter piece of a bar joins its neighbour.
NEAR = 4  # Seconds. Shots of one clip that are closer than this look the same.
TOLERANCE = 1.01  # Between frame rates that are meant to be the same.
REACH = 30  # Slots. Shots further apart aren't swapped, which keeps long reels fast.

type Letter = Literal["a", "b", "c"]
LETTERS: tuple[Letter, ...] = get_args(Letter.__value__)


class Clip(State):
    """One shot of the reel. Times are in seconds from the first frame of the file."""

    slot: int
    shot: str
    file: str
    in_: float = Field(alias="in")
    out: float
    speed: float = Field(default=1, gt=0)
    why: str
    pinned: bool = False  # Then cutting again keeps it as it is.
    subject: Box | None = None  # What automatic crops show.
    crops: dict[str, Crop] = Field(default_factory=dict)  # Yours, for each format.
    gamma: Gamma | None = None  # Brings its colours closer to the other clips.

    @property
    def length(self) -> float:
        """The seconds of the reel that it fills."""
        return (self.out - self.in_) / self.speed


class Slot(State):
    """A part of the song that shows one shot. Times are in seconds of the song."""

    start: float
    end: float
    band: Band
    pinned: Clip | None = None


class Head(State):
    """`edits/head.json`: the current revision."""

    alternative: Letter
    revision: int


class Edit(Head):
    """A line of `history.jsonl`: a command, and the revision that it led to."""

    at: AwareDatetime
    actor: str
    command: str


class Revision(Head):
    """`edits/<alternative>/r0001.json`. It is never changed, only followed by others."""

    parent: int | None
    command: str
    actor: str | None = None
    settings: OutingSettings
    clips: list[Clip]
    effects: list[Use] = Field(default_factory=list)


def _edits(folder: Folder, outing: Outing) -> Path:
    return outing_folder(folder, outing) / "edits"


def revision_path(folder: Folder, outing: Outing, head: Head) -> Path:
    name = f"r{head.revision:04}.json"
    return _edits(folder, outing) / head.alternative / name


def load_revision(folder: Folder, outing: Outing, head: Head | None = None) -> Revision:
    """This revision, or the current one."""
    if head:
        return Revision.load(revision_path(folder, outing, head))
    path = _edits(folder, outing) / "head.json"
    if not path.exists():
        raise UserError(f"There is no cut yet. Fix: pmag assemble {outing.id}")
    return Revision.load(revision_path(folder, outing, Head.load(path)))


def last_revision(folder: Folder, outing: Outing) -> Revision | None:
    """The current revision, or none if its file is gone, for example deleted."""
    path = _edits(folder, outing) / "head.json"
    head = Head.load(path) if path.exists() else None
    known = head and revision_path(folder, outing, head).exists()
    return load_revision(folder, outing) if known else None


def _setting_inputs(settings: OutingSettings) -> dict[str, str]:
    return {f"settings.{k}": str(v) for k, v in settings.model_dump().items()}


def same_cut(old: OutingSettings, new: OutingSettings) -> bool:
    """Whether only settings differ that need no other clips."""
    kept: Any = {
        "exclude": {
            "vibe": True,
            "look": True,
            "formats": True,
            "framing": True,
            "colour_match": True,
            "song": {"fade_out"},
        },
    }
    return old.model_dump(**kept) == new.model_dump(**kept)


def slowest(video: Video, fps: float) -> float:
    """The slowest speed that still has a new picture in every frame of the reel."""
    speed = fps / video.fps
    return speed if speed < 1 / TOLERANCE else 1  # Rates are measured a little off.


def output_fps(folder: Folder, settings: OutingSettings) -> float:
    """The highest frame rate among the formats of the outing."""
    found = presets(folder)
    names = settings.formats or found.defaults.formats
    known = [found.formats[name].fps for name in names if name in found.formats]
    return max(known, default=found.defaults.fps)


def assemble_step(folder: Folder, outing: Outing) -> Step:
    place = outing_folder(folder, outing)

    def inputs() -> dict[str, str]:
        # The beats follow from the song and the settings, so they aren't listed.
        paths = [place / "shots.json", song_path(folder, outing)]
        found = {
            path.relative_to(place).as_posix(): file_hash(path)
            if path.exists()
            else "missing"
            for path in paths
        }
        settings = outing_settings(folder, outing)
        fps = f"{presets(folder).defaults.fps} {output_fps(folder, settings)}"
        return found | _setting_inputs(settings) | {"fps": fps}

    return Step("assemble", place / "stamps", inputs)


def revision_numbers(folder: Folder, outing: Outing, alternative: str) -> list[int]:
    paths = (_edits(folder, outing) / alternative).glob("r[0-9]*[0-9].json")
    return sorted(int(path.stem[1:]) for path in paths)


def add_revision(
    folder: Folder,
    outing: Outing,
    old: Revision | None,
    command: str,
    clips: list[Clip],
    alternative: Letter = "a",
    current: bool = True,
    effects: list[Use] | None = None,
) -> Revision:
    """Save a cut after the old one, if it, its effects or the settings are different,
    and make it the current one. Without effects, it keeps those of the old one."""
    settings = outing_settings(folder, outing)
    clips = [clip.model_copy(update={"slot": n}) for n, clip in enumerate(clips, 1)]
    # A change of the look, for example, works without the shots.
    if (outing_folder(folder, outing) / "shots.json").exists():
        shots = load_shots(folder, outing)
        # Each file counts once, also a long one.
        goal = middle(tone for tones in shots.tones.values() if (tone := middle(tones)))
        for clip in clips:
            clip.subject = main_subject(_seconds(shots.subjects, clip))
            mine = middle(_seconds(shots.tones, clip))
            clip.gamma = (
                match(mine, goal, settings.colour_match) if mine and goal else None
            )
    if effects is None:
        effects = old.effects if old else []
    if old and (old.clips, old.settings, old.effects) == (clips, settings, effects):
        return old
    alternative = old.alternative if old else alternative
    new = Revision(
        alternative=alternative,
        revision=max(revision_numbers(folder, outing, alternative), default=0) + 1,
        parent=old.revision if old else None,
        command=command,
        actor=actor(),
        settings=settings,
        clips=clips,
        effects=effects,
    )
    note_edit(folder, outing, new, command)
    new.save(revision_path(folder, outing, new))
    if current:
        move_head(folder, outing, new)
    return new


def _seconds[T](found: dict[str, list[T]], clip: Clip) -> list[T]:
    """What was found in the seconds that this clip shows."""
    seconds = found.get(clip.file, [])
    # Times were rounded, and a last part-second has no picture of its own.
    first = min(int(clip.in_ + 1e-4), len(seconds) - 1)
    return seconds[first : ceil(clip.out - 1e-4)]


def note_edit(folder: Folder, outing: Outing, new: Revision, command: str) -> None:
    """Add it to the history. This comes first, so if it fails, nothing has changed."""
    head = {"alternative": new.alternative, "revision": new.revision}
    now = datetime.now().astimezone()
    edit = Edit.model_validate(
        {**head, "at": now, "actor": actor(), "command": command}
    )
    edit.append(outing_folder(folder, outing) / HISTORY)


def move_head(folder: Folder, outing: Outing, new: Revision) -> None:
    """Make this the current revision."""
    head = Head(alternative=new.alternative, revision=new.revision)
    edits = _edits(folder, outing)
    head.save(edits / "head.json")
    # The settings are the ones of this revision now, so it needn't be cut again.
    assemble_step(folder, outing).amend(
        _setting_inputs(new.settings),
        [revision_path(folder, outing, new), edits / "head.json"],
    )


def assemble(
    folder: Folder, outing: Outing, command: str = "assemble", alternatives: int = 1
) -> Revision:
    """Cut the reel around the pinned clips. Without changes, the revision stays.

    With more alternatives, also cut the others. The current one stays the current one.
    """

    def work() -> tuple[Revision, list[Path]]:
        place = outing_folder(folder, outing)
        found = load_shots(folder, outing)
        settings = outing_settings(folder, outing)
        here = {file.id: file for file in clips(folder, outing)}
        output = output_fps(folder, settings)
        slow = {
            id: slowest(file.video, output)
            for id, file in here.items()
            if file.video and file.video.slow_motion
        }
        lengths = {id: length for id, length in found.lengths.items() if id in here}
        head = place / "edits/head.json"
        old = last_revision(folder, outing)
        pinned = [
            clip
            for clip in (old.clips if old else [])
            if clip.pinned
            and clip.out <= lengths.get(clip.file, 0) + 1e-6  # It was rounded.
        ]
        fps = presets(folder).defaults.fps
        if song_step(folder, outing).status(needs={}).status != "ready":
            analyse_song(folder, outing)
        song = load_song(folder, outing)
        usable = [lengths[s.file] for s in _usable(found.shots, lengths, settings)]
        longest = max(usable or lengths.values(), default=0)
        slots = cut_points(song, settings, fps, longest)
        slots = keep_pinned(slots, pinned, int(longest * fps) / fps)
        if slots[-1].end > song.duration + 1 / fps:
            raise UserError(
                "The pinned clips are longer than the rest of the song. Fix: unpin "
                f"one with: pmag edit unpin {outing.id} <number>"
            )
        current = old.alternative if old else "a"
        made = [head]
        for letter in (*(x for x in LETTERS[:alternatives] if x != current), current):
            before = old
            if letter != current:
                numbers = revision_numbers(folder, outing, letter)
                before = (
                    load_revision(
                        folder, outing, Head(alternative=letter, revision=max(numbers))
                    )
                    if numbers
                    else None
                )
            chosen = fill(slots, found.shots, lengths, settings, song, letter, slow)
            new = add_revision(
                folder, outing, before, command, chosen, letter, letter == current
            )
            made.append(revision_path(folder, outing, new))
        return new, made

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
        wanted = settings.pacing.max_seconds + 0.1  # Beats aren't perfectly even.
        edges = _split(start, end, song.beats, longest - 1 / fps, wanted)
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


def _split(
    start: float, end: float, beats: list[float], longest: float, wanted: float
) -> list[float]:
    """Cut a slot that is longer than every clip, or than you want, on the beat nearest
    to its middle."""
    inside = [b for b in beats if start + SHORTEST <= b <= end - SHORTEST]
    if end - start <= (min(longest, wanted) if inside else longest):
        return [start, end]
    if not inside:
        raise UserError(
            f"No clip is long enough for the {end - start:.1f} s from {start:.1f} s "
            "in the song. Fix: add a longer clip to the outing, or start at a later "
            "part of the song with: pmag set <outing> song.start=<seconds>"
        )
    middle = min(inside, key=lambda beat: abs(beat - (start + end) / 2))
    before = _split(start, middle, beats, longest, wanted)
    return before[:-1] + _split(middle, end, beats, longest, wanted)


def keep_pinned(slots: list[Slot], pinned: list[Clip], longest: float) -> list[Slot]:
    """Make room for the pinned clips, which keep their number and exact length.

    The cuts after them are on the beat again. If there are now fewer slots, the last
    pinned clips move to the end.
    """
    waiting = sorted(pinned, key=lambda clip: clip.slot)
    if not waiting:
        return slots
    now, end = slots[0].start, slots[-1].end
    found: list[Slot] = []
    while True:
        free = end - now - sum(clip.length for clip in waiting)
        band = next((slot.band for slot in slots if slot.end > now), slots[-1].band)
        clip = None
        if waiting and (waiting[0].slot == len(found) + 1 or free < SHORTEST):
            clip = waiting.pop(0)
            length = clip.length
        elif free < SHORTEST:
            return found
        else:
            length = next(s.end for s in slots if s.end > now + SHORTEST - 1e-6) - now
            if free - length < SHORTEST:
                length = free
            length = min(length, longest)
        stop = round(now + length, 6)
        found.append(Slot(start=now, end=stop, band=band, pinned=clip))
        now = stop


def centre(shot: Shot, length: float, room: float) -> float:
    """Where to start in a clip, so that the middle of the shot is in the middle."""
    return min(max(0, (shot.in_ + shot.out - length) / 2), room)


def _wanted(settings: OutingSettings) -> set[str]:
    heroes = {hero.partition("@")[0] for hero in settings.hero_shots}
    return heroes | {*settings.must_include}


def _usable(
    shots: list[Shot], durations: dict[str, float], settings: OutingSettings
) -> list[Shot]:
    """The shots that are still there, without the ones you don't want."""
    wanted = _wanted(settings)
    return [
        shot
        for shot in shots
        if shot.file in durations
        and (
            shot.id in wanted
            or shot.id not in settings.exclude
            and settings.ratings.get(shot.id, 5) >= settings.min_rating
        )
    ]


class _Place(NamedTuple):
    """What a slot shows. A pinned clip may have no shot any more."""

    number: int
    file: str
    in_: float
    out: float
    shot: Shot | None = None
    worth: float = 0  # Apart from what the other slots show.


class _Reel:
    """The shots chosen so far, and how good each choice is."""

    def __init__(
        self,
        slots: list[Slot],
        shots: list[Shot],
        durations: dict[str, float],
        settings: OutingSettings,
        letter: Letter,
        slow: dict[str, float],
    ) -> None:
        self.slow = slow
        self.slots, self.durations, self.settings = slots, durations, settings
        usable = _usable(shots, durations, settings)
        self.unwanted = [shot for shot in shots if shot not in usable]
        shots = usable

        def lively(shot: Shot) -> tuple[float, str]:
            # A shaking camera moves the picture too, but that doesn't make it lively.
            return shot.scores.motion * shot.scores.steadiness, shot.id

        # From 0 for the calmest shot to 1 for the liveliest one.
        self.liveliness = {
            shot.id: place / max(1, len(shots) - 1)
            for place, shot in enumerate(sorted(shots, key=lively))
        }
        # Each alternative prefers other shots, and always the same ones.
        self.taste = {
            shot.id: Random(f"{letter} {shot.id}").uniform(0, 0.3)
            if letter != "a"
            else 0
            for shot in shots
        }
        self.places: dict[int, _Place] = {}
        for number, slot in enumerate(slots):
            if clip := slot.pinned:
                self.places[number] = _Place(number, clip.file, clip.in_, clip.out)

    def shown(self, file: str, *without: int) -> list[_Place]:
        return [
            place
            for place in self.places.values()
            if place.file == file and place.number not in without
        ]

    def speed(self, number: int, file: str) -> float:
        slowed = self.slots[number].band in self.settings.slowmo_in
        return self.slow.get(file, 1) if slowed else 1

    def place(self, number: int, shot: Shot, shown: list[_Place]) -> _Place | None:
        """The part of the shot's clip to show, or none if the clip is too short."""
        slot, weights = self.slots[number], self.settings.weights
        length = (slot.end - slot.start) * self.speed(number, shot.file)
        room = self.durations[shot.file] - length
        if room < 0:
            return None
        middle = centre(shot, length, room)
        # If that was shown already, try right before and after what was shown.
        unwanted = [other for other in self.unwanted if other.file == shot.file]
        seen: list[_Place | Shot] = [*shown, *unwanted]
        begins = np.array([old.in_ for old in seen])
        ends = np.array([old.out for old in seen])
        starts = np.array([middle, 0, room, *(begins - length), *ends])
        starts = starts[(starts >= 0) & (starts <= room)]
        latest = np.minimum.outer(starts + length, ends)
        again = (latest - np.maximum.outer(starts, begins)).clip(0).round(3)
        # Showing a moment again is better than what you don't want to see.
        again[:, len(shown) :] *= 100
        again = again.sum(axis=1)
        first = np.lexsort((starts, abs(starts - middle), again))[0]
        start, repeated = float(starts[first]), float(again[first])
        # The scores say nothing about the footage outside the shot.
        known = min(start + length, shot.out) - max(start, shot.in_)
        good = weights.quality * shot.total
        good += weights.energy * _fit(slot.band, self.liveliness[shot.id])
        stars = self.settings.ratings.get(shot.id, 3)
        worth = (
            good * max(0, known) / length
            + weights.rating * (stars - 3) / 2
            + self.taste[shot.id]
            - 100 * repeated  # Only when nothing new is long enough.
        )
        start, end = round(start, 6), round(start + length, 6)
        return _Place(number, shot.file, start, end, shot, worth)

    def value(self, place: _Place, shown: list[_Place]) -> float:
        """What this choice adds to the reel beside the others of its clip. They count
        more if they are next to it in the reel, or near it in the clip."""
        alike = sum(
            1
            + (abs(old.number - place.number) == 1)
            + (old.in_ - place.out < NEAR and place.in_ - old.out < NEAR)
            for old in shown
        )
        return place.worth - self.settings.weights.variety * alike

    def options(self, number: int, shots: list[Shot]) -> Iterator[tuple[float, _Place]]:
        for shot in shots:
            shown = self.shown(shot.file)
            if place := self.place(number, shot, shown):
                yield self.value(place, shown), place

    def improve(self, numbers: list[int]) -> None:
        """Swap the shots of two slots, wherever that makes the reel better."""
        for a, b in combinations(numbers, 2):
            if b - a > REACH:
                continue
            old_a, old_b = self.places[a], self.places[b]
            assert old_a.shot and old_b.shot
            new_a = self.place(a, old_b.shot, self.shown(old_b.file, a, b))
            if not new_a:
                continue
            beside = self.shown(old_a.file, a, b)
            if new_a.file == old_a.file:
                beside.append(new_a)
            new_b = self.place(b, old_a.shot, beside)
            if new_b and self._pair(new_a, new_b) > self._pair(old_a, old_b) + 1e-9:
                self.places |= {a: new_a, b: new_b}

    def _pair(self, a: _Place, b: _Place) -> float:
        return sum(
            self.value(place, self.shown(place.file, a.number, b.number))
            for place in (a, b)
        )


def fill(
    slots: list[Slot],
    shots: list[Shot],
    durations: dict[str, float],
    settings: OutingSettings,
    song: Song,
    letter: Letter = "a",
    slow: dict[str, float] | None = None,
) -> list[Clip]:
    """Choose a shot for each slot: first the ones you asked for, then the best.

    `slow` has the speed of the slow-motion files.

    A moment of a clip is shown again only when nothing new is long enough.
    """
    heroes = dict(hero.partition("@")[::2] for hero in settings.hero_shots)
    wanted = _wanted(settings)
    reel = _Reel(slots, shots, durations, settings, letter, slow or {})
    shots = _usable(shots, durations, settings)
    pinned = {slot.pinned.shot for slot in slots if slot.pinned}
    waiting = {s.id: s for s in shots if s.id in wanted and s.id not in pinned}

    strong = _strong_moments(slots, song)
    for id, at in sorted(heroes.items(), key=lambda hero: not hero[1]):
        for number in strong.get(at) or strong[""]:
            if id not in waiting or number in reel.places:
                continue
            if place := reel.place(number, waiting[id], reel.shown(waiting[id].file)):
                reel.places[number] = place
                del waiting[id]
    free = [number for number in range(len(slots)) if number not in reel.places]
    # The shortest clips first, because they fit in the fewest slots.
    for shot in sorted(waiting.values(), key=lambda s: (durations[s.file], s.id)):
        options = [
            option
            for number in free
            if number not in reel.places
            for option in reel.options(number, [shot])
        ]
        if not options:
            raise UserError(
                f"There is no room for {shot.id}, which must be in the reel. Fix: make "
                "the reel longer, unpin a clip, or take a shot out of hero_shots or "
                "must_include with pmag set"
            )
        place = max(options, key=lambda option: option[0])[1]
        reel.places[place.number] = place
    for number in free:
        if number not in reel.places:
            options = [*reel.options(number, shots)]
            if not options:
                raise UserError(
                    "There are no shots to use. Fix: add clips to the outing, or allow "
                    "more shots with: pmag set <outing> exclude=null min_rating=1"
                )
            reel.places[number] = max(options, key=lambda option: option[0])[1]
    reel.improve(free)
    return [_clip(reel, number, heroes) for number in range(len(slots))]


def _strong_moments(slots: list[Slot], song: Song) -> dict[str, list[int]]:
    """The slots for a hero shot, the best first: in the loudest part of each band, at
    the end, or, without a wish, where the loudest part of all starts and at the end."""

    def energy(number: int) -> float:
        middle = (slots[number].start + slots[number].end) / 2
        return max(
            (b.energy for b in song.bars if b.start <= middle < b.end), default=0
        )

    runs = [
        [*run] for _, run in groupby(range(len(slots)), key=lambda n: slots[n].band)
    ]
    found: dict[str, list[int]] = {}
    runs.sort(key=lambda run: max(map(energy, run)))
    for run in runs:
        band = slots[run[0]].band
        found[band] = run + found.get(band, [])
    numbers = [*range(len(slots))]
    return found | {"end": numbers[::-1], "": [runs[-1][0], numbers[-1]]}


def _clip(reel: _Reel, number: int, heroes: dict[str, str]) -> Clip:
    slot, place = reel.slots[number], reel.places[number]
    if slot.pinned:
        return slot.pinned
    shot, settings = place.shot, reel.settings
    assert shot
    reasons = []
    if shot.id in heroes:
        reasons.append("hero shot")
    elif shot.id in settings.must_include:
        reasons.append("must be in the reel")
    if stars := settings.ratings.get(shot.id):
        reasons.append(f"{stars} of 5 stars")
    reasons.append(f"quality {shot.total:.2f}")
    suits = _fit(slot.band, reel.liveliness[shot.id])
    reasons.append(f"{suits:.0%} fit for a {slot.band}-energy part")
    if others := len(reel.shown(shot.file, number)):
        reasons.append(f"1 of {others + 1} shots from this clip")
    speed = reel.speed(number, shot.file)
    if speed < 1:
        reasons.append("slow motion")
    times: dict[str, Any] = {"in": place.in_, "out": place.out, "speed": speed}
    return Clip(
        slot=number + 1,
        shot=shot.id,
        file=shot.file,
        **times,
        why=", ".join(reasons),
    )


def _fit(band: Band, liveliness: float) -> float:
    """How well a shot suits the music: calm for quiet bars, lively for loud ones."""
    wanted = {"low": 0, "mid": 0.5, "high": 1}[band]
    return 1 - abs(liveliness - wanted)
