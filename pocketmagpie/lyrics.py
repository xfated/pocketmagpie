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
    PlacedSong,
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


def _shared_lyrics_path(
    folder: Folder, sound_hash: str, transcriber: str, model: str, language: str
) -> Path:
    key = short_fingerprint([sound_hash, transcriber, model, language, "lyrics1"])
    return folder.state / "cache/lyrics" / f"{key}.json"


def _share_with_workflows(folder: Folder, sound_hash: str, lyrics: Lyrics) -> None:
    path = _shared_lyrics_path(
        folder, sound_hash, lyrics.transcriber, lyrics.model, lyrics.language
    )
    if not path.exists():
        lyrics.save(path)


def _take_shared_lyrics(folder: Folder, song: PlacedSong) -> None:
    transcriber = chosen_transcriber()
    path = _shared_lyrics_path(
        folder,
        song.record.sound_hash,
        transcriber.name,
        transcriber.model.name,
        chosen_language(None),
    )
    if not path.exists():
        return
    shared = Lyrics.load(path)
    edit_song(
        song.name,
        lambda now: now.model_copy(update={"lyrics": now.lyrics or shared}),
    )


def _placed_song(folder: Folder) -> PlacedSong:
    song = placed(folder)
    if song is None:
        raise UserError(
            "The project's song is not in the song library as it was placed, so its "
            "words are not known. Fix: pmag song <file> again"
        )
    return song


def lyrics_of_placed_song(folder: Folder) -> Lyrics:
    song = _placed_song(folder)
    if song.record.lyrics:
        _share_with_workflows(folder, song.record.sound_hash, song.record.lyrics)
        return song.record.lyrics
    lock = folder.state / "song-lyrics.lock"
    longest = TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * song.record.length
    with locked(lock, patience=longest):
        song = _placed_song(folder)
        _take_shared_lyrics(folder, song)
        lyrics = lyrics_of_song(song.name, None, again=False)
        _share_with_workflows(folder, song.record.sound_hash, lyrics)
    return lyrics
