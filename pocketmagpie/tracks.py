import os
import shutil
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from pocketmagpie.assemble import HISTORY, last_revision
from pocketmagpie.notes import brief, checked_text
from pocketmagpie.project import project_folder, slug
from pocketmagpie.render import rendered
from pocketmagpie.song import load_source, song_path
from pocketmagpie.state import (
    FIRST_TRACK,
    FIRST_TRACK_NAME,
    SCRATCH_PREFIXES,
    Folder,
    Track,
    Tracks,
    UserError,
    actor,
    add_own_file,
    changed_tracks,
    locked,
    on_track,
    refuse_links,
    saved_tracks,
    tracks_path,
)

NAME_LENGTH = 40
ID_LENGTH = 30
COPIED_FILES = (
    "brief.json",
    "picks.json",
    *(
        f"project/{name}"
        for name in (
            "project.json",
            "beats.json",
            "waveform.json",
            "captions.json",
            HISTORY,
            "stamps/song.json",
            "stamps/assemble.json",
        )
    ),
)
COPIED_FOLDERS = (
    "project/audio",
    "project/plans",
    "project/pitches",
    "project/edits",
)


def _short(track: Track) -> dict[str, str]:
    return {"id": track.id, "name": track.name}


def _read[T](fact: Callable[[], T]) -> T | None:
    try:
        return fact()
    except (UserError, OSError, ValueError):
        return None


def _facts(root: Path, track_id: str) -> dict[str, Any]:
    folder = _read(lambda: Folder(root, track_id))
    if folder is None:
        return dict.fromkeys(("clips", "drafts", "song", "reference", "revision"))
    cut = _read(lambda: last_revision(folder))
    source = _read(lambda: load_source(folder) if song_path(folder).exists() else None)
    return {
        "clips": cut and len(cut.clips),
        "drafts": _read(
            lambda: sum(not video.final for video in rendered(folder, None).values())
        ),
        "song": source and source.kept,
        "reference": _read(lambda: brief(folder).reference or None),
        "revision": cut and cut.revision,
    }


def listing(root: Path) -> dict[str, Any]:
    kept = saved_tracks(Folder(root).root)
    mine = {}
    if actor() == "claude":
        yours = _read(lambda: on_track(root).track)
        mine = {track.id: {"yours": track.id == yours} for track in kept.open()}
    return {
        "tracks": [
            {
                **_short(track),
                "made": track.made and track.made.isoformat(),
                "current": track.id == kept.current,
                **mine.get(track.id, {}),
                **_facts(root, track.id),
            }
            for track in kept.open()
        ],
        "removed": [_short(track) for track in kept.tracks if track.removed],
    }


def header(folder: Folder) -> dict[str, Any]:
    kept = saved_tracks(folder.root)
    return _short(kept.named(folder.track)) | {"count": len(kept.open())}


def shown_tracks(folder: Folder) -> dict[str, Any]:
    kept = saved_tracks(folder.root)
    if len(kept.open()) < 2:
        return {"track": None}
    shown = {"track": _short(kept.named(folder.track))}
    if actor() == "claude" and folder.track != kept.current:
        shown["user_track"] = _short(kept.named(kept.current))
    return shown


def folder_line_end(folder: Folder) -> str:
    shown = shown_tracks(folder)
    if not shown["track"]:
        return ""
    looking = shown.get("user_track")
    elsewhere = f"; the user is looking at {looking['name']}" if looking else ""
    return f" (track: {shown['track']['name']}{elsewhere})"


def _found(candidates: Iterable[Track], asked: str) -> Track:
    candidates = list(candidates)
    wanted = asked.strip().casefold()
    by_id = [track for track in candidates if track.id == asked]
    by_name = [track for track in candidates if track.name.casefold() == wanted]
    as_shown = [track for track in by_name if track.name == asked]
    if len(as_shown) == 1:
        return as_shown[0]
    if by_id and by_name and by_id[0] not in by_name:
        raise UserError(
            f"{asked} is the name of one track and the id of another. "
            "Fix: write the name as pmag track shows it"
        )
    named = by_id or by_name
    if len(named) > 1:
        raise UserError(
            "More than one track had that name. Fix: give its id, from pmag track"
        )
    if not named:
        raise UserError("There is no such track. Fix: pmag track")
    return named[0]


def checked_track_name(name: str) -> str:
    return checked_text(name, NAME_LENGTH, "A track name", minimum=1)


def _words_taken(others: list[Track]) -> set[str]:
    return {word for each in others for word in (each.name.casefold(), each.id)}


def _checked_name(kept: Tracks, name: str, renamed: str | None = None) -> str:
    name = checked_track_name(name)
    others = [track for track in kept.open() if track.id != renamed]
    if name.casefold() in _words_taken(others):
        raise UserError("Another track has that name already. Fix: choose another name")
    return name


def _free_name(kept: Tracks, name: str) -> str:
    taken = _words_taken(kept.open())
    found, number = name, 1
    while found.casefold() in taken:
        number += 1
        ending = f" ({number})"
        found = name[: NAME_LENGTH - len(ending)] + ending
    return found


def _new_id(folder: Folder, kept: Tracks, name: str) -> str:
    base = slug(name, ID_LENGTH, "track")
    if f"{base}-".startswith(SCRATCH_PREFIXES):
        base = slug(f"track {name}", ID_LENGTH, "track")
    known = {track.id for track in kept.tracks}
    known |= {track.name.casefold() for track in kept.open()}
    found, number = base, 1
    while found in known or os.path.lexists(folder.state / "tracks" / found):
        number += 1
        found = f"{base}-{number}"
    return found


def _open_track(kept: Tracks, track_id: str, chat_running: bool) -> None:
    if actor() == "claude":
        if not os.environ.get("PMAG_TRACK"):
            kept.claude = track_id
    elif not chat_running:
        kept.claude = None
    elif track_id != kept.current:
        kept.claude = kept.claude_is_on()
    kept.current = track_id


def _who_stays_behind(kept: Tracks) -> str | None:
    if asked := os.environ.get("PMAG_TRACK"):
        if asked == kept.current:
            return None
        return "This conversation stays on its track. The user carries on in the page."
    claudes = kept.named(kept.claude_is_on())
    if actor() == "claude" or claudes.id == kept.current or claudes.removed:
        return None
    return f"Claude carries on in {claudes.name}."


def _answer(kept: Tracks, track: Track, note: str | None = None) -> dict[str, Any]:
    return {
        "track": _short(track),
        "current": _short(kept.named(kept.current)),
        "note": note,
    }


def _files_to_copy(source: Folder) -> list[Path]:
    found = [source.own / name for name in COPIED_FILES]
    for name in COPIED_FOLDERS:
        place = source.own / name
        if not place.is_symlink():
            found += sorted(place.rglob("*"))
    return [
        path
        for path in found
        if path.is_file() and not path.is_symlink() and not path.name.startswith(".")
    ]


def _copy_track(source: Folder, target: Folder) -> None:
    with locked(project_folder(source) / "stamps/edit.lock"):
        for path in _files_to_copy(source):
            refuse_links(path)
            add_own_file(path, target.own / path.relative_to(source.own))


def _make_copy(source: Folder, track_id: str) -> None:
    target = Folder(source.root, track_id)
    target.own.mkdir(parents=True)
    try:
        _copy_track(source, target)
    except BaseException:
        shutil.rmtree(target.own, ignore_errors=True)
        raise


def new_track(
    root: Path, name: str, *, copy: bool, chat_running: bool, stay: bool = False
) -> dict[str, Any]:
    folder = Folder(root)
    source = on_track(root) if copy else None
    with changed_tracks(folder.root) as kept:
        name = _checked_name(kept, name)
        made = Track(
            id=_new_id(folder, kept, name),
            name=name,
            made=datetime.now().astimezone(),
        )
        if source:
            _make_copy(source, made.id)
        kept.tracks.append(made)
        if not stay:
            _open_track(kept, made.id, chat_running)
    return _answer(kept, made, None if stay else _who_stays_behind(kept))


def switch_track(root: Path, asked: str, *, chat_running: bool) -> dict[str, Any]:
    with changed_tracks(Folder(root).root) as kept:
        track = _found(kept.open(), asked)
        _open_track(kept, track.id, chat_running)
    return _answer(kept, track, _who_stays_behind(kept))


def rename_track(root: Path, asked: str, name: str) -> dict[str, Any]:
    with changed_tracks(Folder(root).root) as kept:
        track = _found(kept.open(), asked)
        track.name = _checked_name(kept, name, renamed=track.id)
    return _answer(kept, track)


def remove_track(root: Path, asked: str, *, chat_running: bool) -> dict[str, Any]:
    with changed_tracks(Folder(root).root) as kept:
        track = _found(kept.open(), asked)
        if len(kept.open()) == 1:
            raise UserError("The last track stays. Fix: make another one first")
        user_took_it_from_claude = actor() != "claude" and chat_running
        if kept.claude_is_on() == track.id:
            kept.claude = track.id if user_took_it_from_claude else None
        track.removed = datetime.now().astimezone()
        if kept.current == track.id:
            kept.current = kept.open_ids()[-1]
    return _answer(kept, track)


def restore_track(root: Path, asked: str, name: str | None) -> dict[str, Any]:
    with changed_tracks(Folder(root).root) as kept:
        track = _found((each for each in kept.tracks if each.removed), asked)
        if track.id in {each.name.casefold() for each in kept.open()}:
            raise UserError(
                "Another track is called by this one's id. Fix: rename that one first"
            )
        try:
            track.name = _checked_name(kept, name or track.name, renamed=track.id)
        except UserError as error:
            if name:
                raise
            raise UserError(
                "Another track has that name now. Fix: pmag track restore <id> "
                "--as <name>"
            ) from error
        track.removed = None
    return _answer(kept, track)


def holds_work(folder: Folder) -> bool:
    if tracks_path(folder.root).exists():
        return True
    return any((folder.own / name).exists() for name in COPIED_FILES + COPIED_FOLDERS)


def adds_tracks(root: Path, theirs: Tracks) -> bool:
    if _tracks_only_in(theirs, saved_tracks(root)):
        return True
    first_renamed = theirs.named(FIRST_TRACK).name != FIRST_TRACK_NAME
    return first_renamed and not tracks_path(root).exists()


def _tracks_only_in(theirs: Tracks, mine: Tracks) -> list[Track]:
    known = {track.id for track in mine.tracks}
    return [track for track in theirs.tracks if track.id not in known]


def add_tracks(root: Path, theirs: Tracks) -> None:
    list_lost = not tracks_path(root).exists()
    with changed_tracks(root) as kept:
        if list_lost and FIRST_TRACK in theirs.open_ids():
            kept.named(FIRST_TRACK).name = theirs.named(FIRST_TRACK).name
        for track in _tracks_only_in(theirs, kept):
            track.name = _free_name(kept, track.name)
            kept.tracks.append(track)
