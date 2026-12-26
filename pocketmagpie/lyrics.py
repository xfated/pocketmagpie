import re
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from pocketmagpie.captions import (
    TIMEOUT_BASE_SECONDS,
    TIMEOUT_SECONDS_PER_SECOND,
    chosen_language,
    chosen_transcriber,
)
from pocketmagpie.songs import (
    LyricLine,
    Lyrics,
    edit_song,
    placed,
    read_kept,
    songs,
)
from pocketmagpie.sound.labels import computed_once
from pocketmagpie.state import (
    AUTO_LANGUAGE,
    Folder,
    UserError,
    locked,
    short_fingerprint,
)

LYRICS_ON = "the whole mix"


def lyrics_of_song(name: str, language: str | None, *, again: bool) -> Lyrics:
    songs.refuse_linked()
    path = songs.check(name)
    chosen = chosen_language(language)
    kept = read_kept(path)

    def transcribe() -> Lyrics:
        transcriber = chosen_transcriber()
        transcriber.check_ready()
        with TemporaryDirectory(prefix="pmag-lyrics-") as scratch:
            heard = transcriber.transcribe(
                path,
                0,
                kept.length,
                None if chosen == AUTO_LANGUAGE else chosen,
                Path(scratch),
            )
        return Lyrics(
            transcriber=transcriber.name,
            model=transcriber.model.name,
            language=chosen,
            lines=[
                LyricLine(**line.model_dump())
                for line in heard
                if re.search(r"\w", line.text)
            ],
        )

    saved = computed_once(
        path,
        kept,
        partial(edit_song, name),
        again=again,
        done=lambda now: (
            now.lyrics is not None
            and (language is None or now.lyrics.language == chosen)
        ),
        compute=transcribe,
        store=lambda now, found: now.model_copy(update={"lyrics": found}),
        doing="transcribed",
        command="lyrics",
    ).lyrics
    assert saved is not None
    return saved


def _lyrics_shared_by_workflows(folder: Folder, sound_hash: str) -> Path:
    transcriber = chosen_transcriber()
    made_from = [
        sound_hash,
        transcriber.name,
        transcriber.model.name,
        chosen_language(None),
    ]
    return folder.state / "cache/lyrics" / f"{short_fingerprint(made_from)}.json"


def lyrics_of_placed_song(folder: Folder) -> Lyrics:
    song = placed(folder)
    if song is None:
        raise UserError(
            "The project's song is not in the song library as it was placed, so its "
            "words are not known. Fix: pmag song <file> again"
        )
    if song.record.lyrics:
        return song.record.lyrics
    shared = _lyrics_shared_by_workflows(folder, song.record.sound_hash)
    lock = folder.state / "song-lyrics.lock"
    longest = TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * song.record.length
    with locked(lock, patience=longest):
        if shared.exists():
            found = Lyrics.load(shared)
            edit_song(song.name, lambda now: now.model_copy(update={"lyrics": found}))
            return found
        found = lyrics_of_song(song.name, None, again=False)
        found.save(shared)
        return found
