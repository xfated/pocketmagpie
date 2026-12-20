import json
import os
from pathlib import Path

import pytest
from helpers import pmag as run_pmag
from test_song import tone
from typer.testing import CliRunner

from pocketmagpie import song, state
from pocketmagpie.captions import TRANSCRIBERS, Segment
from pocketmagpie.cli import app
from pocketmagpie.scan import scan
from pocketmagpie.song_cuts import Cut
from pocketmagpie.songs import LyricLine, Lyrics, lyrics_after_cuts, songs
from pocketmagpie.state import UserError, config, config_path, open_folder

MODEL = Path("/private/place/models/ggml-test.bin")
SUNG = [
    Segment(start=1.0, end=2.0, text="sailing on the sea"),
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
    assert first["lyrics"]["model"] == "ggml-test.bin"
    assert [line["text"] for line in first["lyrics"]["lines"]] == [
        "sailing on the sea",
        "hold my hand",
        "boat at night",
    ]
    assert "private" not in (Path.home() / ".pocketmagpie/songs/tune.json").read_text()
    lyrics()
    assert fake.calls == 1
    lyrics("--again")
    assert fake.calls == 2


def test_lyrics_without_a_ready_transcriber_refuse_and_save_nothing(tmp_path, fake):
    keep_song(tmp_path)
    fake.ready = False
    failed = run("songs", "lyrics", "tune")
    assert (failed.exit_code, "Fix:" in failed.stderr) == (1, True)
    assert "lyrics" not in (Path.home() / ".pocketmagpie/songs/tune.json").read_text()


def test_recommend_matches_lyrics_and_lists_songs_without(tmp_path, fake):
    keep_song(tmp_path)
    keep_song(tmp_path, "quiet", 220)
    lyrics()
    found = run_pmag("recommend", "sea", "boat")
    row = found["recommended"][0]
    assert (row["name"], row["score"]) == ("tune", 4)
    assert row["matched"] == {"lyrics": ["sea", "boat"]}
    assert row["lines"] == [
        {"start": 1.0, "end": 2.0, "text": "sailing on the sea"},
        {"start": 5.0, "end": 6.0, "text": "boat at night"},
    ]
    assert found["no_lyrics"] == [{"kind": "song", "name": "quiet"}]
    assert len(found["recommended"]) == 1


def test_the_projects_song_shows_the_beat_each_line_starts_on(folder, tmp_path, fake):
    keep_song(tmp_path)
    assert run_pmag("song", "--kept", "tune")["kept"]["lyrics"] is None
    lyrics()
    shown = run_pmag("song", "--kept", "tune")["kept"]["lyrics"]
    assert [(line["start"], line["beat"]) for line in shown] == [
        (1.0, 2),
        (3.0, 6),
        (5.0, 10),
    ]
    plain = run("song")
    assert "3.00 s (beat 6): hold my hand" in plain.stdout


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
    made = run_pmag("song", "--cut", "3-4", "--name", "short")["kept"]
    assert [(line["start"], line["text"]) for line in made["lyrics"]] == [
        (1.0, "sailing on the sea"),
        (4.0, "boat at night"),
    ]


def test_the_transcriber_runs_with_the_library_free_and_nothing_is_saved_if_the_song_changed(
    tmp_path, fake
):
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
    fake.during = lambda audio: os.utime(audio, (1, 1))
    changed = run("songs", "lyrics", "tune", "--again")
    assert (changed.exit_code, "changed while" in changed.stderr) == (1, True)
    kept = json.loads((Path.home() / ".pocketmagpie/songs/tune.json").read_text())
    assert kept["lyrics"]["lines"][0]["text"] == "sailing on the sea"
