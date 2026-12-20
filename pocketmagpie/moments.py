import re
from datetime import datetime
from typing import Any

from pocketmagpie.looks import CheckSpan, checked
from pocketmagpie.notes import brief, checked_text, clip_file
from pocketmagpie.proxies import clips
from pocketmagpie.scan import moving_video
from pocketmagpie.state import (
    Folder,
    Moment,
    Moments,
    Seconds,
    UserError,
    actor,
    locked,
)

MOMENT_LENGTH = 500
TAG_LENGTH = 40


def _moments(folder: Folder) -> Moments:
    path = folder.state / "moments.json"
    return Moments.load(path) if path.exists() else Moments()


def _tags(tags: str) -> list[str]:
    checked_text(tags, len(tags), "Tags")
    found = [tag.strip().lower() for tag in tags.split(",")]
    found = [checked_text(tag, TAG_LENGTH, "A tag", minimum=1) for tag in found if tag]
    if not found:
        raise UserError("A moment needs at least one tag.")
    return list(dict.fromkeys(found))


def _people(folder: Folder, people: str) -> list[str]:
    asked = [name.strip() for name in people.split(",") if name.strip()]
    if not asked:
        return []
    named = brief(folder).people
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


def add_moment(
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
    kept_tags = _tags(tags)
    kept_text = checked_text(text, MOMENT_LENGTH, "A moment", minimum=1)
    kept_people = _people(folder, people)
    with locked(folder.state / "stamps/moments.lock"):
        saved = _moments(folder)
        made = Moment(
            id=f"m{saved.next_number}",
            file=file.id,
            start=start,
            end=end,
            tags=kept_tags,
            people=kept_people,
            text=kept_text,
            actor=actor(),
            at=datetime.now().astimezone(),
        )
        saved.moments.append(made)
        saved.next_number += 1
        saved.save(folder.state / "moments.json")
    return made


def _number(moment: Moment) -> int:
    return int(moment.id[1:])


def _oldest_clip_first(folder: Folder, found: list[Moment]) -> list[Moment]:
    order = {file.id: number for number, file in enumerate(clips(folder))}
    return sorted(
        (moment for moment in found if moment.file in order),
        key=lambda m: (order[m.file], m.start, _number(m)),
    )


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


def _known(saved: Moments, ids: list[str]) -> None:
    known = {moment.id for moment in saved.moments}
    for id in ids:
        if id not in known:
            what = f"moment {id}" if re.fullmatch(r"m\d+", id) else "such moment"
            raise UserError(f"There is no {what}. Fix: pmag moments list")


def moments_to_check(folder: Folder, ids: list[str]) -> list[CheckSpan]:
    saved = _moments(folder)
    _known(saved, ids)
    names = {file.id: file.clip for file in clips(folder) if file.clip}
    wanted = [
        moment
        for moment in _oldest_clip_first(folder, saved.moments)
        if (
            moment.id in ids
            if ids
            else not checked(folder, moment.file, moment.start, moment.end)
        )
    ]
    return [CheckSpan(m.id, names[m.file], m.start, m.end) for m in wanted]


def remove_moments(folder: Folder, ids: list[str]) -> list[str]:
    with locked(folder.state / "stamps/moments.lock"):
        saved = _moments(folder)
        _known(saved, ids)
        saved.moments = [m for m in saved.moments if m.id not in ids]
        saved.save(folder.state / "moments.json")
    return list(dict.fromkeys(ids))


def moment_sources(folder: Folder) -> dict[str, tuple[str, Seconds]]:
    order = {file.id: file.clip for file in clips(folder) if file.clip}
    return {
        moment.id: (order[moment.file], moment.start)
        for moment in _moments(folder).moments
        if moment.file in order
    }
