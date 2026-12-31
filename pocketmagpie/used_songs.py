import re
import secrets
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple

from pydantic import AwareDatetime, Field

from pocketmagpie.assemble import Revision
from pocketmagpie.describe import Described
from pocketmagpie.keys import Key
from pocketmagpie.library import (
    Library,
    name_rule,
    plain_record,
    read_once_until_changed,
    record_file,
)
from pocketmagpie.notes import checked_text
from pocketmagpie.song import load_source, song_path
from pocketmagpie.song_cuts import Cut
from pocketmagpie.songs import (
    ASKED,
    MOST_SOURCE_BYTES,
    MOST_TITLE_LENGTH,
    KeptSong,
    Lyrics,
    describe_song,
    hash_sound,
    keep_flac,
    lyrics_after_cuts,
    original_songs,
    place_kept,
    placed,
    said_facts,
    songs,
    withdraw_clearance,
)
from pocketmagpie.sound.levels import SONG_LEVEL
from pocketmagpie.sound.tracks import probe_sound
from pocketmagpie.state import (
    VIDEO,
    Folder,
    Seconds,
    State,
    UserError,
    active_folder,
    add_own_file,
    ask_user_to,
    config,
    file_hash,
    fingerprint,
    locked,
    refuse_claude,
    refuse_devices,
    refuse_links,
    saved_workflows,
)
from pocketmagpie.tools import run_tool

USED_ID = re.compile("[0-9a-f]{16}")


class UsedIn(State):
    project: str
    workflow: str | None
    cut: str


class UsedSong(Described):
    title: str
    is_named_by_person: bool = False
    seconds: Seconds
    added: AwareDatetime
    sound_hash: str
    song_hash: str
    made_from: list[str]
    ideas: dict[str, UsedIn] = Field(default_factory=dict)
    deleted_in: list[str] = Field(default_factory=list)
    source: str = ""
    licence: str | None = None
    credit: str | None = None
    cleared: bool | None = None
    from_reference: str | None = None
    lyrics: Lyrics | None = None


class Idea(State):
    id: str


class Part(NamedTuple):
    start: Seconds
    seconds: Seconds


class SongOfPart(NamedTuple):
    song_hash: str
    made_from: list[str]
    name: str | None
    record: KeptSong | None


_load_shared_record = read_once_until_changed(UsedSong.load)


def _read_used(path: Path) -> UsedSong:
    # Only a plain sound and record are read, so a link can't show another file.
    record = None if path.is_symlink() else plain_record(path)
    if not record:
        raise UserError(f"{path.stem} has no record that can be read")
    refuse_devices(path)
    return _load_shared_record(record)


used_songs = Library(
    kind="saved song",
    folder_name="used_songs",
    suffixes={".flac"},
    stored_suffix=".flac",
    most_bytes=MOST_SOURCE_BYTES,
    name_rule=name_rule("0-9a-f"),
    name_help="digits or a to f",
    read_facts=_read_used,
)


def _sound(used_id: str) -> Path:
    return used_songs.folder / f"{used_id}.flac"


def _listed() -> dict[str, UsedSong]:
    return {
        used_id: record
        for used_id, _, record in used_songs.entries()
        if USED_ID.fullmatch(used_id) and record.ideas
    }


def _records() -> dict[str, UsedSong]:
    found = {}
    for path in sorted(used_songs.folder.glob("*.json")):
        if USED_ID.fullmatch(path.stem) and path.is_file() and not path.is_symlink():
            with suppress(UserError):
                found[path.stem] = _load_shared_record(path)
    return found


def _save(used_id: str, record: UsedSong) -> None:
    record.save(record_file(_sound(used_id)))


def _id_of(sound_hash: str) -> str:
    return sound_hash.removeprefix("sha256:")[:16]


def _with_idea(record: UsedSong, idea: str, used_in: UsedIn) -> UsedSong:
    return record.model_copy(update={"ideas": record.ideas | {idea: used_in}})


def _idea_file(folder: Folder) -> Path:
    return folder.artifacts / "used_song.json"


def _known_idea(folder: Folder) -> str | None:
    path = _idea_file(folder)
    return Idea.load(path).id if path.exists() else None


def _idea(folder: Folder) -> str:
    if known := _known_idea(folder):
        return known
    idea = secrets.token_hex(16)
    Idea(id=idea).save(_idea_file(folder))
    return idea


def _is_silent(level: float | list[Key]) -> bool:
    levels = [key.value for key in level] if isinstance(level, list) else [level]
    return all(each <= SONG_LEVEL.low for each in levels)


def _heard_part(folder: Folder, cut: Revision) -> Part | None:
    song = song_path(folder)
    refuse_links(song)
    if not song.is_file() or _is_silent(cut.mix.song_volume):
        return None
    start = cut.settings.song.start
    reel = sum(clip.length for clip in cut.clips) - cut.settings.song.delay
    length = float(probe_sound(song)["format"]["duration"])
    seconds = round(min(reel, length - start), 3)
    return Part(start, seconds) if seconds > 0 else None


_sound_of_the_song = read_once_until_changed(hash_sound)


def _song_of_part(folder: Folder) -> SongOfPart:
    if found := placed(folder):
        made_from = sorted(original_songs(found.record))
        return SongOfPart(found.record.sound_hash, made_from, found.name, found.record)
    sound = _sound_of_the_song(song_path(folder))
    source = load_source(folder)
    name = source.kept if source else None
    return SongOfPart(sound, [sound], name, None)


def _title(folder: Folder, song: SongOfPart) -> str:
    record = song.record
    of_a_video = record and Path(record.source).suffix.lower() in VIDEO
    if record and record.title:
        title = record.title
    elif song.name and not of_a_video:
        title = song.name.replace("_", " ")
    else:
        title = f"Song from {folder.root.name}"
    return title[:MOST_TITLE_LENGTH].strip()


def _words_of_part(record: KeptSong, part: Part) -> Lyrics | None:
    if not record.lyrics:
        return None
    end = part.start + part.seconds
    around = [
        Cut(start=0, end=part.start, reason=ASKED),
        Cut(start=end, end=max(end, record.length), reason=ASKED),
    ]
    return lyrics_after_cuts(record.lyrics, around)


def _facts_of_part(song: SongOfPart, part: Part) -> dict[str, Any]:
    record = song.record
    if not record:
        return {}
    return said_facts(record) | {
        "tags": record.tags,
        "description": record.description,
        "source": record.source,
        "from_reference": record.from_reference,
        "lyrics": _words_of_part(record, part),
    }


def _cut_out(song: Path, part: Part, flac: Path) -> None:
    # A song can come from a phone video whose tags say where it was filmed.
    run_tool(
        *("ffmpeg", "-ss", str(part.start), "-t", str(part.seconds), "-i", song),
        *("-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1"),
        *("-c:a", "flac"),
        output=flac,
        folder=flac.parent,
        timeout=60 + part.seconds,
    )


def _already_cut(idea: str, cut_print: str) -> str | None:
    for record in _listed().values():
        if idea in record.ideas and record.ideas[idea].cut == cut_print:
            return record.sound_hash
    return None


class Saving(NamedTuple):
    idea: str
    used_in: UsedIn
    part: Part
    song: SongOfPart
    title: str
    sound_hash: str
    flac: Path | None


def _is_its_whole_song(part: UsedSong) -> bool:
    return part.song_hash == part.sound_hash


def _new_record(
    saving: Saving, old: UsedSong | None, previous: UsedSong | None
) -> UsedSong:
    if old and old.ideas and not saving.song.record:
        record = old
    else:
        record = UsedSong(
            title=saving.title,
            seconds=saving.part.seconds,
            added=old.added if old and old.ideas else datetime.now().astimezone(),
            sound_hash=saving.sound_hash,
            song_hash=saving.song.song_hash,
            made_from=saving.song.made_from,
            ideas=old.ideas if old else {},
            deleted_in=old.deleted_in if old else [],
            **_facts_of_part(saving.song, saving.part),
        )
    changes: dict[str, Any] = {}
    if old and old.cleared is False:
        changes["cleared"] = False
    if named := next((r for r in (old, previous) if r and r.is_named_by_person), None):
        changes |= {"title": named.title, "is_named_by_person": True}
    return _with_idea(record.model_copy(update=changes), saving.idea, saving.used_in)


def _keep_part(saving: Saving, most: int) -> str | None:
    records = _records()
    listed = _listed()
    idea, song = saving.idea, saving.song
    whole_id = _id_of(song.song_hash)
    if (whole := records.get(whole_id)) and not _is_its_whole_song(whole):
        if whole_id in listed:
            _save(whole_id, _with_idea(whole, idea, saving.used_in))
            return whole_id
        if whole.deleted_in:
            return None
    if any(
        idea in r.deleted_in
        and (r.made_from == song.made_from or r.song_hash == song.song_hash)
        for r in records.values()
    ):
        return None
    used_id = _id_of(saving.sound_hash)
    own = [record for record in listed.values() if idea in record.ideas]
    if len(listed) >= most and not own and used_id not in listed:
        return None
    if not _sound(used_id).is_file():
        if not saving.flac:
            return None
        add_own_file(saving.flac, _sound(used_id))
    previous = next(
        (r for r in own if r.is_named_by_person and r.made_from == song.made_from), None
    )
    _save(used_id, _new_record(saving, records.get(used_id), previous))
    return used_id


def _leave_other_parts(idea: str, but: str | None) -> None:
    for used_id, record in _records().items():
        if used_id != but and idea in record.ideas:
            others = {key: each for key, each in record.ideas.items() if key != idea}
            _save(used_id, record.model_copy(update={"ideas": others}))


def _tidy() -> None:
    records = _records()
    names = {path.stem for path in used_songs.folder.glob("*.*")}
    for name in filter(USED_ID.fullmatch, names):
        record = records.get(name)
        file = record_file(_sound(name))
        unreadable = not record and (file.exists() or file.is_symlink())
        if unreadable or (record and record.ideas):
            continue
        _sound(name).unlink(missing_ok=True)
        if record and not record.deleted_in:
            file.unlink(missing_ok=True)


def _drop_part(folder: Folder) -> None:
    if (idea := _known_idea(folder)) and used_songs.folder.is_dir():
        with locked(used_songs.lock):
            _leave_other_parts(idea, None)
            _tidy()


def _used_in(folder: Folder, cut_print: str) -> UsedIn:
    kept = saved_workflows(folder.root)
    named = len(kept.open()) > 1
    return UsedIn(
        project=folder.root.name,
        workflow=kept.named(folder.workflow).name if named else None,
        cut=cut_print,
    )


def save_used_song(folder: Folder, cut: Revision) -> None:
    most = config().most_used_songs
    if not most:
        return
    used_songs.refuse_linked()
    part = _heard_part(folder, cut)
    if not part:
        _drop_part(folder)
        return
    file = song_path(folder)
    song = _song_of_part(folder)
    idea = _idea(folder)
    cut_print = fingerprint([file_hash(file), *part])
    used_songs.folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=used_songs.folder, prefix="work-") as work:
        flac = None
        sound_hash = _already_cut(idea, cut_print)
        if not sound_hash:
            flac = Path(work).resolve() / "part.flac"
            _cut_out(file, part, flac)
            sound_hash = hash_sound(flac)
        saving = Saving(
            idea=idea,
            used_in=_used_in(folder, cut_print),
            part=part,
            song=song,
            title=_title(folder, song),
            sound_hash=sound_hash,
            flac=flac,
        )
        with locked(used_songs.lock):
            _leave_other_parts(idea, _keep_part(saving, most))
            _tidy()


def _saved(used_id: str) -> UsedSong:
    if USED_ID.fullmatch(used_id) and (record := _listed().get(used_id)):
        return record
    raise UserError(
        f"There is no saved song {used_id}. Fix: choose from pmag songs used"
    )


def used_sound(used_id: str) -> Path:
    used_songs.refuse_linked()
    _saved(used_id)
    return _sound(used_id)


def _bring_to_the_copy_kept_before(name: str, part: UsedSong) -> None:
    if part.cleared is False:
        withdraw_clearance(name)
    if part.is_named_by_person:
        describe_song(name, [], None, clear_tags=False, title=part.title)


def take_used(folder: Folder, used_id: str) -> None:
    songs.refuse_linked()
    used_songs.refuse_linked()
    songs.folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=songs.folder, prefix="work-") as work:
        flac = Path(work).resolve() / "song.flac"
        with locked(used_songs.lock):
            record = _saved(used_id)
            add_own_file(_sound(used_id), flac)
        fields = record.model_dump(
            include={
                *("source", "licence", "credit", "cleared", "from_reference"),
                *("tags", "description", "title", "lyrics"),
            }
        )
        made = keep_flac(
            flac,
            None,
            default=Path(f"{record.title.replace('/', ' ')}.flac"),
            fields=fields,
            propose=False,
        )
    if not made.new:
        _bring_to_the_copy_kept_before(made.name, record)
    place_kept(folder, made.path, made.name)


def _song_of_open_project() -> tuple[str | None, list[str] | None]:
    try:
        folder = active_folder()
        if song_path(folder).is_file():
            song = _song_of_part(folder)
            return song.song_hash, song.made_from
    except (UserError, OSError):
        pass
    return None, None


def list_used() -> list[dict[str, Any]]:
    used_songs.refuse_linked()
    sound_in_project, made_from_in_project = _song_of_open_project()
    kept = {record.sound_hash: name for name, _, record in songs.entries()}
    newest_first = sorted(
        _listed().items(), key=lambda each: each[1].added, reverse=True
    )
    rows = []
    for used_id, record in newest_first:
        first = next(iter(record.ideas.values()))
        lines = record.lyrics.lines if record.lyrics else []
        rows.append(
            {
                "id": used_id,
                "title": record.title,
                "description": record.description,
                "tags": record.tags,
                "words": " ".join(line.text for line in lines) or None,
                "seconds": record.seconds,
                "from": {"project": first.project, "workflow": first.workflow},
                "added": record.added.isoformat(),
                "licence": record.licence,
                "credit": record.credit,
                "cleared": record.cleared,
                "whole_song": kept.get(record.song_hash),
                "in_project": record.sound_hash == sound_in_project
                or record.made_from == made_from_in_project,
            }
        )
    return rows


def rename_used(used_id: str, title: str) -> str:
    refuse_claude(
        "Only the user renames a saved song. "
        f"Fix: {ask_user_to('songs used rename <id> <name>')}."
    )
    title = checked_text(title, MOST_TITLE_LENGTH, "A name", minimum=1)
    named = {"title": title, "is_named_by_person": True}
    used_songs.refuse_linked()
    with locked(used_songs.lock):
        _save(used_id, _saved(used_id).model_copy(update=named))
    return title


def remove_used(used_id: str) -> None:
    refuse_claude(
        "Only the user removes a saved song. "
        f"Fix: {ask_user_to('songs used remove <id>')}."
    )

    used_songs.refuse_linked()
    with locked(used_songs.lock):
        record = _saved(used_id)
        _save(
            used_id,
            UsedSong(
                title="",
                seconds=record.seconds,
                added=record.added,
                sound_hash=record.sound_hash,
                song_hash=record.song_hash,
                made_from=record.made_from,
                deleted_in=sorted({*record.deleted_in, *record.ideas}),
            ),
        )
        _sound(used_id).unlink(missing_ok=True)


def follow_song(song: KeptSong, given: Mapping[str, object]) -> None:
    if not used_songs.folder.is_dir():
        return
    used_songs.refuse_linked()
    said = song.model_dump(
        include={key for key, value in given.items() if value is not None}
    )
    with locked(used_songs.lock):
        for used_id, record in _listed().items():
            if song.sound_hash not in (record.song_hash, record.sound_hash):
                continue
            changes = dict(said)
            if record.is_named_by_person:
                changes.pop("title", None)
            _save(used_id, record.model_copy(update=changes))
