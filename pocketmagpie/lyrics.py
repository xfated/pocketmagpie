from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from pocketmagpie.captions import chosen_language, chosen_transcriber
from pocketmagpie.songs import LyricLine, Lyrics, edit_song, read_kept, songs
from pocketmagpie.sound.labels import computed_once
from pocketmagpie.state import AUTO_LANGUAGE


def lyrics_of_song(name: str, language: str | None, *, again: bool) -> Lyrics:
    songs.refuse_linked()
    path = songs.check(name)

    def transcribe() -> Lyrics:
        transcriber = chosen_transcriber()
        transcriber.check_ready()
        chosen = chosen_language(language)
        record = read_kept(path)
        with TemporaryDirectory(prefix="pmag-lyrics-") as scratch:
            heard = transcriber.transcribe(
                path,
                0,
                record.length,
                None if chosen == AUTO_LANGUAGE else chosen,
                Path(scratch),
            )
        return Lyrics(
            transcriber=transcriber.name,
            model=transcriber.model.name,
            language=chosen,
            lines=[LyricLine(**line.model_dump()) for line in heard],
        )

    record = computed_once(
        path,
        read_kept(path),
        partial(edit_song, name),
        again=again,
        done=lambda now: now.lyrics is not None,
        compute=transcribe,
        store=lambda now, found: now.model_copy(update={"lyrics": found}),
        doing="transcribed",
        command="lyrics",
    )
    assert record.lyrics
    return record.lyrics
