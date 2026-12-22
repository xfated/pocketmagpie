from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple

import numpy as np
from pydantic import AwareDatetime, Field

from pocketmagpie import collage, effects, mattes, moves, shape_follow, zones
from pocketmagpie.assemble import Clip, Revision, load_revision
from pocketmagpie.collage import Cell, Collage
from pocketmagpie.cutout_checks import TEXT_LENGTH
from pocketmagpie.cutouts import cutout_inputs
from pocketmagpie.effects import Use
from pocketmagpie.insets import Inset, matte_names
from pocketmagpie.notes import checked_text
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips, proxy_path
from pocketmagpie.render import planned_sizes
from pocketmagpie.scan import File
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    fingerprint,
    locked,
)
from pocketmagpie.windows import Joined, plan, shot_frames, used_versions, window_frames

SPREAD_FRAMES = 3
MASKED_FRAMES = 4
UNSEEN_IN_A_PICTURE = ("why", "slot", "pinned", "then", "sound", "clean", "low_cut")

type Kind = Literal["cut", "transition", "masked", "start", "end"]


class Verdict(State):
    good: bool
    seen: str
    actor: str
    at: AwareDatetime


class Verdicts(State):
    verdicts: dict[str, Verdict] = Field(default_factory=dict)
    shown: list[str] = Field(default_factory=list)


class Place(NamedTuple):
    id: str
    kind: Kind
    at: Seconds
    shots: list[int]
    what: str
    frames: list[int]
    span: range
    removable: tuple[Literal["effects", "insets"], int] | None = None


class Vetted(NamedTuple):
    place: Place
    fingerprint: str
    verdict: Verdict | None


class _Reel(NamedTuple):
    folder: Folder
    cut: Revision
    format: str
    fps: float
    files: dict[str, File]
    borders: list[int]
    windows: dict[int, Joined]

    @property
    def total(self) -> int:
        return self.borders[-1]

    def window_range(self, border: int) -> range:
        first = self.borders[border + 1] - self.windows[border].before
        return range(first, first + self.windows[border].frames)

    def shown(self, start: Seconds, end: Seconds) -> range:
        return effects.frames_between(start, min(end, self.total / self.fps), self.fps)

    def shot_numbers(self, span: range) -> list[int]:
        return [
            number + 1
            for number in range(len(self.cut.clips))
            if _overlap(range(self.borders[number], self.borders[number + 1]), span)
        ]


def _reel(folder: Folder) -> _Reel:
    cut = load_revision(folder)
    name = planned_sizes(folder, final=False)[0].format
    fps = presets(folder).formats[name].fps
    files = {file.id: file for file in clips(folder)}
    counts, borders = shot_frames(cut.clips, fps)
    lengths = {id: file.video.duration for id, file in files.items() if file.video}
    windows, _ = plan(cut.clips, counts, fps, lengths)
    return _Reel(folder, cut, name, fps, files, borders, windows)


def _overlap(one: range, other: range) -> bool:
    return max(one.start, other.start) < min(one.stop, other.stop)


def _spread(first: int, last: int, count: int) -> list[int]:
    return sorted({int(frame) for frame in np.linspace(first, last, count).round()})


def _borders(reel: _Reel) -> list[Place]:
    found = []
    for border, clip in enumerate(reel.cut.clips[:-1]):
        number, frame = border + 1, reel.borders[border + 1]
        shots = [number, number + 1]
        if border not in reel.windows:
            what = f"cut from shot {number} to shot {number + 1}"
            found.append(
                Place(
                    f"c{number}",
                    "cut",
                    frame / reel.fps,
                    shots,
                    what,
                    [frame - 1, frame],
                    range(frame - 1, frame + 1),
                )
            )
            continue
        window = reel.window_range(border)
        inside = _spread(window.start, window.stop - 1, SPREAD_FRAMES + 2)[1:-1]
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


def _limits(use: Use) -> list[str]:
    return [name for name in ("object", "mask") if use.settings.get(name)]


def _over_the_whole_picture(use: Use) -> bool:
    return not _limits(use) and not effects.find(use.effect).extra.get("draws")


def _to_look_at(reel: _Reel) -> list[Place]:
    uses: list[tuple[Literal["effects", "insets"], int, Seconds, Seconds, str]] = []
    for number, use in enumerate(reel.cut.effects):
        if not _over_the_whole_picture(use):
            limits = _limits(use)
            limited = f" with {' and '.join(limits)}" if limits else ""
            what = f"effect {use.effect}{limited}"
            uses.append(("effects", number, use.from_, use.to, what))
    for number, inset in enumerate(reel.cut.insets):
        if inset.matte:
            what = f"inset {inset.shot} with a {inset.matte.matte} matte"
            uses.append(("insets", number, inset.from_, inset.to, what))
    found = []
    for kind, number, start, end, what in uses:
        if span := reel.shown(start, end):
            found.append(
                Place(
                    f"{kind[0]}{number + 1}",
                    "masked",
                    span.start / reel.fps,
                    reel.shot_numbers(span),
                    what,
                    _spread(span.start, span.stop - 1, MASKED_FRAMES),
                    span,
                    (kind, number),
                )
            )
    return found


def _dip_out_frames(reel: _Reel) -> int:
    then = reel.cut.clips[-1].then
    if then.transition != "dip" or then.length is None:
        return 0
    last_shot = reel.total - reel.borders[-2]
    return min(window_frames(then.length, reel.fps), last_shot)


def _ends(reel: _Reel) -> tuple[Place, Place]:
    last = reel.total - 1
    dip = _dip_out_frames(reel)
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


def _places(reel: _Reel) -> list[Place]:
    start, end = _ends(reel)
    return sorted(
        [start, *_borders(reel), *_to_look_at(reel), end], key=lambda place: place.at
    )


def _from_anchor(value: Any, anchor: int, fps: float) -> Any:
    if isinstance(value, list):
        return [_from_anchor(each, anchor, fps) for each in value]
    if not isinstance(value, dict):
        return value
    moved = {}
    for name, each in value.items():
        if name in ("at", "from", "to", "lands") and isinstance(each, int | float):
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


def _fingerprint(reel: _Reel, place: Place) -> str:
    folder, cut, fps = reel.folder, reel.cut, reel.fps
    anchor, span = place.span.start, place.span
    found = presets(folder)
    shown = [cut.clips[number - 1] for number in reel.shot_numbers(span)]
    joins = [
        (border, reel.window_range(border))
        for border in reel.windows
        if _overlap(reel.window_range(border), span)
    ]
    joined = [cut.clips[border] for border, _ in joins]
    if _dip_out_frames(reel) and _overlap(
        range(reel.total - _dip_out_frames(reel), reel.total), span
    ):
        joins.append((len(cut.clips) - 1, range(reel.total, reel.total)))
        joined.append(cut.clips[-1])

    def on_screen[Placed: (Use, Inset, Collage)](uses: list[Placed]) -> list[Placed]:
        return [
            each for each in uses if _overlap(reel.shown(each.from_, each.to), span)
        ]

    def measured(each: Use | Inset | Collage) -> Any:
        return _from_anchor(each.model_dump(mode="json", by_alias=True), anchor, fps)

    def measured_effect(use: Use) -> Any:
        found = measured(use)
        on = reel.shown(use.from_, use.to)
        if _over_the_whole_picture(use) and _runs_past_the_stills(on, place):
            del found["from"], found["to"]
        return found

    uses = on_screen(cut.effects)
    insets = on_screen(cut.insets)
    collages = on_screen(cut.collages)
    cells = [cell for each in collages for cell in each.cells]
    drawn: list[Clip | Inset] = [*shown, *insets]
    moved = [move for each in drawn for move in each.moves]
    zoned = [zone for clip in shown for zone in clip.zones]
    filmed: list[Clip | Inset | Cell] = [*drawn, *cells]
    removed = None
    if place.removable:
        kind, number = place.removable
        removed = measured(getattr(cut, kind)[number])
    cut_out = any(zone.object for zone in zoned) or any(
        use.settings.get("object") for use in uses
    )
    return fingerprint(
        {
            "kind": place.kind,
            "frames": [frame - anchor for frame in place.frames],
            "format": [reel.format, found.formats[reel.format].model_dump(mode="json")],
            "draft": found.draft.model_dump(),
            "settings": cut.settings.model_dump(
                mode="json", include={"look", "grade", "framing"}
            ),
            "shots": [
                [reel.borders[number - 1] - anchor, _shown_shot(cut.clips[number - 1])]
                for number in reel.shot_numbers(span)
            ],
            "joins": [
                [window.start - anchor, len(window), clip.then.model_dump(mode="json")]
                for (_, window), clip in zip(joins, joined, strict=True)
            ],
            "effects": [measured_effect(each) for each in uses],
            "insets": [measured(each) for each in insets],
            "collages": [measured(each) for each in collages],
            "removed": removed,
            "versions": {
                **effects.used_hashes(uses),
                **used_versions(joined),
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
    reel = _reel(folder)
    saved = _saved(folder).verdicts
    found = []
    for place in _places(reel):
        made = _fingerprint(reel, place)
        found.append(Vetted(place, made, saved.get(made)))
    return found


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
