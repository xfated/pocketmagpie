import re
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from pocketmagpie.captions import chosen_language, chosen_transcriber
from pocketmagpie.songs import LyricLine, Lyrics, edit_song, read_kept, songs
from pocketmagpie.sound.labels import computed_once
from pocketmagpie.state import AUTO_LANGUAGE, UserError

LYRICS_ON = "the whole mix"
MOST_LYRIC_LINES_SHOWN = 20


def lyrics_of_song(name: str, language: str | None, *, again: bool) -> Lyrics:
    songs.refuse_linked()
    path = songs.check(name)
    asked = language and chosen_language(language)
    kept = read_kept(path)

    def transcribe() -> Lyrics:
        transcriber = chosen_transcriber()
        transcriber.check_ready()
        chosen = chosen_language(language)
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
            now.lyrics is not None and (asked is None or now.lyrics.language == asked)
        ),
        compute=transcribe,
        store=lambda now, found: now.model_copy(update={"lyrics": found}),
        doing="transcribed",
        command="lyrics",
    ).lyrics
    if saved is None:
        raise UserError(f"{name} has no lyrics. Fix: run lyrics again")
    return saved
