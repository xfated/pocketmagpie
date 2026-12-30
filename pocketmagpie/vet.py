from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple

import numpy as np
from pydantic import AwareDatetime, Field, ValidationError

from pocketmagpie import collage, effects, mattes, moves, shape_follow, zones
from pocketmagpie.assemble import Clip, Revision, load_revision
from pocketmagpie.beat_cuts import CutOnBeat, cuts_of
from pocketmagpie.collage import Cell, Collage, reads_cut_outs
from pocketmagpie.cutout_checks import TEXT_LENGTH
from pocketmagpie.cutouts import cutout_inputs
from pocketmagpie.effects import Use, magpie
from pocketmagpie.insets import Inset, matte_names
from pocketmagpie.notes import checked_text
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips, proxy_path
from pocketmagpie.render import planned_sizes
from pocketmagpie.scan import File
from pocketmagpie.song import FARTHEST_HIT_OF_A_BEAT
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    fingerprint,
    frame_at,
    locked,
)
from pocketmagpie.windows import Joined, plan, shot_frames, used_versions, window_frames

SPREAD_FRAMES = 3
DRAWN_FRAMES = 4
MOST_LANDINGS = 12
UNSEEN_IN_A_PICTURE = (
    *("why", "slot", "pinned", "then"),
    *("sound", "clean", "low_cut", "voices"),
)

type Kind = Literal["cut", "transition", "drawn", "inset", "collage", "start", "end"]


class Verdict(State):
    good: bool
    seen: str
    actor: str
    at: AwareDatetime


class Verdicts(State):
    verdicts: dict[str, Verdict] = Field(default_factory=dict)
    shown: list[str] = Field(default_factory=list)


class Vetting(State):
    places: int
    not_vetted: int
    bad: int


class Place(NamedTuple):
    id: str
    kind: Kind
    at: Seconds
    shots: list[int]
    what: str
    frames: list[int]
    span: range
    removable: tuple[Literal["effects", "insets"], int] | None = None
    format: str = ""
    off_by: Seconds | None = None
    off_hit: Seconds | None = None


class Vetted(NamedTuple):
    place: Place
    fingerprint: str
    verdict: Verdict | None


class Reel(NamedTuple):
    folder: Folder
    cut: Revision
    format: str
    fps: float
    files: dict[str, File]
    borders: list[int]
    windows: dict[int, Joined]
    cuts: list[CutOnBeat]

    @property
    def total(self) -> int:
        return self.borders[-1]

    def window_range(self, border: int) -> range:
        first = self.borders[border + 1] - self.windows[border].before
        return range(first, first + self.windows[border].frames)

    def shown(self, start: Seconds, end: Seconds) -> range:
        return effects.frames_between(start, min(end, self.total / self.fps), self.fps)

    @property
    def dip_out_frames(self) -> int:
        then = self.cut.clips[-1].then
        if then.transition != "dip" or then.length is None:
            return 0
        last_shot = self.total - self.borders[-2]
        return min(window_frames(then.length, self.fps), last_shot)

    def shot_numbers(self, span: range) -> list[int]:
        return [
            number + 1
            for number in range(len(self.cut.clips))
            if _overlap(range(self.borders[number], self.borders[number + 1]), span)
        ]


def _formats_that_look_different(folder: Folder, cut: Revision) -> list[str]:
    styles = presets(folder).formats
    cells = [cell for each in cut.collages for cell in each.cells]
    framed: list[Clip | Inset | Cell] = [*cut.clips, *cut.insets, *cells]
    by_picture: dict[str, str] = {}
    for size in planned_sizes(folder, final=False):
        across, down = styles[size.format].shape()
        crops = [
            crop.model_dump(mode="json") if crop else None
            for crop in (each.crops.get(size.format) for each in framed)
        ]
        picture = fingerprint([round(across / down, 3), size.mode, crops])
        by_picture.setdefault(picture, size.format)
    return list(by_picture.values())


def read_reel(folder: Folder, cut: Revision, name: str) -> Reel:
    fps = presets(folder).formats[name].fps
    files = {file.id: file for file in clips(folder)}
    counts, borders = shot_frames(cut.clips, fps)
    lengths = {id: file.video.duration for id, file in files.items() if file.video}
    windows, _ = plan(cut.clips, counts, fps, lengths)
    cuts = cuts_of(folder, cut, fps)
    return Reel(folder, cut, name, fps, files, borders, windows, cuts)


def _overlap(one: range, other: range) -> bool:
    return max(one.start, other.start) < min(one.stop, other.stop)


def _spread(first: int, last: int, count: int) -> list[int]:
    return sorted({int(frame) for frame in np.linspace(first, last, count).round()})


def _borders(reel: Reel) -> list[Place]:
    found = []
    for border, clip in enumerate(reel.cut.clips[:-1]):
        number, frame = border + 1, reel.borders[border + 1]
        shots = [number, number + 1]
        if border not in reel.windows:
            what = f"cut from shot {number} to shot {number + 1}"
            on_beat = reel.cuts[border] if reel.cuts else None
            found.append(
                Place(
                    f"c{number}",
                    "cut",
                    frame / reel.fps,
                    shots,
                    what,
                    [frame - 1, frame],
                    range(frame - 1, frame + 1),
                    off_by=on_beat.off_by if on_beat else None,
                    off_hit=on_beat.off_hit if on_beat else None,
                )
            )
            continue
        window = reel.window_range(border)
        along = _spread(0, len(window) - 1, SPREAD_FRAMES + 2)[1:-1]
        inside = [window.start + step for step in along]
        frames = [max(window.start - 1, 0), *inside, min(window.stop, reel.total - 1)]
        what = f"{clip.then.transition} of {len(window)} frames"
        found.append(
            Place(
                f"t{number}",
                "transition",
                window.start / reel.fps,
                shots,
                what,
                sorted(set(frames)),
                range(frames[0], frames[-1] + 1),
            )
        )
    return found


def limits_of(use: Use) -> list[str]:
    return [name for name in ("object", "mask") if use.settings.get(name)]


def _over_the_whole_picture(use: Use) -> bool:
    return not limits_of(use) and not effects.find(use.effect).extra.get("draws")


def _place_over(
    reel: Reel,
    id: str,
    kind: Kind,
    on: tuple[Seconds, Seconds],
    what: str,
    removable: tuple[Literal["effects", "insets"], int],
) -> list[Place]:
    span = reel.shown(*on)
    if not span:
        return []
    frames = _spread(span.start, span.stop - 1, DRAWN_FRAMES)
    at, shots = span.start / reel.fps, reel.shot_numbers(span)
    return [Place(id, kind, at, shots, what, frames, span, removable)]


def _drawn(reel: Reel) -> Iterator[Place]:
    found = presets(reel.folder)
    for number, use in enumerate(reel.cut.effects):
        if magpie.left_out(use, found):
            continue
        if not _over_the_whole_picture(use):
            limits = limits_of(use)
            limited = f" with {' and '.join(limits)}" if limits else ""
            what = f"effect {use.effect}{limited}"
            yield from _place_over(
                reel,
                f"e{number + 1}",
                "drawn",
                (use.from_, use.to),
                what,
                ("effects", number),
            )


def _insets(reel: Reel) -> Iterator[Place]:
    for number, inset in enumerate(reel.cut.insets):
        matte = f" with a {inset.matte.matte} matte" if inset.matte else ""
        if inset.within:
            matte += f" within a {inset.within.matte} matte"
        yield from _place_over(
            reel,
            f"i{number + 1}",
            "inset",
            (inset.from_, inset.to),
            f"inset {inset.shot}{matte}",
            ("insets", number),
        )


def _landings(reel: Reel, shown: Collage, span: range) -> list[int]:
    landed = sorted(
        {
            frame
            for cell in shown.cells
            if (frame := frame_at(cell.lands, reel.fps)) in span
        }
    )
    if len(landed) <= MOST_LANDINGS:
        return landed or [span.start]
    return [landed[n] for n in _spread(0, len(landed) - 1, MOST_LANDINGS)]


def _collages(reel: Reel) -> Iterator[Place]:
    for number, shown in enumerate(reel.cut.collages, 1):
        if span := reel.shown(shown.from_, shown.to):
            yield Place(
                f"g{number}",
                "collage",
                span.start / reel.fps,
                reel.shot_numbers(span),
                f"collage of {len(shown.cells)} cells",
                _landings(reel, shown, span),
                span,
            )


def _ends(reel: Reel) -> tuple[Place, Place]:
    last = reel.total - 1
    dip = reel.dip_out_frames
    frames = _spread(max(last - dip, 0), last, SPREAD_FRAMES + 2) if dip else [last]
    start = Place("start", "start", 0, [1], "first frame", [0], range(1))
    end = Place(
        "end",
        "end",
        last / reel.fps,
        [len(reel.cut.clips)],
        "dip out at the end" if dip else "last frame",
        frames,
        range(frames[0], reel.total),
    )
    return start, end


def places_in(reel: Reel) -> list[Place]:
    start, end = _ends(reel)
    between = [*_borders(reel), *_drawn(reel), *_insets(reel), *_collages(reel)]
    return sorted([start, *between, end], key=lambda place: place.at)


def _from_anchor(value: Any, anchor: int, fps: float) -> Any:
    if isinstance(value, list):
        return [_from_anchor(each, anchor, fps) for each in value]
    if not isinstance(value, dict):
        return value
    moved = {}
    for name, each in value.items():
        if name in ("at", "from", "to", "lands", "until") and isinstance(
            each, int | float
        ):
            moved[name] = round(each * fps - anchor, 1)
        else:
            moved[name] = _from_anchor(each, anchor, fps)
    return moved


def _shown_shot(clip: Clip) -> dict[str, Any]:
    found = clip.model_dump(mode="json")
    for name in UNSEEN_IN_A_PICTURE:
        found.pop(name, None)
    return found


def _runs_past_the_stills(on: range, place: Place) -> bool:
    first, last = place.frames[0], place.frames[-1]
    return (on.start < first or on.start == 0) and on.stop > last


def fingerprint_of(reel: Reel, place: Place) -> str:
    folder, cut, fps = reel.folder, reel.cut, reel.fps
    anchor, span = place.span.start, place.span
    found = presets(folder)
    joined = {
        border: window
        for border in reel.windows
        if _overlap(window := reel.window_range(border), span)
    }
    sides = {border + side for border in joined for side in (1, 2)}
    numbers = sorted(sides.union(reel.shot_numbers(span)))
    shown = [cut.clips[number - 1] for number in numbers]
    joins = [(window, cut.clips[border]) for border, window in joined.items()]
    dip = reel.dip_out_frames
    if dip and _overlap(range(reel.total - dip, reel.total), span):
        joins.append((range(reel.total, reel.total), cut.clips[-1]))

    def on_screen[Placed: (Use, Inset, Collage)](uses: list[Placed]) -> list[Placed]:
        return [
            each for each in uses if _overlap(reel.shown(each.from_, each.to), span)
        ]

    def measured(each: Use | Inset | Collage) -> Any:
        return _from_anchor(each.model_dump(mode="json", by_alias=True), anchor, fps)

    def measured_effect(use: Use) -> Any:
        found = measured(use)
        traits = effects.find(use.effect).extra
        if traits.get("by_reel_frame"):
            return found | {"reel_frame": anchor}
        on = reel.shown(use.from_, use.to)
        if (
            _over_the_whole_picture(use)
            and not traits.get("over_its_span")
            and _runs_past_the_stills(on, place)
        ):
            del found["from"], found["to"]
        return found

    uses = on_screen(magpie.shown_uses(cut.effects, found))
    insets = on_screen(cut.insets)
    collages = on_screen(cut.collages)
    cells = [cell for each in collages for cell in each.cells]
    drawn: list[Clip | Inset] = [*shown, *insets]
    moved = [move for each in drawn for move in each.moves]
    zoned = [zone for each in drawn for zone in each.zones]
    filmed: list[Clip | Inset | Cell] = [*drawn, *cells]
    removed = None
    if place.removable:
        kind, number = place.removable
        removed = measured(getattr(cut, kind)[number])
    with_settings = [*(use.settings for use in uses)]
    with_settings += [clip.then.settings for _, clip in joins]
    cut_out = (
        any(zone.object for zone in zoned)
        or any(each.get("object") for each in with_settings)
        or any(reads_cut_outs(each) for each in collages)
    )
    slid = None
    if place.off_by is not None:
        hit = place.off_hit
        near = None
        if hit is not None and abs(hit) <= FARTHEST_HIT_OF_A_BEAT:
            near = round(hit * fps)
        slid = [round(place.off_by * fps), near]
    return fingerprint(
        {
            "kind": place.kind,
            "frames": [frame - anchor for frame in place.frames],
            "format": [reel.format, found.formats[reel.format].model_dump(mode="json")],
            "draft": found.draft.model_dump(),
            "settings": cut.settings.model_dump(
                mode="json", include={"look", "grade", "framing"}
            ),
            "off_the_beat": slid,
            "shots": [
                [reel.borders[number - 1] - anchor, _shown_shot(clip)]
                for number, clip in zip(numbers, shown, strict=True)
            ],
            "joins": [
                [window.start - anchor, len(window), clip.then.model_dump(mode="json")]
                for window, clip in joins
            ],
            "effects": [measured_effect(each) for each in uses],
            "insets": [measured(each) for each in insets],
            "collages": [measured(each) for each in collages],
            "removed": removed,
            "versions": {
                **effects.used_hashes(uses),
                **effects.used_inputs(folder, uses),
                **used_versions([clip for _, clip in joins]),
                **moves.used_versions(moved),
                **mattes.used_versions(matte_names(insets)),
                **mattes.used_inputs(folder, matte_names(insets)),
                **({"collage": collage.VERSION} if collages else {}),
                **(
                    {"zones": [zones.ZONES_VERSION, shape_follow.FOLLOW_VERSION]}
                    if zoned
                    else {}
                ),
                **({"cutouts": cutout_inputs(folder)} if cut_out else {}),
            },
            "proxies": [
                proxy_path(folder, reel.files[each.file]).name
                for each in filmed
                if each.file in reel.files
            ],
        }
    )


def _saved_path(folder: Folder) -> Path:
    return folder.state / "vet-verdicts.json"


def _saved(folder: Folder) -> Verdicts:
    path = _saved_path(folder)
    return Verdicts.load(path) if path.exists() else Verdicts()


def vetted(folder: Folder) -> list[Vetted]:
    cut = load_revision(folder)
    formats = _formats_that_look_different(folder, cut)
    saved = _saved(folder).verdicts
    found = []
    for name in formats:
        reel = read_reel(folder, cut, name)
        for place in places_in(reel):
            made = fingerprint_of(reel, place)
            id = f"{place.id}@{name}" if len(formats) > 1 else place.id
            named = place._replace(id=id, format=name)
            found.append(Vetted(named, made, saved.get(made)))
    return sorted(found, key=lambda each: each.place.at)


def vetting(folder: Folder) -> Vetting:
    verdicts = [each.verdict for each in vetted(folder)]
    return Vetting(
        places=len(verdicts),
        not_vetted=verdicts.count(None),
        bad=sum(1 for each in verdicts if each and not each.good),
    )


def vetting_if_readable(folder: Folder) -> Vetting | None:
    try:
        return vetting(folder)
    except (UserError, OSError, ValidationError):
        return None


@contextmanager
def _saving(folder: Folder) -> Iterator[Verdicts]:
    with locked(folder.state / "stamps/vet-verdicts.lock"):
        saved = _saved(folder)
        yield saved
        saved.save(_saved_path(folder))


def note_shown(folder: Folder, fingerprints: list[str]) -> None:
    with _saving(folder) as saved:
        saved.shown = list(dict.fromkeys([*saved.shown, *fingerprints]))


def set_verdicts(folder: Folder, ids: list[str], good: bool, seen: str) -> Verdict:
    here = {each.place.id: each.fingerprint for each in vetted(folder)}
    if not ids or (unknown := [id for id in ids if id not in here]):
        named = ", ".join(unknown) if ids else "no id"
        raise UserError(
            f"Not in the current edit: {named}. Fix: give ids that pmag vet --all lists."
        )
    seen_before = _saved(folder).shown
    if changed := [id for id in ids if here[id] not in seen_before]:
        verb = "has" if len(changed) == 1 else "have"
        raise UserError(
            f"{', '.join(changed)} {verb} changed since you looked. Fix: pmag vet"
        )
    made = Verdict(
        good=good,
        seen=checked_text(seen, TEXT_LENGTH, "What is seen", minimum=1),
        actor=actor(),
        at=datetime.now().astimezone(),
    )
    with _saving(folder) as saved:
        saved.verdicts.update({here[id]: made for id in ids})
    return made
