import json
import os
from pathlib import Path

import pytest
from helpers import pmag as run_pmag
from test_song import tone
from typer.testing import CliRunner

from pocketmagpie import song, state
from pocketmagpie.captions import TRANSCRIBERS, Segment
from pocketmagpie.cli import _say_lyrics, app
from pocketmagpie.project import SongSettings
from pocketmagpie.scan import scan
from pocketmagpie.song_changes import ReelChange
from pocketmagpie.song_cuts import Cut
from pocketmagpie.songs import (
    LyricLine,
    Lyrics,
    _placed_line,
    lyrics_after_cuts,
    songs,
)
from pocketmagpie.state import UserError, Word, config, config_path, open_folder

MODEL = Path("/private/place/models/ggml-test.bin")
SUNG = [
    Segment(
        start=1.0,
        end=2.0,
        text="sailing on the sea",
        words=[Word(start=1.0, text="sailing"), Word(start=1.5, text="on")],
    ),
    Segment(start=3.0, end=4.0, text="hold my hand"),
    Segment(start=5.0, end=6.0, text="boat at night"),
]


class Fake:
    name = "fake"
    model = MODEL

    def __init__(self):
        self.calls = 0
        self.ready = True
        self.during = lambda audio: None

    def check_ready(self):
        if not self.ready:
            raise UserError("No speech model. Fix: pmag models fetch whisper")

    def transcribe(self, audio_source, start, end, language, scratch):
        self.calls += 1
        self.during(audio_source)
        return SUNG


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    opened = open_folder(tmp_path / "Trip")
    scan(opened)
    return opened


@pytest.fixture
def fake(monkeypatch):
    grid = [n / 2 for n in range(32)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (grid, grid[::4]))
    stand_in = Fake()
    monkeypatch.setitem(TRANSCRIBERS, "fake", lambda settings: stand_in)
    config().model_copy(update={"captions_transcriber": "fake"}).save(config_path())
    return stand_in


def run(*args):
    return CliRunner().invoke(app, [*map(str, args)])


def keep_song(tmp_path, name="tune", frequency=440):
    made = tone(tmp_path / f"{name}.flac", frequency, 8)
    assert run("songs", "add", made, "--name", name).exit_code == 0


def lyrics(*options, name="tune"):
    return run_pmag("songs", "lyrics", name, *options)


def test_lyrics_are_saved_once_and_again_on_request(tmp_path, fake):
    keep_song(tmp_path)
    first = lyrics()
    assert fake.calls == 1
    assert first["on"] == "the whole mix"
    assert [line["text"] for line in first["lyrics"]["lines"]] == [
        "sailing on the sea",
        "hold my hand",
        "boat at night",
    ]
    lyrics()
    assert fake.calls == 1
    lyrics("--again")
    assert fake.calls == 2


def test_lyrics_keep_the_model_file_name_and_never_its_path(tmp_path, fake):
    keep_song(tmp_path)
    assert lyrics()["lyrics"]["model"] == "ggml-test.bin"
    assert "private" not in (Path.home() / ".pocketmagpie/songs/tune.json").read_text()


def test_another_language_is_transcribed_again(tmp_path, fake):
    keep_song(tmp_path)
    lyrics("--language", "en")
    lyrics("--language", "en")
    assert fake.calls == 1
    assert lyrics("--language", "de")["lyrics"]["language"] == "de"
    assert fake.calls == 2


def test_no_language_asked_returns_the_saved_lyrics(tmp_path, fake):
    keep_song(tmp_path)
    lyrics("--language", "de")
    assert lyrics()["lyrics"]["language"] == "de"
    assert fake.calls == 1


def test_lines_without_a_letter_or_digit_are_dropped(tmp_path, fake, monkeypatch):
    keep_song(tmp_path)
    noise = [
        Segment(start=0.0, end=1.0, text="♪"),
        Segment(start=1.0, end=2.0, text="♪ ♪"),
        Segment(start=2.0, end=3.0, text="la la"),
    ]
    monkeypatch.setattr(fake, "transcribe", lambda *args: noise)
    assert [line["text"] for line in lyrics()["lyrics"]["lines"]] == ["la la"]


def test_lyrics_without_a_ready_transcriber_refuse_and_save_nothing(tmp_path, fake):
    keep_song(tmp_path)
    fake.ready = False
    failed = run("songs", "lyrics", "tune")
    assert (failed.exit_code, "Fix:" in failed.stderr) == (1, True)
    assert "lyrics" not in (Path.home() / ".pocketmagpie/songs/tune.json").read_text()


def test_recommend_matches_lyrics_and_gives_the_matched_lines(tmp_path, fake):
    keep_song(tmp_path)
    lyrics()
    found = run_pmag("recommend", "sea", "boat")
    row = found["recommended"][0]
    assert (row["name"], row["score"]) == ("tune", 4)
    assert row["matched"] == {"lyrics": ["sea", "boat"]}
    assert row["lines"] == [
        {"start": 1.0, "end": 2.0, "text": "sailing on the sea"},
        {"start": 5.0, "end": 6.0, "text": "boat at night"},
    ]


def test_recommend_lists_songs_without_lyrics(tmp_path, fake):
    keep_song(tmp_path)
    keep_song(tmp_path, "quiet", 220)
    lyrics()
    assert run_pmag("recommend", "sea")["no_lyrics"] == [
        {"kind": "song", "name": "quiet"}
    ]


def test_recommend_matches_an_accented_lyric_word(tmp_path, fake, monkeypatch):
    keep_song(tmp_path)
    accented = [Segment(start=1.0, end=2.0, text="mi corazón")]
    monkeypatch.setattr(fake, "transcribe", lambda *args: accented)
    lyrics()
    found = run_pmag("recommend", "corazón")
    assert found["recommended"][0]["matched"] == {"lyrics": ["corazón"]}


def test_the_projects_song_shows_the_beat_each_line_starts_on(folder, tmp_path, fake):
    keep_song(tmp_path)
    lyrics()
    shown = run_pmag("song", "--kept", "tune")["lyrics"]
    assert [(line["start"], line["at"], line["beat"]) for line in shown] == [
        (1.0, 1.0, 2),
        (3.0, 3.0, 6),
        (5.0, 5.0, 10),
    ]


def test_the_beat_counts_reel_beats_from_the_song_start(folder, tmp_path, fake):
    keep_song(tmp_path)
    lyrics()
    run_pmag("set", "song.start=2")
    shown = run_pmag("song", "--kept", "tune")["lyrics"]
    assert [(line["start"], line["at"], line["beat"]) for line in shown] == [
        (3.0, 1.0, 2),
        (5.0, 3.0, 6),
        (1.0, None, None),
    ]

    run_pmag("set", "song.delay=1")
    later = run_pmag("song", "--kept", "tune")["lyrics"]
    assert [(line["at"], line["beat"]) for line in later] == [
        (2.0, 2),
        (4.0, 6),
        (None, None),
    ]


def test_the_projects_song_has_no_lyrics_before_they_are_saved(folder, tmp_path, fake):
    keep_song(tmp_path)
    assert run_pmag("song", "--kept", "tune")["lyrics"] is None


def test_the_plain_answer_names_the_beat_to_use_in_an_edit(folder, tmp_path, fake):
    keep_song(tmp_path)
    lyrics()
    run_pmag("song", "--kept", "tune")
    assert "3.00 s (6b in an edit): hold my hand" in run("song").stdout


def test_lines_inside_kept_audio_move_earlier_and_lines_over_a_cut_go():
    parent = Lyrics(
        transcriber="fake",
        model="m.bin",
        language="en",
        lines=[
            LyricLine(start=1, end=2, text="before"),
            LyricLine(start=3.5, end=4.5, text="straddles"),
            LyricLine(start=6, end=7, text="after"),
        ],
    )
    cuts = [Cut(start=3, end=4, reason="asked"), Cut(start=5, end=5.5, reason="asked")]
    mapped = lyrics_after_cuts(parent, cuts)
    assert [(line.start, line.end, line.text) for line in mapped.lines] == [
        (1, 2, "before"),
        (4.5, 5.5, "after"),
    ]
    assert (mapped.model, mapped.language) == ("m.bin", "en")


def test_a_cut_copy_has_its_parents_lyrics_mapped_through_the_cuts(
    folder, tmp_path, fake
):
    keep_song(tmp_path)
    lyrics()
    run_pmag("song", "--kept", "tune")
    made = run_pmag("song", "--cut", "3-4", "--name", "short")
    assert [(line["start"], line["text"]) for line in made["lyrics"]] == [
        (1.0, "sailing on the sea"),
        (4.0, "boat at night"),
    ]


def test_the_transcriber_runs_with_the_library_free(tmp_path, fake):
    keep_song(tmp_path)
    free = []

    def check(audio):
        lock = state._flock(songs.lock)
        free.append(lock is not None)
        if lock is not None:
            os.close(lock)

    fake.during = check
    lyrics()
    assert free == [True]


def test_nothing_is_saved_if_the_song_changed_while_transcribing(tmp_path, fake):
    keep_song(tmp_path)
    fake.during = lambda audio: os.utime(audio, (1, 1))
    changed = run("songs", "lyrics", "tune")
    assert (changed.exit_code, "changed while" in changed.stderr) == (1, True)
    kept = json.loads((Path.home() / ".pocketmagpie/songs/tune.json").read_text())
    assert kept.get("lyrics") is None


def test_a_line_after_the_start_but_before_the_first_beat_is_named_so(capsys):
    placed = _placed_line(
        LyricLine(start=10.2, end=11, text="hi"), SongSettings(start=10), [0.5, 1.0], 40
    )
    _say_lyrics([placed])
    assert "before the first beat" in capsys.readouterr().out


def test_the_words_of_each_line_are_saved_and_shown(tmp_path, fake):
    keep_song(tmp_path)
    shown = lyrics()["lyrics"]["lines"]
    assert shown[0]["words"] == [
        {"start": 1.0, "text": "sailing"},
        {"start": 1.5, "text": "on"},
    ]
    assert shown[1]["words"] == []


def test_the_projects_song_shows_the_words(folder, tmp_path, fake):
    keep_song(tmp_path)
    lyrics()
    shown = run_pmag("song", "--kept", "tune")["lyrics"]
    assert shown[0]["words"][1] == {"start": 1.5, "text": "on"}


def test_a_long_song_keeps_every_line_and_the_words_heard_in_the_reel(
    folder, tmp_path, fake, monkeypatch
):
    sung = [
        Segment(
            start=2 * line,
            end=2 * line + 1.5,
            text="sailing over the cold sea",
            words=[Word(start=2 * line + 0.3 * n, text="sailing") for n in range(5)],
        )
        for line in range(40)
    ]
    monkeypatch.setattr(fake, "transcribe", lambda *args: sung)
    change = dict.fromkeys(("level", "low", "mid", "high", "notes"), -12.3)
    changes = [
        ReelChange(
            at=100.5 + n,
            reel=80.5 + n,
            beat="123b",
            sure=0.123,
            strength=12.3,
            **change,
        )
        for n in range(15)
    ]
    monkeypatch.setattr("pocketmagpie.cli.reel_changes", lambda folder: changes)
    made = tone(tmp_path / "long.flac", 440, 80)
    assert run("songs", "add", made, "--name", "tune").exit_code == 0
    lyrics()
    run_pmag("set", "song.start=20", "song.delay=1", "length=17")

    found = run_pmag("song", "--kept", "tune")

    assert "left_out" not in found
    assert len(found["changes"]) == 15
    assert len(found["lyrics"]) == 40
    with_words = [line["start"] for line in found["lyrics"] if "words" in line]
    assert with_words == [20, 22, 24, 26, 28, 30, 32, 34]
    assert all("words" in line for line in found["lyrics"][:8])


def test_lyrics_saved_without_words_still_load():
    old = {"start": 1.0, "end": 2.0, "text": "old"}
    assert LyricLine.model_validate(old).words == []


def test_the_words_of_a_kept_line_move_with_it():
    parent = Lyrics(
        transcriber="fake",
        model="m.bin",
        language="en",
        lines=[
            LyricLine(
                start=6, end=7, text="after", words=[Word(start=6, text="after")]
            ),
        ],
    )
    mapped = lyrics_after_cuts(parent, [Cut(start=3, end=4, reason="asked")])
    assert mapped.lines[0].words == [Word(start=5, text="after")]
