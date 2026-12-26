import re
from collections.abc import Iterable, Mapping
from contextlib import suppress
from datetime import datetime
from typing import Any, NamedTuple

from pydantic import Field

from pocketmagpie.looks import checked, checker
from pocketmagpie.notes import brief, checked_text, clip_file
from pocketmagpie.proxies import clips, kept_clips
from pocketmagpie.scan import moving_video
from pocketmagpie.state import (
    Folder,
    Moment,
    Moments,
    Seconds,
    State,
    UserError,
    actor,
    locked,
    saved_workflows,
)

MOMENT_LENGTH = 500
TAG_LENGTH = 40


def _moments(folder: Folder) -> Moments:
    path = folder.state / "moments.json"
    return Moments.load(path) if path.exists() else Moments()


def saved_moments(folder: Folder) -> list[Moment]:
    return _moments(folder).moments


def checked_tags(tags: str) -> list[str]:
    checked_text(tags, len(tags), "Tags")
    found = [tag.strip().lower() for tag in tags.split(",")]
    found = [checked_text(tag, TAG_LENGTH, "A tag", minimum=1) for tag in found if tag]
    if not found:
        raise UserError("Give at least one tag.")
    return list(dict.fromkeys(found))


def _people(folder: Folder, people: str) -> list[str]:
    asked = [name.strip() for name in people.split(",") if name.strip()]
    if not asked:
        return []
    named = _named_in_any_brief(folder)
    if not named:
        raise UserError(
            "Name people only once the brief names them. "
            "Fix: save them with pmag brief set --person"
        )
    spelled = {name.casefold(): name for name in named}
    if any(name.casefold() not in spelled for name in asked):
        raise UserError(
            "That isn't one of the people in the brief. "
            f"Fix: use one of {', '.join(named)}"
        )
    return list(dict.fromkeys(spelled[name.casefold()] for name in asked))


def _named_in_any_brief(folder: Folder) -> list[str]:
    named = list(brief(folder).people)
    for workflow in saved_workflows(folder.root).open():
        if workflow.id != folder.workflow:
            with suppress(UserError, OSError):
                named += brief(Folder(folder.root, workflow.id)).people
    spelled: dict[str, str] = {}
    for name in named:
        spelled.setdefault(name.casefold(), name)
    return list(spelled.values())


class NewMoment(State):
    clip: str
    start: Seconds
    end: Seconds
    tags: str = Field(description="Comma-separated, such as laughing,toast.")
    text: str
    people: str = Field("", description="Comma-separated names from the brief.")


class NewMoments(State):
    moments: list[NewMoment]


class RefusedClip(State):
    clip: str
    why: str


class AddedMoments(NamedTuple):
    added: list[Moment]
    refused: list[RefusedClip]


def _checked_moment(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds,
    tags: str,
    people: str,
    text: str,
) -> Moment:
    file = clip_file(folder, clip)
    duration = moving_video(file).duration
    start, end = round(start, 3), round(end, 3)
    if not 0 <= start < end <= duration:
        raise UserError(
            f"A moment is between 0 and {duration:.2f} s, and starts before it ends. "
            "Fix: change --start and --end"
        )
    return Moment(
        id="",
        file=file.id,
        start=start,
        end=end,
        tags=checked_tags(tags),
        people=_people(folder, people),
        text=checked_text(text, MOMENT_LENGTH, "A moment", minimum=1),
        actor=actor(),
        at=datetime.now().astimezone(),
    )


def _numbered_and_saved(folder: Folder, moments: list[Moment]) -> list[Moment]:
    with locked(folder.state / "stamps/moments.lock"):
        saved = _moments(folder)
        numbered = [
            moment.model_copy(update={"id": f"m{number}"})
            for number, moment in enumerate(moments, saved.next_number)
        ]
        saved.moments += numbered
        saved.next_number += len(numbered)
        saved.save(folder.state / "moments.json")
    return numbered


def add_moment(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds,
    tags: str,
    people: str,
    text: str,
) -> Moment:
    checked_one = _checked_moment(folder, clip, start, end, tags, people, text)
    [made] = _numbered_and_saved(folder, [checked_one])
    return made


def add_moments(folder: Folder, new: list[NewMoment]) -> AddedMoments:
    checked_moments: list[Moment] = []
    refused: list[RefusedClip] = []
    for each in new:
        try:
            checked_moments.append(_checked_moment(folder, **each.model_dump()))
        except UserError as error:
            refused.append(RefusedClip(clip=each.clip, why=str(error)))
    if checked_moments:
        checked_moments = _numbered_and_saved(folder, checked_moments)
    return AddedMoments(checked_moments, refused)


def _number(moment: Moment) -> int:
    return int(moment.id[1:])


def moment_rows(
    folder: Folder, tags: list[str], names: list[str], people: list[str]
) -> list[dict[str, Any]]:
    order = {file.id: (number, file.clip) for number, file in enumerate(clips(folder))}
    wanted_tags = {tag.strip().lower() for tag in tags}
    wanted_people = {name.strip().casefold() for name in people}
    found = [
        moment
        for moment in _moments(folder).moments
        if moment.file in order
        and (not names or order[moment.file][1] in names)
        and (not wanted_tags or wanted_tags & set(moment.tags))
        and (not wanted_people or wanted_people & {p.casefold() for p in moment.people})
    ]
    found.sort(key=lambda m: (order[m.file][0], m.start, _number(m)))
    return [
        {
            "id": moment.id,
            "clip": order[moment.file][1],
            "start": moment.start,
            "end": moment.end,
            "tags": moment.tags,
            "people": moment.people,
            "text": moment.text,
            "checked": checked(folder, moment.file, moment.start, moment.end),
        }
        for moment in found
    ]


def checked_since(folder: Folder, when: datetime) -> list[str]:
    now, then = checker(folder), checker(folder, when)
    return [
        moment.id
        for moment in _moments(folder).moments
        if now(moment.file, moment.start, moment.end)
        and (moment.at > when or not then(moment.file, moment.start, moment.end))
    ]


def _known(saved: Moments, ids: list[str]) -> None:
    known = {moment.id for moment in saved.moments}
    for id in ids:
        if id not in known:
            what = f"moment {id}" if re.fullmatch(r"m\d+", id) else "such moment"
            raise UserError(f"There is no {what}. Fix: pmag moments list")


def require_moments(folder: Folder, ids: list[str]) -> None:
    _known(_moments(folder), ids)


def remove_moments(folder: Folder, ids: list[str]) -> list[str]:
    with locked(folder.state / "stamps/moments.lock"):
        saved = _moments(folder)
        _known(saved, ids)
        saved.moments = [m for m in saved.moments if m.id not in ids]
        saved.save(folder.state / "moments.json")
    return list(dict.fromkeys(ids))


def moment_sources(folder: Folder) -> dict[str, tuple[str, Seconds, Seconds]]:
    order = {file.id: file.clip for file in clips(folder) if file.clip}
    return {
        moment.id: (order[moment.file], moment.start, moment.end)
        for moment in _moments(folder).moments
        if moment.file in order
    }


class Action(NamedTuple):
    file: str
    start: Seconds
    end: Seconds
    what: str
    source: str
    sure: bool
    names_people: bool = False


def moment_actions(folder: Folder) -> list[Action]:
    return [
        Action(
            file=moment.file,
            start=moment.start,
            end=moment.end,
            what=moment.text,
            source=moment.id,
            sure=True,
            names_people=bool(moment.people),
        )
        for moment in _moments(folder).moments
    ]


class UnusedMoment(State):
    id: str
    clip: str
    start: Seconds
    end: Seconds
    text: str


class Footage(State):
    clips_used: int
    usable_clips: int
    unused_moments: list[UnusedMoment]


UsedSpan = tuple[str, Seconds, Seconds]


def _overlaps(span: UsedSpan, moment: Moment) -> bool:
    file, start, end = span
    if file != moment.file:
        return False
    if start == end:
        return moment.start <= start <= moment.end
    return max(start, moment.start) < min(end, moment.end)


def unused_footage(
    spans: Iterable[UsedSpan],
    usable: Mapping[str, str],
    checked_moments: Iterable[Moment],
) -> Footage:
    used = list(spans)
    return Footage(
        clips_used=len({file for file, _, _ in used if file in usable}),
        usable_clips=len(usable),
        unused_moments=[
            UnusedMoment(
                id=moment.id,
                clip=usable[moment.file],
                start=moment.start,
                end=moment.end,
                text=moment.text,
            )
            for moment in checked_moments
            if moment.file in usable
            and not any(_overlaps(span, moment) for span in used)
        ],
    )


def footage(folder: Folder, spans: Iterable[UsedSpan]) -> Footage:
    usable = {file.id: file.clip for file in kept_clips(folder) if file.clip}
    is_checked = checker(folder)
    checked_moments = [
        moment
        for moment in _moments(folder).moments
        if is_checked(moment.file, moment.start, moment.end)
    ]
    return unused_footage(spans, usable, sorted(checked_moments, key=_number))


def footage_line(found: Footage) -> str:
    unused = ", ".join(moment.id for moment in found.unused_moments) or "none"
    clips_used = f"Uses {found.clips_used} of {found.usable_clips} clips"
    return f"{clips_used}. Unused checked moments: {unused}"
