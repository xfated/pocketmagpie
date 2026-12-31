from functools import lru_cache, partial
from typing import NamedTuple

from pocketmagpie import songs
from pocketmagpie.cards import next_draft
from pocketmagpie.notes import (
    BriefValue,
    brief,
    change_brief,
    has_a_cut,
    has_a_plan_or_cut,
    shown_light,
    work_has_begun,
)
from pocketmagpie.pitches import pitches
from pocketmagpie.proxies import progress
from pocketmagpie.reference import followed_reference
from pocketmagpie.render import rendered
from pocketmagpie.song import load_source, song_path
from pocketmagpie.state import Brief, ColourChoice, Director, Folder, State

SONG_WITHOUT_A_NAME = "Your song"


class Wishes(State):
    mood: str
    director: Director
    length: str
    length_before: str
    colours: ColourChoice
    guiding_light: bool
    waiting: list[str]
    begun: bool
    has_cut: bool
    next_draft: int
    song: str | None
    inspo: str | None
    clips: int


class SongNames(NamedTuple):
    kept: str
    title: str | None


# The page asks every second, and finding the names hashes the whole song.
@lru_cache(maxsize=16)
def _names_of_song(folder: Folder, changed: tuple[int, ...]) -> SongNames:
    source = load_source(folder)
    placed = songs.placed(folder)
    return SongNames(
        kept=source.kept if source else SONG_WITHOUT_A_NAME,
        title=placed.record.title if placed else None,
    )


def song_names(folder: Folder) -> SongNames | None:
    song = song_path(folder)
    if not song.is_file():
        return None
    files = (song, song.with_suffix(".json"), songs.songs.folder)
    changed = tuple(path.stat().st_mtime_ns for path in files if path.exists())
    return _names_of_song(folder, changed)


def shown_wishes(folder: Folder) -> Wishes:
    saved = brief(folder)
    song = song_names(folder)
    drafts = [video for video in rendered(folder, None).values() if not video.final]
    return Wishes(
        mood=saved.mood,
        director=saved.director,
        length=saved.length,
        length_before=str(saved.waiting.get("length") or ""),
        colours=saved.colours,
        guiding_light=shown_light(folder, saved),
        waiting=list(saved.waiting),
        begun=work_has_begun(folder, saved),
        has_cut=has_a_cut(folder),
        next_draft=next_draft(folder, drafts),
        song=song and (song.title or song.kept),
        inspo=followed_reference(folder),
        clips=progress(folder).ready,
    )


def _first_draft_permission(folder: Folder, saved: Brief) -> dict[str, BriefValue]:
    if has_a_plan_or_cut(folder) or pitches(folder) or saved.paths > 1:
        return {}
    permitted: dict[str, BriefValue] = {
        "one_pass": True,
        "paths": 1,
        "guiding_light": shown_light(folder, saved),
        "director": saved.director,
    }
    unchanged = all(getattr(saved, name) == value for name, value in permitted.items())
    return {} if unchanged and "director" in saved.from_page else permitted


def permit_first_draft(folder: Folder) -> None:
    change_brief(folder, partial(_first_draft_permission, folder))
