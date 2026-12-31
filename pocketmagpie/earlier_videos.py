from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie.chat import recent_folders
from pocketmagpie.comments import comments
from pocketmagpie.notes import brief
from pocketmagpie.state import (
    OWNER_ACTORS,
    Brief,
    Folder,
    UserError,
    saved_workflows,
)
from pocketmagpie.variants import variants

MOST_VIDEOS = 8
MOST_COMMENTS = 24
LONGEST_TEXT = 300
ASKED_FOR = ("occasion", "audience", "good_moments", "mood", "song", "avoid")
UNDATED = datetime.min.replace(tzinfo=UTC)


class Video(NamedTuple):
    at: datetime
    root: Path
    name: str
    brief: Brief
    comments: list[tuple[datetime, str, bool]]
    picked: list[dict[str, str]]


def _cut(text: str) -> str:
    return text[:LONGEST_TEXT]


def _filled(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if value}


def _asked_for(saved: Brief) -> dict[str, str]:
    return _filled({field: _cut(getattr(saved, field)) for field in ASKED_FOR})


def _video(folder: Folder, name: str) -> Video:
    saved = brief(folder)
    written = [each for each in comments(folder) if each.actor in OWNER_ACTORS]
    chosen = [each for each in variants(folder) if each.picked]
    stamps = [saved.at, *(each.at for each in written), *(each.at for each in chosen)]
    return Video(
        at=max((at for at in stamps if at), default=UNDATED),
        root=folder.root,
        name=name,
        brief=saved,
        comments=[(each.at, _cut(each.text), each.liked) for each in written],
        picked=[
            _filled(
                {
                    "differs": each.differs,
                    "picked": each.sides[each.picked - 1].does,
                    "why": _cut(each.why or ""),
                }
            )
            for each in chosen
            if each.picked
        ],
    )


def _every_video() -> tuple[list[Video], list[str]]:
    folders, gone = recent_folders()
    found, not_reached = [], [path.name for path in gone]
    for folder in folders:
        try:
            workflows = saved_workflows(folder.root).open()
        except (UserError, OSError):
            not_reached.append(folder.root.name)
            continue
        for workflow in workflows:
            try:
                found.append(_video(Folder(folder.root, workflow.id), workflow.name))
            except (UserError, OSError):
                not_reached.append(folder.root.name)
    return found, list(dict.fromkeys(not_reached))


def _without_copied_briefs(newest_first: list[Video]) -> list[Video]:
    seen: list[tuple[Path, dict[str, str]]] = []
    kept = []
    for video in newest_first:
        shown = (video.root, _asked_for(video.brief))
        if shown in seen:
            video = video._replace(brief=Brief())
        else:
            seen.append(shown)
        kept.append(video)
    return kept


def _has_words(video: Video) -> bool:
    return bool(_asked_for(video.brief) or video.comments or video.picked)


def _newest_comments(videos: list[Video]) -> list[list[dict[str, Any]]]:
    newest_first = sorted(
        (
            (at, place, text, loved)
            for place, video in enumerate(videos)
            for at, text, loved in video.comments
        ),
        key=lambda comment: comment[0],
        reverse=True,
    )
    kept: list[dict[str, dict[str, Any]]] = [{} for _ in videos]
    for _, place, text, loved in newest_first:
        if text not in kept[place] and sum(map(len, kept)) < MOST_COMMENTS:
            kept[place][text] = _filled({"text": text, "loved": loved})
    return [list(each.values()) for each in kept]


def in_their_words() -> dict[str, Any]:
    found, not_reached = _every_video()
    newest_first = sorted(found, key=lambda video: video.at, reverse=True)
    worded = filter(_has_words, _without_copied_briefs(newest_first))
    videos = list(worded)[:MOST_VIDEOS]
    rows = []
    for video, wrote in zip(videos, _newest_comments(videos), strict=True):
        said = _filled(
            {
                "asked_for": _asked_for(video.brief),
                "wrote_on_drafts": wrote,
                "picked": video.picked,
            }
        )
        if said:
            day = "" if video.at == UNDATED else video.at.astimezone().date()
            named = {"trip": video.root.name, "video": video.name, "day": str(day)}
            rows.append(_filled(named) | said)
    return {"videos": rows, "not_reached": not_reached}
