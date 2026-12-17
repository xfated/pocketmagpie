"""Small changes to the cut. Each one makes a new revision, or moves between them."""

import json
import re
from collections.abc import Callable
from itertools import accumulate, pairwise
from pathlib import Path
from statistics import median
from typing import Any

from pydantic import Field, ValidationError, field_validator

from pocketmagpie import effects
from pocketmagpie.analyse import load_shots
from pocketmagpie.assemble import (
    LETTERS,
    SHORTEST,
    TOLERANCE,
    Clip,
    Head,
    Revision,
    add_revision,
    assemble_step,
    centre,
    last_revision,
    load_revision,
    move_head,
    note_edit,
    output_fps,
    revision_numbers,
    revision_path,
    same_cut,
    slowest,
)
from pocketmagpie.colour import look_path
from pocketmagpie.framing import Crop
from pocketmagpie.outings import Outing, change_settings, outing_folder, outing_settings
from pocketmagpie.pipeline import set_settings
from pocketmagpie.presets import check_formats, presets
from pocketmagpie.proxies import clips as videos
from pocketmagpie.scan import library
from pocketmagpie.song import (
    Beats,
    Song,
    Time,
    analyse_song,
    load_song,
    song_step,
)
from pocketmagpie.state import Folder, State, UserError, locked


class Part(State):
    """A shot of an edit that is given in full. See `build`."""

    clip: str  # Such as c014.
    in_: float = Field(alias="in", ge=0, strict=True)  # Seconds in the clip.
    until: Time  # Where the shot ends in the reel.
    speed: float = Field(default=1, gt=0, strict=True)
    why: str = ""
    crops: dict[str, Crop] = Field(default_factory=dict)


class Added(State):
    """An effect of an edit that is given in full."""

    effect: str
    from_: Time | None = Field(default=None, alias="from")  # Or the reel's start.
    to: Time | None = None  # Or its end.
    settings: dict[str, Any] = Field(default_factory=dict)

    @field_validator("effect")
    @classmethod
    def _known(cls, name: str) -> str:
        try:
            effects.find(name)
        except UserError as error:
            raise ValueError(str(error)) from None
        return name


class Plan(State):
    """What `build` takes. Without clips or effects, the current ones stay."""

    song_start: float | None = Field(default=None, ge=0, strict=True)  # Or as is.
    # Each is a `Part` or an `Added`, checked on its own so that all wrong ones are named.
    clips: list[Any] | None = Field(default=None, min_length=1)
    effects: list[Any] | None = None


class Built(State):
    alternative: str
    revision: int | None  # None for a dry run.
    clips: int
    length: float
    effects: int
    cuts: list[float]  # Seconds in the reel.
    bars: list[int]  # The beat numbers where the reel's bars start.


def show(folder: Folder, outing: Outing) -> dict[str, Any]:
    """The current edit, as `build` takes it."""
    cut = load_revision(folder, outing)
    names = {file.id: file.clip for file in library(folder).files}
    start = cut.settings.song.start
    fps = presets(folder).defaults.fps
    beats = Beats.of(load_song(folder, outing), start, fps)
    parts, total = [], 0.0
    for clip in cut.clips:
        if clip.file not in names:
            raise UserError(
                f"The file of clip {clip.slot} is gone. Fix: pmag assemble {outing.id}"
            )
        total += clip.length
        parts.append(
            Part.model_validate(
                {
                    "clip": names[clip.file],
                    "in": clip.in_,
                    "until": round(total, 6),
                    "speed": clip.speed,
                    "why": clip.why,
                    "crops": clip.crops,
                }
            )
        )
    given = [part.model_dump(exclude_defaults=True, context=beats) for part in parts]
    added = []
    for use in cut.effects:
        if round(use.from_ * fps) >= round(total * fps):  # Not shown, as when rendered.
            continue
        defaults = effects.find(use.effect).settings.model_validate(use.settings)
        facts: dict[str, Any] = {"effect": use.effect}
        if use.from_:
            facts["from"] = use.from_
        facts["to"] = min(use.to, round(total, 6))  # A trim can leave it past the end.
        facts["settings"] = defaults.model_dump(mode="json", exclude_defaults=True)
        added.append(
            Added.model_validate(facts).model_dump(exclude_defaults=True, context=beats)
        )
    return Plan(song_start=start, clips=given, effects=added or None).model_dump(
        exclude_none=True
    )


def build(folder: Folder, outing: Outing, text: str, dry_run: bool) -> Built:
    """Make exactly this edit, as a new revision with every clip pinned."""
    step = assemble_step(folder, outing)
    with locked(step.lock):
        if song_step(folder, outing).status(needs={}).status != "ready":
            analyse_song(folder, outing)
        song, fps = load_song(folder, outing), presets(folder).defaults.fps
        settings = outing_settings(folder, outing)
        plan, beats = _plan(text, settings.song.start, song, fps)
        start = settings.song.start if plan.song_start is None else plan.song_start
        old = last_revision(folder, outing)
        problems: list[str] = []
        if plan.clips is not None:
            clips, cuts = _clips(folder, outing, plan, beats, problems)
        elif old:
            clips = old.clips
            cuts = [round(t, 6) for t in accumulate(clip.length for clip in clips)]
        else:
            raise UserError("There is no edit yet. Fix: give the clips too")
        length = cuts[-1] if cuts else 0
        # With a wrong shot the reel's end isn't known, so effects are not held to it.
        end = length if not problems else 86400  # The most that a time can be.
        added = None if plan.effects is None else _effects(plan, end, beats, problems)
        if problems:
            raise UserError("; ".join(problems))
        if length < 1:
            raise UserError("The reel would be shorter than a second.")
        if _outlasts_song(folder, outing, clips, start):
            raise UserError(
                f"The reel is {length:.2f} s from {start:g} s, but the song ends at "
                f"{song.duration:.2f} s. Fix: make it shorter, or start earlier"
            )
        counted = Beats.counted(song, start)
        bars = [
            number
            for number, beat in enumerate(counted)
            if beat in song.downbeats and beat - start < length
        ]
        built = Built(
            alternative=old.alternative if old else "a",
            revision=None,
            clips=len(clips),
            length=length,
            effects=len(added if added is not None else old.effects if old else []),
            cuts=cuts,
            bars=bars,
        )
        if dry_run:
            return built
        changes: dict[str, Any] = {"song": {"start": start}}
        if plan.clips is not None:
            changes["length"] = length
        change_settings(folder, outing, changes)

        def work() -> tuple[Revision, list[Path]]:
            new = add_revision(folder, outing, old, "build", clips, effects=added)
            head = step.stamps.parent / "edits/head.json"
            return new, [head, revision_path(folder, outing, new)]

        try:
            new = step.run(work)
        except BaseException:  # If the cut fails, the old settings stay.
            settings.save(outing_folder(folder, outing) / "outing.json")
            raise
        update = {"alternative": new.alternative, "revision": new.revision}
        return built.model_copy(update=update)


def _plan(text: str, start: float, song: Song, fps: float) -> tuple[Plan, Beats]:
    try:
        given = json.loads(text)
        first = given.get("song_start")
        if isinstance(first, (int, float)):
            start = first
        return Plan.model_validate(given), Beats.of(song, start, fps)
    except ValidationError as error:
        raise UserError("; ".join(_wrong(error, []))) from None
    except (ValueError, AttributeError):
        raise UserError(
            "The edit isn't JSON that build can read. Fix: see pmag build <outing>"
        ) from None


def _wrong(error: ValidationError, place: list[Any]) -> list[str]:
    """One line for each problem, such as `Shot 2: until: ...`."""
    found = []
    for each in error.errors():
        where = ": ".join(map(str, [*place, *each["loc"]]))
        found.append(f"{where}: {each['msg'].removeprefix('Value error, ')}")
    return found


def _effects(
    plan: Plan, length: float, beats: Beats, problems: list[str]
) -> list[effects.Use]:
    """The effects of this plan, as they are saved. All problems at once."""
    found = []
    for number, given in enumerate(plan.effects or [], 1):
        label = f"effect {number}"
        place = [label]
        try:
            each = Added.model_validate(given, context=beats)
            place.append(each.effect)
            settings = effects.check(each.effect, each.settings)
        except ValidationError as error:
            problems += _wrong(error, place)
            continue
        # Whole frames, as the cuts are.
        first = 0 if each.from_ is None else round(each.from_ * beats.fps)
        last = round((length if each.to is None else each.to) * beats.fps)
        if not 0 <= first < last:
            problems.append(f"{label}: {each.effect}: to must be after from")
        elif last > round(length * beats.fps):
            problems.append(f"{label}: {each.effect}: the reel ends at {length:.2f} s")
        else:
            times = {
                "from": round(first / beats.fps, 6),
                "to": round(last / beats.fps, 6),
            }
            found.append(effects.Use(effect=each.effect, settings=settings, **times))
    return found


def _clips(
    folder: Folder, outing: Outing, plan: Plan, beats: Beats, problems: list[str]
) -> tuple[list[Clip], list[float]]:
    """The clips of this plan, with every cut on a frame. All problems at once."""
    fps = beats.fps
    files = {file.clip: file for file in videos(folder, outing)}
    lengths = load_shots(folder, outing).lengths
    output = output_fps(folder, outing_settings(folder, outing))
    formats = presets(folder)
    clips: list[Clip] = []
    cuts: list[float] = []
    last = 0.0
    for number, each in enumerate(plan.clips or [], 1):
        label = f"Shot {number}"
        try:
            part = Part.model_validate(each, context=beats)
        except ValidationError as error:
            problems += _wrong(error, [label])
            continue
        cut = round(round(part.until * fps) / fps, 6)
        length = cut - last
        file = files.get(part.clip)
        unknown = [name for name in part.crops if name not in formats.formats]
        if not file or not file.video:
            names = ", ".join(map(str, files))
            problems.append(f"{label}: {part.clip} isn't one of {names}")
        elif unknown:
            problems.append(f"{label}: there is no format {unknown[0]!r}")
        elif length < 1 / fps - 1e-6:
            problems.append(f"{label}: until must be after {last:.2f} s")
        else:
            end = lengths[file.id]
            out = round(part.in_ + length * part.speed, 6)
            limit = slowest(file.video, output)
            if part.speed < limit / TOLERANCE:
                problems.append(
                    f"{label}: the slowest speed of {part.clip} is {limit:.3g}"
                )
            elif out > end + 1e-4:
                most = int((last + max(0, end - part.in_) / part.speed) * fps) / fps
                problems.append(
                    f"{label}: {part.clip} ends at {end:.2f} s, so until can be at most "
                    f"{most:.2f}"
                )
            else:
                times: dict[str, Any] = {"in": part.in_, "out": min(out, end)}
                clips.append(
                    Clip(
                        slot=number,
                        shot=part.clip,
                        file=file.id,
                        **times,
                        speed=part.speed,
                        why=part.why,
                        pinned=True,
                        crops=part.crops,
                    )
                )
        cuts.append(cut)
        last = max(last, cut)
    return clips, cuts


def _edit(
    folder: Folder,
    outing: Outing,
    command: str,
    change: Callable[[list[Clip]], list[Clip]],
) -> Revision:
    with locked(assemble_step(folder, outing).lock):
        old = load_revision(folder, outing)
        if not same_cut(old.settings, outing_settings(folder, outing)):
            raise UserError(
                "Settings that need other clips changed since this cut. "
                f"Fix: pmag assemble {outing.id}"
            )
        return add_revision(folder, outing, old, command, change([*old.clips]))


def _clip(clips: list[Clip], number: int) -> Clip:
    if not 1 <= number <= len(clips):
        raise UserError(f"There is no clip {number}. Choose from: 1 to {len(clips)}")
    return clips[number - 1]


def swap(folder: Folder, outing: Outing, number: int, shot: str) -> Revision:
    """Show another shot for as long as this one."""

    def change(clips: list[Clip]) -> list[Clip]:
        old, found = _clip(clips, number), load_shots(folder, outing)
        here = {file.id for file in videos(folder, outing)}
        shots = [each for each in found.shots if each.file in here]
        new = next((each for each in shots if each.id == shot), None)
        if not new:
            raise UserError(f"There is no shot {shot!r}. Fix: pmag shots {outing.id}")
        length = old.length
        room = found.lengths[new.file] - length
        if room < 0:
            raise UserError(
                f"{shot} is from a clip that is shorter than {length:.2f} s. Fix: trim "
                f"clip {number} first, or choose another shot"
            )
        start = round(centre(new, length, room), 6)
        facts = {
            "shot": new.id,
            "file": new.file,
            "in_": start,
            "pinned": True,
            "speed": 1,
            "crops": {},
        }
        facts |= {"out": round(start + length, 6), "why": "your choice"}
        clips[number - 1] = old.model_copy(update=facts)
        return clips

    return _edit(folder, outing, f"edit swap {number} {shot}", change)


def move(folder: Folder, outing: Outing, number: int, to: int) -> Revision:
    """Put a clip at another place. It keeps its length."""

    def change(clips: list[Clip]) -> list[Clip]:
        _clip(clips, to)
        clips.remove(clip := _clip(clips, number))
        clips.insert(to - 1, clip)
        return clips

    return _edit(folder, outing, f"edit move {number} --to {to}", change)


def trim(
    folder: Folder, outing: Outing, number: int, start: str | None, end: str | None
) -> Revision:
    """Move the start and the end of a clip. The later clips move along."""
    song, fps = load_song(folder, outing), presets(folder).defaults.fps

    def seconds(amount: str) -> float:
        """In the reel, where a slow clip shows less of its footage."""
        match = re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?)(s|beats?)?", amount)
        if not match:
            raise UserError(f"{amount!r} is not a time. Fix: write +0.5 or -1beat")
        if match[2] in (None, "s"):
            return float(match[1])
        if len(song.beats) < 2:
            raise UserError("The song has only one beat. Fix: use seconds, like +0.5s")
        return float(match[1]) * median(b - a for a, b in pairwise(song.beats))

    def change(clips: list[Clip]) -> list[Clip]:
        old = _clip(clips, number)
        in_ = old.in_ + (seconds(start) if start else 0) * old.speed
        out = old.out + (seconds(end) if end else 0) * old.speed
        # A whole number of frames, so that the other cuts stay on frames.
        length = round((out - in_) / old.speed * fps) / fps
        if end:
            out = in_ + length * old.speed
        else:
            in_ = out - length * old.speed
        limit = load_shots(folder, outing).lengths.get(old.file, 0)
        if in_ < -1e-6 or out > limit + 1e-6 or length < SHORTEST:
            raise UserError(
                f"Clip {number} would be {in_:.2f}-{out:.2f} s of a file of "
                f"{limit:.2f} s. Fix: trim less"
            )
        new = {"in_": round(max(0, in_), 6), "out": round(out, 6), "pinned": True}
        clips[number - 1] = old.model_copy(update=new)
        first = outing_settings(folder, outing).song.start
        longer = length > old.length + 1e-3
        if longer and _outlasts_song(folder, outing, clips, first):
            raise UserError("The reel would be longer than the song. Fix: trim less")
        return clips

    options = [f" --in {start}" if start else "", f" --out {end}" if end else ""]
    return _edit(folder, outing, f"edit trim {number}{''.join(options)}", change)


def speed(folder: Folder, outing: Outing, number: int, value: float) -> Revision:
    """Play a clip slower or faster around the same moment. It keeps its length in the
    reel, so it shows less or more of its footage."""

    def change(clips: list[Clip]) -> list[Clip]:
        old = _clip(clips, number)
        files = {file.id: file.video for file in videos(folder, outing)}
        if not (video := files.get(old.file)):
            raise UserError(
                f"The file of clip {number} is gone. Fix: pmag assemble {outing.id}"
            )
        fps = output_fps(folder, outing_settings(folder, outing))
        limit = slowest(video, fps)
        if not value >= limit / TOLERANCE:
            raise UserError(
                f"Clip {number} has {video.fps:.4g} pictures per second, so its slowest "
                f"speed is {limit:.3g} in a reel with {fps:g}. Fix: choose {limit:.3g} "
                "or more"
            )
        shown = old.length * value
        end = load_shots(folder, outing).lengths[old.file]
        if shown > end + 1e-4:  # The times of a slow clip were rounded.
            raise UserError(
                f"Clip {number} would need {shown:.2f} s of footage, which its file "
                "doesn't have. Fix: choose a lower speed, or trim it first"
            )
        start = round(max(0, min((old.in_ + old.out - shown) / 2, end - shown)), 6)
        out = round(min(start + shown, end), 6)
        new = {"in_": start, "out": out, "speed": value}
        clips[number - 1] = old.model_copy(update={**new, "pinned": True})
        return clips

    return _edit(folder, outing, f"edit speed {number} {value:g}", change)


def crop(
    folder: Folder,
    outing: Outing,
    number: int,
    format: str,
    x: float | None,
    y: float | None,
    zoom: float | None,
) -> Revision:
    """Choose the middle and the zoom of a clip's picture in one format. With none of
    them, it is automatic again."""
    check_formats(presets(folder), [format])
    given = {"x": x, "y": y, "zoom": zoom}
    new = {name: value for name, value in given.items() if value is not None}

    def change(clips: list[Clip]) -> list[Clip]:
        old = _clip(clips, number)
        crops = {**old.crops}
        crop = crops.pop(format, Crop())
        if new:
            crops[format] = crop.model_copy(update=new)
        clips[number - 1] = old.model_copy(update={"crops": crops, "pinned": True})
        return clips

    options = "".join(f" --{name} {value:g}" for name, value in new.items())
    command = f"edit crop {number} --format {format}{options}"
    return _edit(folder, outing, command, change)


def _outlasts_song(
    folder: Folder, outing: Outing, clips: list[Clip], start: float
) -> bool:
    total = sum(clip.length for clip in clips)
    frame = 1 / presets(folder).defaults.fps
    return start + total > load_song(folder, outing).duration + frame


def pin(folder: Folder, outing: Outing, number: int, pinned: bool = True) -> Revision:
    """Keep a clip when the reel is cut again, or let it go."""

    def change(clips: list[Clip]) -> list[Clip]:
        new = _clip(clips, number).model_copy(update={"pinned": pinned})
        clips[number - 1] = new
        return clips

    command = f"edit {'pin' if pinned else 'unpin'} {number}"
    return _edit(folder, outing, command, change)


def pace(folder: Folder, outing: Outing, band: str, value: str) -> Revision:
    """Cut more or less often in one energy band."""
    changes = {"pacing": {band: value}}
    return _set(folder, outing, changes, f'edit pace {band} "{value}"')


def with_hero(
    folder: Folder, outing: Outing, shot: str, at: str | None
) -> dict[str, list[str]]:
    """The setting with this hero first, so that it gets the place it asks for."""
    heroes = outing_settings(folder, outing).hero_shots
    others = [hero for hero in heroes if hero.partition("@")[0] != shot]
    return {"hero_shots": [f"{shot}@{at}" if at else shot, *others]}


def hero(folder: Folder, outing: Outing, shot: str, at: str | None) -> Revision:
    """Show this shot at a strong moment of the song, and cut the reel again."""
    command = f"edit hero {shot}" + (f" --at {at}" if at else "")
    return _set(folder, outing, with_hero(folder, outing, shot, at), command)


def look(
    folder: Folder, outing: Outing, preset: str | None, strength: float | None
) -> Revision:
    """Change the colours. The clips stay the same."""
    if preset:
        look_path(preset)
    command = f"edit look {preset or 'null'}"
    changes: dict[str, Any] = {"preset": preset}
    if strength is not None:
        changes["strength"] = strength
        command += f" --strength {strength:g}"
    return _set(folder, outing, {"look": changes}, command)


def _set(
    folder: Folder, outing: Outing, changes: dict[str, Any], command: str
) -> Revision:
    old = load_revision(folder, outing)
    return set_settings(folder, outing, changes, command)[1] or old


def undo(folder: Folder, outing: Outing) -> Revision:
    return _go(folder, outing, "edit undo", lambda here: here.parent)


def redo(folder: Folder, outing: Outing) -> Revision:
    def after(here: Revision) -> int | None:
        numbers = revision_numbers(folder, outing, here.alternative)
        later = [
            load_revision(
                folder, outing, Head(alternative=here.alternative, revision=number)
            )
            for number in numbers
            if number > here.revision
        ]
        # The last one, because a command after an undo starts a new branch.
        return max(
            (new.revision for new in later if new.parent == here.revision), default=None
        )

    return _go(folder, outing, "edit redo", after)


def pick(folder: Folder, outing: Outing, alternative: str) -> Revision:
    """Go to the newest revision of another alternative."""

    def newest(here: Revision) -> int | None:
        if alternative == here.alternative:
            return here.revision
        numbers = revision_numbers(folder, outing, alternative)
        return max(numbers, default=None)

    return _go(folder, outing, f"edit pick {alternative}", newest, alternative)


def restore(
    folder: Folder, outing: Outing, revision: int, alternative: str | None = None
) -> Revision:
    """Go back to any revision. The ones after it are kept."""

    def known(here: Revision) -> int | None:
        place = alternative or here.alternative
        numbers = revision_numbers(folder, outing, place)
        return revision if revision in numbers else None

    command = f"edit restore {revision}"
    command += f" --alternative {alternative}" if alternative else ""
    return _go(folder, outing, command, known, alternative)


def _go(
    folder: Folder,
    outing: Outing,
    command: str,
    find: Callable[[Revision], int | None],
    alternative: str | None = None,
) -> Revision:
    if alternative and alternative not in LETTERS:
        raise UserError(
            f"There is no alternative {alternative!r}. Choose from: {', '.join(LETTERS)}"
        )
    with locked(assemble_step(folder, outing).lock):
        here = load_revision(folder, outing)
        number = find(here)
        if number is None:
            raise UserError(f"There is no revision to go to with {command}.")
        place = {"alternative": alternative or here.alternative, "revision": number}
        head = Head.model_validate(place)
        new = load_revision(folder, outing, head)
        if _outlasts_song(folder, outing, new.clips, new.settings.song.start):
            raise UserError(
                f"Revision {number} is longer than the song is now. Fix: add its song "
                f"again with: pmag song {outing.id} <file>"
            )
        note_edit(folder, outing, new, command)
        # A setting that is the same in both revisions may have been changed since.
        old, wanted = here.settings.model_dump(), new.settings.model_dump()
        change_settings(folder, outing, _different(old, wanted))
        move_head(folder, outing, new)
        return new


def _different(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    return {
        key: _different(old[key], new[key])
        if isinstance(new.get(key), dict)
        else new.get(key)  # None clears a rating that is only in the old one.
        for key in old | new
        if new.get(key) != old.get(key)
    }
