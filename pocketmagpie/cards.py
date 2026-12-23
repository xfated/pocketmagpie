import importlib
import re
from collections import Counter
from datetime import datetime
from types import ModuleType
from typing import Any

from pocketmagpie.assemble import HISTORY, Edit, last_revision
from pocketmagpie.comments import Comment, comments
from pocketmagpie.picks import pick_gaps, pick_rows, waiting_changes
from pocketmagpie.project import project_folder
from pocketmagpie.render import Made
from pocketmagpie.scan import library
from pocketmagpie.state import OWNER_ACTORS, Folder, UserError

NAME_CHARACTERS = 60
SENTENCE_END = re.compile(r"(?<![MSD]t\.)(?<![MD]r\.)(?<!Mrs\.)(?<!Ms\.)(?<=[.!?])\s")
TAGS_MODULE = "pocketmagpie.tags"

Head = tuple[str, int]


def _tags_module() -> ModuleType | None:
    try:
        return importlib.import_module(TAGS_MODULE)
    except ModuleNotFoundError as error:
        if error.name != TAGS_MODULE:
            raise
        return None


def saved_tags(folder: Folder) -> dict[str, list[str]]:
    module = _tags_module()
    if not module:
        return {}
    return {
        each.clip: [tag.tag for tag in each.tags]
        for each in module.tagged_clips(folder)
    }


def set_tag(folder: Folder, clip: str, tag: str, on: bool) -> None:
    module = _tags_module()
    if not module:
        raise UserError("This PocketMagpie can't change tags yet. Fix: update it")
    change = module.add_tags if on else module.remove_tags
    change(folder, [tag], [clip])


def short_name(text: str) -> str:
    first = SENTENCE_END.split(" ".join(text.split()), maxsplit=1)[0].rstrip(".!?")
    if len(first) <= NAME_CHARACTERS:
        return first
    return f"{first[:NAME_CHARACTERS].rsplit(' ', 1)[0]}…"


def _model_words(watched: list[dict[str, Any]]) -> str | None:
    return next(
        (words for part in watched if (words := part["notes"].get("action_arc"))), None
    )


def _words(clip: dict[str, Any]) -> dict[str, Any]:
    note = clip["note"]
    owner = note["text"] if note and note["actor"] in OWNER_ACTORS else None
    claude = note["text"] if note and not owner else None
    moment = next((each["text"] for each in clip["moments"]), None)
    model = _model_words(clip["watched"])
    described = next(
        (
            (who, text)
            for who, text in (("you", owner), ("claude", claude), ("model", model))
            if text
        ),
        (None, None),
    )
    name = owner or moment or claude or model
    return {
        "name": short_name(name) if name else clip["clip"],
        "described_by": described[0],
        "description": described[1],
    }


def _moment_tags(clip: dict[str, Any]) -> list[str]:
    found = Counter(tag for moment in clip["moments"] for tag in moment["tags"])
    return [tag for tag, _ in found.most_common()]


def scene_cards(folder: Folder, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = pick_rows(folder)
    taken = {file.id: file.taken for file in library(folder).files}
    days = sorted({at.date() for clip in facts if (at := taken[clip["id"]])})
    tags = saved_tags(folder) if _tags_module() else None
    cards = []
    for clip in facts:
        at = taken[clip["id"]]
        cards.append(
            {
                "id": clip["id"],
                "clip": clip["clip"],
                **_words(clip),
                "length": clip["length"],
                "proxy": clip["proxy"],
                "day": days.index(at.date()) + 1 if at else None,
                **rows[clip["id"]].model_dump(mode="json", exclude={"clip"}),
                "tags": _moment_tags(clip)
                if tags is None
                else tags.get(clip["clip"], []),
                "moments": clip["moments"],
                "watched": clip["watched"],
                "watch_failed": clip["watch_failed"],
            }
        )
    return cards


def draft_numbers(folder: Folder, drafts: list[Made]) -> dict[Head, int]:
    made: dict[Head, datetime] = {}
    for line in Edit.load_lines(project_folder(folder) / HISTORY):
        saved: Head = (line.alternative, line.revision)
        made[saved] = min(line.at, made.get(saved, line.at))
    rendered_first: dict[Head, datetime] = {}
    for video in drafts:
        head = (video.alternative, video.revision)
        rendered_first[head] = min(video.at, rendered_first.get(head, video.at))
    ordered = sorted(
        rendered_first, key=lambda head: made.get(head, rendered_first[head])
    )
    return {head: number for number, head in enumerate(ordered, 1)}


def draft_changes(
    numbers: dict[Head, int], head: Head, found: list[Comment]
) -> str | None:
    letter, revision = head
    before = max(
        (other for alt, other in numbers if alt == letter and other < revision),
        default=0,
    )
    notes = [
        each.done.note
        for each in found
        if each.done
        and each.done.alternative == letter
        and before < (each.done.revision or 0) <= revision
    ]
    return " ".join(dict.fromkeys(notes)) or None


def open_notes(found: list[Comment], head: Head | None = None) -> int:
    return sum(
        each.is_open and head in (None, (each.alternative, each.revision))
        for each in found
    )


def scene_summary(folder: Folder, drafts: list[Made]) -> dict[str, Any]:
    cut = last_revision(folder)
    gaps = pick_gaps(folder, cut) if cut else None
    return {
        "waiting": waiting_changes(folder),
        "added": len(gaps.missing) if gaps else 0,
        "taken_out": len(gaps.taken_out) if gaps else 0,
        "open_notes": open_notes(comments(folder)),
        "next_draft": len(draft_numbers(folder, drafts)) + 1,
        "has_cut": cut is not None,
    }
