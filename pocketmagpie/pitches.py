import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal, TypedDict

from pydantic import AwareDatetime, Field, ValidationError

from pocketmagpie import effects, mattes, taste, techniques, transitions
from pocketmagpie.chat import share_sheet
from pocketmagpie.comments import sorted_since
from pocketmagpie.looks import checked
from pocketmagpie.moments import Footage, checked_since, footage
from pocketmagpie.notes import checked_text
from pocketmagpie.plans import require_plan
from pocketmagpie.presets import check_formats, presets
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import clips, left_out_problem
from pocketmagpie.sheets import MAX_STILLS, check_command, storyboard_sheet
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    clip_fix,
    folder_settings,
    locked,
)
from pocketmagpie.to_fix import DRAWN_OVER_A_CUT, ShotNumber, shots_in_long_runs

MAX_SHOTS = MAX_STILLS
LONGEST_TEXT = 600
LONGEST_LEFT_OUT = 1000
MAX_MOTIFS = 5


class StoryShot(State):
    clip: str = Field(
        pattern=r"^c\d+$", description="A clip of the folder, such as c012."
    )
    start: Seconds = Field(ge=0)
    end: Seconds = Field(gt=0)
    still: Seconds | None = Field(
        None, description="The moment to show. Left out: the middle."
    )
    see: str = Field(min_length=1, max_length=200)
    why: str = Field(min_length=1, max_length=200)
    link: str = Field(
        "",
        max_length=120,
        description="What ties this shot to the one before: the same subject, action, "
        "shape, direction, colour or sound. Needed on every shot but the first.",
    )
    text: str | None = Field(
        None, max_length=200, description="Words on screen, if any."
    )
    sound: str | None = Field(
        None,
        max_length=200,
        description="The clip's own sound this shot keeps, such as a train going past, "
        "and how it sits with the song. Left out: the shot is silent under the song.",
    )
    tools: list[str] = Field(
        [], description="Names from pmag effects and pmag transitions."
    )


class Motif(State):
    name: str = Field(
        min_length=1,
        max_length=60,
        description="For example: white flash on every chorus downbeat.",
    )
    tools: list[str] = Field(
        min_length=1,
        max_length=4,
        description="Names from pmag effects and pmag transitions.",
    )
    sound: str = Field(
        "",
        max_length=60,
        description="What sells it: a kind from pmag sounds make, or a sound's name.",
    )
    returns: str = Field(
        "", max_length=200, description="Where in the video it comes back."
    )
    technique: str | None = Field(
        None,
        exclude_if=lambda name: name is None,
        description="A saved technique it uses, from pmag technique list. Left out: none.",
    )
    budget: int | None = Field(
        None,
        ge=1,
        description="The most times it is used in the video. Left out: no limit.",
    )


class Need(State):
    what: str = Field(min_length=1, max_length=300)
    shots: list[int] = Field(
        [], description="The shots, from 1, that need it. Empty: the whole pitch."
    )


class PitchDraft(State):
    title: str = Field(min_length=1, max_length=80)
    idea: str = Field(min_length=1, max_length=LONGEST_TEXT)
    shape: str = Field(min_length=1, max_length=LONGEST_TEXT)
    length: Seconds = Field(gt=0)
    formats: list[str] = Field(min_length=1)
    song: str | None = Field(None, max_length=200, description="The part of the song.")
    look: str = Field("", max_length=300)
    from_reference: str = Field(
        "",
        max_length=300,
        description="Which parts follow the reference video: its pacing, "
        "structure, look, text or transitions.",
    )
    left_out: str = Field("", max_length=LONGEST_LEFT_OUT)
    unsure: str = Field("", max_length=LONGEST_TEXT)
    motifs: list[Motif] = Field(
        [],
        max_length=MAX_MOTIFS,
        description="The techniques that come back, with their sounds, so the edit feels "
        "like one piece.",
    )
    accent: str = Field(
        "", max_length=40, description="The accent colour of flashes and lines."
    )
    needs: list[Need] = Field([])
    mixes: list[int] = Field([], description="The pitches this one mixes.")
    plan: int | None = Field(
        None, description="The plan it carries out, from pmag plan save."
    )
    storyboard: list[StoryShot] = Field(min_length=1, max_length=MAX_SHOTS)


PitchState = Literal["open", "chosen", "sent_back", "revised"]


class Pitch(PitchDraft):
    id: int
    actor: str
    at: AwareDatetime
    state: PitchState = "open"
    answer: str | None = None
    revises: int | None = Field(
        None, description="The version of the pitch that this one replaces."
    )
    changes: str = Field(
        "", max_length=LONGEST_TEXT, description="What changed since that version."
    )


class Pitches(State):
    pitches: list[Pitch] = Field([])


def _path(folder: Folder) -> Path:
    return project_folder(folder) / "pitches/pitches.json"


def _sheet_path(folder: Folder, number: int) -> Path:
    return project_folder(folder) / f"pitches/pitch-{number}.jpg"


def pitches(folder: Folder) -> list[Pitch]:
    path = _path(folder)
    return Pitches.load(path).pitches if path.exists() else []


@contextmanager
def _changed(folder: Folder) -> Iterator[list[Pitch]]:
    with locked(project_folder(folder) / "stamps/pitches.lock"):
        kept = pitches(folder)
        yield kept
        Pitches(pitches=kept).save(_path(folder))


FIELDS = {
    name
    for model in (StoryShot, Motif, Need, PitchDraft)
    for name in model.model_fields
}


def _place(loc: tuple[int | str, ...]) -> str:
    named = [part for part in loc if isinstance(part, int) or str(part) in FIELDS]
    if len(named) < len(loc):
        return "an unknown key"
    return ".".join(map(str, loc)) or "the pitch"


def _parse(text: str) -> PitchDraft:
    try:
        return PitchDraft.model_validate_json(text)
    except ValidationError as error:
        first = error.errors()[0]
        if first["type"] == "extra_forbidden":
            raise UserError(
                "The pitch has an unknown key. Fix: pmag pitch add --help"
            ) from None
        raise UserError(
            f"The pitch is wrong at {_place(first['loc'])}: {first['msg']}. "
            "Fix: pmag pitch add --help"
        ) from None


def _words(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for each in value.values():
            yield from _words(each)
    elif isinstance(value, list):
        for each in value:
            yield from _words(each)


def _word_problems(draft: PitchDraft) -> Iterator[str]:
    for name, value in draft.model_dump().items():
        limit = LONGEST_LEFT_OUT if name == "left_out" else LONGEST_TEXT
        for text in filter(None, _words(value)):
            try:
                checked_text(text, limit, f"The {name} of a pitch")
            except UserError as error:
                yield str(error)


def _shot_problems(folder: Folder, draft: PitchDraft) -> Iterator[str]:
    files = {file.clip: file for file in clips(folder)}
    for number, shot in enumerate(draft.storyboard, 1):
        file = files.get(shot.clip)
        if problem := left_out_problem(folder, shot.clip):
            yield f"shot {number}: {problem}"
        elif file is None or not file.video:
            yield f"shot {number}: {shot.clip} isn't a clip. Fix: {clip_fix(files)}"
        elif not shot.start < shot.end <= file.video.duration:
            yield (
                f"shot {number}: it must run from before its end to at most "
                f"{file.video.duration:.2f} s, the length of {shot.clip}. Fix: change start or end"
            )
        elif shot.sound and file.kind == "photo":
            yield f"shot {number}: {shot.clip} is a photo, so it has no sound. Fix: leave out sound"
        elif shot.still is not None and not shot.start <= shot.still <= shot.end:
            yield f"shot {number}: the still must be within the shot. Fix: change still"
        elif not checked(folder, file.id, shot.start, shot.end):
            fix = check_command(
                shot.clip, shot.start, shot.end, folder_settings(folder).checks.gap
            )
            yield (
                f"shot {number}: {shot.clip} {shot.start:g}-{shot.end:g} s wasn't "
                f"checked on close stills. Fix: {fix}"
            )


def _link_problems(draft: PitchDraft) -> Iterator[str]:
    missing = [
        str(number)
        for number, shot in enumerate(draft.storyboard[1:], 2)
        if not shot.link.strip()
    ]
    if missing:
        those = f"shot {missing[0]} has"
        if len(missing) > 1:
            those = f"shots {', '.join(missing)} have"
        yield (
            f"{those} no link to the shot before. Fix: give each a link that says what "
            "ties it to the shot before, or change the order of the shots"
        )


def _named(tool: str) -> str:
    return f" {tool!r}" if re.fullmatch(r"[a-z_]+", tool) else ""


def _is_tool(name: str) -> bool:
    listed = effects.EFFECTS, transitions.TRANSITIONS, mattes.MATTES
    return any(name in each for each in listed)


def _tool_problems(draft: PitchDraft) -> Iterator[str]:
    for number, shot in enumerate(draft.storyboard, 1):
        for tool in shot.tools:
            if not _is_tool(tool):
                yield (
                    f"shot {number}: there is no tool{_named(tool)}. Fix: use one from "
                    "pmag effects or pmag transitions, and say what else is needed in needs"
                )


def _motif_problems(draft: PitchDraft) -> Iterator[str]:
    for number, motif in enumerate(draft.motifs, 1):
        for tool in motif.tools:
            if not _is_tool(tool):
                yield (
                    f"motif {number}: there is no tool{_named(tool)}. Fix: use one from "
                    "pmag effects or pmag transitions"
                )
        if motif.technique is not None and not techniques.exists(motif.technique):
            yield (
                f"motif {number}: there is no technique{_named(motif.technique)}. Fix: "
                "use one from pmag technique list"
            )


def _need_problems(draft: PitchDraft) -> Iterator[str]:
    for need in draft.needs:
        for number in need.shots:
            if not 1 <= number <= len(draft.storyboard):
                yield f"a need names shot {number}, and there are {len(draft.storyboard)}. Fix: change the shots of the need"


def _mix_problems(draft: PitchDraft, known: set[int]) -> Iterator[str]:
    for number in draft.mixes:
        if number not in known:
            yield f"there is no pitch {number} to mix. Fix: pmag pitch"


def _plan_problems(folder: Folder, draft: PitchDraft) -> Iterator[str]:
    if draft.plan is not None:
        try:
            require_plan(folder, draft.plan)
        except UserError as error:
            yield str(error)


def _problems(folder: Folder, draft: PitchDraft, known: set[int]) -> Iterator[str]:
    yield from _word_problems(draft)
    yield from _shot_problems(folder, draft)
    yield from _link_problems(draft)
    yield from _tool_problems(draft)
    yield from _motif_problems(draft)
    yield from _need_problems(draft)
    yield from _mix_problems(draft, known)
    yield from _plan_problems(folder, draft)


def _check(folder: Folder, draft: PitchDraft, known: set[int]) -> None:
    problems = list(_problems(folder, draft, known))
    if problems:
        raise UserError("; ".join(problems))
    check_formats(presets(folder), draft.formats)


def still_time(shot: StoryShot) -> Seconds:
    return (shot.start + shot.end) / 2 if shot.still is None else shot.still


def _captions(draft: PitchDraft) -> list[tuple[str, Seconds, str]]:
    return [
        (
            shot.clip,
            still_time(shot),
            f"{shot.clip} {shot.start:g}-{shot.end:g}s",
        )
        for shot in draft.storyboard
    ]


def pitch_footage(folder: Folder, draft: PitchDraft) -> Footage:
    files = {file.clip: file.id for file in clips(folder)}
    return footage(
        folder,
        [(files[shot.clip], shot.start, shot.end) for shot in draft.storyboard],
    )


def plain_runs(folder: Folder, draft: PitchDraft) -> list[list[ShotNumber]]:
    plain = [
        shot.clip != before.clip and not any(map(_leads_in, shot.tools))
        for before, shot in pairwise(draft.storyboard)
    ]
    return list(shots_in_long_runs(plain, folder_settings(folder).checks.plain_joins))


def _leads_in(tool: str) -> bool:
    return tool in DRAWN_OVER_A_CUT or (
        tool != "cut" and tool in transitions.TRANSITIONS
    )


def plain_run_line(shots: list[ShotNumber]) -> str:
    return (
        f"Shots {shots[0]} to {shots[-1]} are joined only by plain cuts. "
        "Let something lead from one to the next, or say why they stay."
    )


def add_pitch(
    folder: Folder, text: str, revising: int | None = None, changes: str = ""
) -> tuple[Pitch, Path]:
    draft = _parse(text)
    _check(folder, draft, {each.id for each in pitches(folder)})
    with _changed(folder) as kept:
        state: PitchState = "open"
        if revising is not None:
            old = _revisable(kept, revising)
            state, old.state = old.state, "revised"
        number = max((each.id for each in kept), default=0) + 1
        sheet = storyboard_sheet(folder, _captions(draft), _sheet_path(folder, number))
        made = Pitch(
            **draft.model_dump(),
            id=number,
            actor=actor(),
            at=datetime.now().astimezone(),
            state=state,
            revises=revising,
            changes=changes,
        )
        kept.append(made)
    return made, sheet


def _cleared(value: Any) -> bool:
    return value in (None, "", [])


def _laid_over(old: Pitch, text: str) -> tuple[str, list[str]]:
    try:
        given = json.loads(text)
    except ValueError:
        return text, []
    if not isinstance(given, dict):
        return text, []
    named = any(need.shots for need in old.needs)
    if named and "storyboard" in given and "needs" not in given:
        raise UserError(
            f"The needs of pitch {old.id} name shots of its old storyboard. Fix: give "
            "needs too, with the numbers of the new shots, or [] for none"
        )
    before = old.model_dump(mode="json", include=set(PitchDraft.model_fields))
    kept = [
        name
        for name, value in before.items()
        if name not in given and not _cleared(value)
    ]
    merged = {
        name: value
        for name, value in (before | given).items()
        if not (name in before and _cleared(value))
    }
    return json.dumps(merged), kept


def revise_pitch(
    folder: Folder, number: int, text: str, changes: str
) -> tuple[Pitch, Path, list[str]]:
    said = checked_text(changes, LONGEST_TEXT, "What changed", minimum=1)
    merged, kept = _laid_over(_revisable(pitches(folder), number), text)
    made, sheet = add_pitch(folder, merged, number, said)
    return made, sheet, kept


def _revisable(kept: list[Pitch], number: int) -> Pitch:
    found = _live(kept, number, "revise")
    if found.state == "sent_back":
        raise UserError(f"Pitch {number} was sent back. Fix: pmag pitch add a new one")
    return found


def _live(kept: list[Pitch], number: int, command: str) -> Pitch:
    found = _find(kept, number)
    if found.state == "revised":
        newest = newest_versions(kept)[number]
        raise UserError(
            f"Pitch {number} was revised as pitch {newest}. "
            f"Fix: pmag pitch {command} {newest}"
        )
    return found


def newest_versions(kept: list[Pitch]) -> dict[int | None, int | None]:
    revised_as = {each.revises: each.id for each in kept if each.revises is not None}
    newest: dict[int | None, int | None] = {}
    for each in kept:
        latest = each.id
        while latest in revised_as:
            latest = revised_as[latest]
        newest[each.id] = latest
    return newest


def earlier_versions(kept: list[Pitch], number: int) -> list[Pitch]:
    by_id = {each.id: each for each in kept}
    found: list[Pitch] = []
    previous = by_id[number].revises
    while previous is not None:
        found.insert(0, by_id[previous])
        previous = by_id[previous].revises
    return found


def _find(kept: list[Pitch], number: int) -> Pitch:
    for each in kept:
        if each.id == number:
            return each
    raise UserError(f"There is no pitch {number}. Fix: pmag pitch")


def show_pitch(folder: Folder, number: int) -> tuple[Pitch, Path]:
    found = _find(pitches(folder), number)
    return found, share_sheet(folder, _sheet_path(folder, number))


def choose_pitch(folder: Folder, number: int) -> Pitch:
    with _changed(folder) as kept:
        found = _live(kept, number, "choose")
        for each in kept:
            if each.state == "chosen":
                each.state = "open"
        found.state, found.answer = "chosen", None
    return found


def send_back(folder: Folder, number: int, why: str | None) -> Pitch:
    answer = (
        None if why is None else checked_text(why, LONGEST_TEXT, "An answer", minimum=1)
    )
    with _changed(folder) as kept:
        found = _live(kept, number, "back")
        found.state, found.answer = "sent_back", answer
    return found


class Behind(TypedDict):
    taste: list[str]
    comments: list[int]
    moments: list[str]


def behind(folder: Folder, each: Pitch) -> Behind | None:
    if each.state not in ("open", "chosen"):
        return None
    return {
        "taste": taste.changed_since(each.at),
        "comments": sorted_since(folder, each.at),
        "moments": checked_since(folder, each.at),
    }


def pitch_rows(folder: Folder, kept: list[Pitch]) -> dict[str, Any]:
    return {
        "pitches": [
            {
                "id": each.id,
                "title": each.title,
                "idea": each.idea,
                "length": each.length,
                "formats": each.formats,
                "state": each.state,
                "answer": each.answer,
                "shots": len(each.storyboard),
                "needs": len(each.needs),
                "mixes": each.mixes,
                "revises": each.revises,
                "changes": each.changes,
                "earlier": [old.id for old in earlier_versions(kept, each.id)],
                "behind": behind(folder, each),
            }
            for each in kept
            if each.state != "revised"
        ],
        "chosen": next((each.id for each in kept if each.state == "chosen"), None),
    }


def behind_words(found: Behind) -> str:
    counts = (
        (len(found["taste"]), "taste note"),
        (len(found["comments"]), "comment"),
        (len(found["moments"]), "moment"),
    )
    return ", ".join(
        f"{count} {noun}{'' if count == 1 else 's'}" for count, noun in counts if count
    )


def list_line(each: dict[str, Any]) -> str:
    notes = [each["state"].replace("_", " ")] if each["state"] != "open" else []
    if each["earlier"]:
        notes.append(f"v{len(each['earlier']) + 1}")
    label = f"{each['id']} ({', '.join(notes)})" if notes else str(each["id"])
    line = f"{label} {each['title']}, {each['length']:g} s, {each['shots']} shots"
    if each["behind"] and (words := behind_words(each["behind"])):
        line += f", behind: {words}"
    return line
