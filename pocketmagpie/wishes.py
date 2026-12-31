from contextlib import suppress
from functools import lru_cache
from pathlib import Path

from pocketmagpie.cards import draft_numbers
from pocketmagpie.notes import (
    BriefValue,
    brief,
    has_a_cut,
    has_a_plan_or_cut,
    set_brief,
    shown_light,
    work_has_begun,
)
from pocketmagpie.pitches import pitches
from pocketmagpie.proxies import progress
from pocketmagpie.reference import (
    is_reference_name,
    newest_reference,
    references_folder,
)
from pocketmagpie.render import rendered
from pocketmagpie.song import load_source, song_path
from pocketmagpie.state import ColourChoice, Director, Folder, State, UserError

SONG_WITHOUT_A_NAME = "Your song"


class Wishes(State):
    mood: str
    director: Director
    length: str
    colours: ColourChoice
    guiding_light: bool
    waiting: list[str]
    begun: bool
    has_cut: bool
    next_draft: int
    song: str | None
    inspo: str | None
    clips: int


def added_reference_file(folder: Folder, name: str) -> Path:
    return references_folder(folder) / f"{name}.mp4"


def is_added(folder: Folder, name: str) -> bool:
    if not is_reference_name(name):
        return False
    path = added_reference_file(folder, name)
    inside = folder.root.resolve() / path.relative_to(folder.root)
    return path.is_file() and path.resolve() == inside


def followed_reference(folder: Folder) -> str | None:
    with suppress(UserError, OSError):
        named = brief(folder).reference
        if is_added(folder, named):
            return named
    return newest_reference(folder)


# The page asks every second, and finding the name hashes the whole song.
@lru_cache(maxsize=16)
def _name_of_song(folder: Folder, changed: tuple[int, ...]) -> str:
    source = load_source(folder)
    return source.kept if source else SONG_WITHOUT_A_NAME


def _song_name(folder: Folder) -> str | None:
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
        colours=saved.colours,
        guiding_light=shown_light(folder, saved),
        waiting=list(saved.waiting),
        begun=work_has_begun(folder, saved),
        has_cut=has_a_cut(folder),
        next_draft=len(draft_numbers(folder, drafts)) + 1,
        song=_song_name(folder),
        inspo=followed_reference(folder),
        clips=progress(folder).ready,
    )


def save_wishes(folder: Folder, changes: dict[str, BriefValue]) -> None:
    set_brief(folder, changes)


def permit_first_draft(folder: Folder) -> None:
    saved = brief(folder)
    if has_a_plan_or_cut(folder) or pitches(folder) or saved.paths > 1:
        return
    permitted: dict[str, BriefValue] = {
        "one_pass": True,
        "paths": 1,
        "guiding_light": shown_light(folder, saved),
        "director": saved.director,
    }
    unchanged = all(getattr(saved, name) == value for name, value in permitted.items())
    if not (unchanged and "director" in saved.from_page):
        set_brief(folder, permitted)
