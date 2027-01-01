from datetime import datetime
from pathlib import Path
from typing import Any

from pocketmagpie import recipes, tags
from pocketmagpie.assemble import (
    AUTOMATIC_REASON,
    BY_HAND_COMMAND,
    BY_HAND_REASON,
    HISTORY,
    Edit,
    Head,
    Revision,
    last_revision,
    load_revision,
    used_parts,
)
from pocketmagpie.comments import Comment, comments
from pocketmagpie.layer_sentences import first_sentence
from pocketmagpie.machines import last_job
from pocketmagpie.notes import waiting_fields
from pocketmagpie.picks import SceneRow, clip_rows, pick_gaps, shows
from pocketmagpie.render import (
    Made,
    recipe_fingerprints,
    render_step,
    rendered,
    song_fingerprint,
)
from pocketmagpie.scan import library
from pocketmagpie.state import OWNER_ACTORS, Folder, Reading

NAME_CHARACTERS = 60

CutKey = tuple[str, int]

FIRST_REASONS = {"hero shot": "A hero shot.", "must be in the reel": "It must be in."}
QUALITY_WORDS = (
    (0.7, "Sharp and steady"),
    (0.5, "Fairly clear"),
    (0, "Not the sharpest"),
)
GOOD_FIT_PERCENT = 70
FITTING = {"high": "lively like", "mid": "in step with", "low": "calm like"}
NOT_FITTING = {
    "high": "calmer than",
    "mid": "at another pace than",
    "low": "livelier than",
}


def plain_why(why: str) -> str:
    if why == BY_HAND_REASON:
        return "You chose this moment."
    found = AUTOMATIC_REASON.fullmatch(why)
    if not found:
        return why
    quality = float(found["quality"])
    looks = next(words for least, words in QUALITY_WORDS if quality >= least)
    fits = FITTING if int(found["fit"]) >= GOOD_FIT_PERCENT else NOT_FITTING
    said = [
        FIRST_REASONS.get(found["first"]),
        found["stars"] and f"{found['stars']} of 5 stars.",
        f"{looks}, and {fits[found['band']]} this part of the song.",
        found["shots"] and f"One of {found['shots']} shots from this clip.",
        found["slow"] and "In slow motion.",
    ]
    return " ".join(filter(None, said))


def short_name(text: str) -> str:
    first = first_sentence(" ".join(text.split()))
    if len(first) <= NAME_CHARACTERS:
        return first
    return f"{first[:NAME_CHARACTERS].rsplit(' ', 1)[0]}…"


def _model_words(watched: list[dict[str, Any]]) -> str | None:
    return next(
        (words for part in watched if (words := part["notes"].get("action_arc"))), None
    )


def _words(clip: dict[str, Any], file_name: str) -> dict[str, Any]:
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
        "name": short_name(name) if name else file_name,
        "described_by": described[0],
        "description": described[1],
    }


def _scene_card(
    clip: dict[str, Any], file_name: str, scene: SceneRow
) -> dict[str, Any]:
    span = (scene.start, scene.end)
    in_scene = {
        name: [each for each in clip[name] if shows((each["start"], each["end"]), span)]
        for name in ("moments", "watched")
    }
    return {
        **scene.model_dump(mode="json"),
        **_words({**clip, **in_scene}, file_name),
        **in_scene,
    }


def scene_cards(
    folder: Folder, facts: list[dict[str, Any]], read: Reading
) -> list[dict[str, Any]]:
    rows = clip_rows(folder, read)
    files = {file.id: file for file in library(folder).files}
    days = sorted({at.date() for clip in facts if (at := files[clip["id"]].taken)})
    tagged = read(lambda: tags.tagged_clips(folder), [])
    found_tags = {each.clip: [tag.tag for tag in each.tags] for each in tagged}
    cards = []
    for clip in facts:
        file = files[clip["id"]]
        file_name = Path(file.path).name
        cards.append(
            {
                "id": clip["id"],
                "clip": clip["clip"],
                "kind": clip["kind"],
                "shape": clip["shape"],
                **_words(clip, file_name),
                "file": file_name,
                "taken": file.taken.isoformat() if file.taken else None,
                "length": clip["length"],
                "proxy": clip["proxy"],
                "left_out": clip["left_out"],
                "day": days.index(file.taken.date()) + 1 if file.taken else None,
                **rows[clip["id"]].pick.model_dump(mode="json", exclude={"clip"}),
                "split": rows[clip["id"]].split,
                "scenes": [
                    _scene_card(clip, file_name, scene)
                    for scene in rows[clip["id"]].scenes
                ],
                "tags": found_tags.get(clip["clip"], []),
                "moments": clip["moments"],
                "watched": clip["watched"],
                "watch_failed": clip["watch_failed"],
            }
        )
    return cards


def draft_numbers(folder: Folder, drafts: list[Made]) -> dict[CutKey, int]:
    made: dict[CutKey, datetime] = {}
    for line in Edit.load_lines(folder.artifacts / HISTORY):
        saved: CutKey = (line.alternative, line.revision)
        made[saved] = min(line.at, made.get(saved, line.at))
    rendered_first: dict[CutKey, datetime] = {}
    for video in drafts:
        head = (video.alternative, video.revision)
        rendered_first[head] = min(video.at, rendered_first.get(head, video.at))
    ordered = sorted(
        rendered_first, key=lambda head: made.get(head, rendered_first[head])
    )
    return {head: number for number, head in enumerate(ordered, 1)}


def made_by_hand(folder: Folder) -> set[CutKey]:
    return {
        (line.alternative, line.revision)
        for line in Edit.load_lines(folder.artifacts / HISTORY)
        if line.command == BY_HAND_COMMAND
    }


def revisions_with_the_same_places(folder: Folder, head: Head) -> list[int]:
    cut = load_revision(folder, head)
    found = [cut.revision]
    while cut.command == BY_HAND_COMMAND and cut.parent is not None:
        before = Head(alternative=cut.alternative, revision=cut.parent)
        cut = load_revision(folder, before)
        found.append(cut.revision)
    return found


def next_draft(folder: Folder, drafts: list[Made]) -> int:
    return len(draft_numbers(folder, drafts)) + 1


def draft_changes(
    numbers: dict[CutKey, int],
    head: CutKey,
    found: list[Comment],
    by_hand: set[CutKey],
) -> str | None:
    if head in by_hand:
        return "Your own changes"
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


def open_notes(found: list[Comment], head: CutKey | None = None) -> int:
    return sum(
        each.is_open and head in (None, (each.alternative, each.revision))
        for each in found
    )


def scene_summary(
    folder: Folder, drafts: list[Made], read: Reading, cards: list[dict[str, Any]]
) -> dict[str, Any]:
    cut = last_revision(folder)
    return {
        "waiting": sum(
            scene["changed"] is not None for card in cards for scene in card["scenes"]
        ),
        "next_draft": next_draft(folder, drafts),
        "has_cut": cut is not None,
        "edit": cut and _newest_edit(folder, cut, drafts),
        **waiting_changes(folder, cut, read),
    }


def waiting_changes(
    folder: Folder, cut: Revision | None, read: Reading
) -> dict[str, int]:
    gaps = read(lambda: pick_gaps(folder, used_parts(cut)), None) if cut else None
    new_song = read(lambda: _has_new_song(folder), False)
    reported_separately = {"song"} if new_song else set()
    return {
        "added": len(gaps.missing) if gaps else 0,
        "taken_out": len(gaps.taken_out + gaps.dont_use) if gaps else 0,
        "open_notes": read(lambda: open_notes(comments(folder)), 0),
        "new_song": new_song,
        "idea_changed": bool(set(waiting_fields(folder)) - reported_separately),
    }


def _newest_edit(folder: Folder, cut: Revision, drafts: list[Made]) -> dict[str, Any]:
    head = (cut.alternative, cut.revision)
    drawing = last_job(render_step(folder, final=False))
    is_being_drawn = drawing is not None and drawing.state == "running"
    return {
        "alternative": cut.alternative,
        "revision": cut.revision,
        "drawn": not is_being_drawn
        and any((each.alternative, each.revision) == head for each in drafts),
    }


def _has_new_song(folder: Folder) -> bool:
    for video in rendered(folder, None).values():
        made_from = recipe_fingerprints(folder, Path(video.name))
        if made_from is not None:
            return made_from.get(recipes.SONG_KEY) != song_fingerprint(folder)
    return False
