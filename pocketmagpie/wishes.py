from functools import lru_cache, partial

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


# The page asks every second, and finding the name hashes the whole song.
@lru_cache(maxsize=16)
def _name_of_song(folder: Folder, changed: tuple[int, ...]) -> str:
    source = load_source(folder)
    return source.kept if source else SONG_WITHOUT_A_NAME


def song_name(folder: Folder) -> str | None:
    song = song_path(folder)
    if not song.is_file():
        return None
    files = (song, song.with_suffix(".json"))
    changed = tuple(path.stat().st_mtime_ns for path in files if path.exists())
    return _name_of_song(folder, changed)


def shown_wishes(folder: Folder) -> Wishes:
    saved = brief(folder)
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
        song=song_name(folder),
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
