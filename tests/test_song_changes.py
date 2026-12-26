import json
import wave

import numpy as np
import pytest
from helpers import pmag
from typer.testing import CliRunner

from pocketmagpie import song, song_changes, songs
from pocketmagpie.cli import app
from pocketmagpie.project import change_settings
from pocketmagpie.song import RATE, Song
from pocketmagpie.song_changes import find_changes
from pocketmagpie.state import SongChangesSettings, folder_settings, open_folder

BEATS = [0.5 * number for number in range(64)]
HALF_SECONDS = 16
LEAST_SURE = SongChangesSettings().least_sure


def tones(*pitches, seconds=HALF_SECONDS):
    time = np.arange(seconds * RATE) / RATE
    found = sum(np.sin(2 * np.pi * pitch * time) for pitch in pitches)
    return at_level(found)


def noise(seconds=HALF_SECONDS):
    return at_level(np.random.default_rng(1).standard_normal(seconds * RATE))


def at_level(samples):
    return (0.1 * samples / np.sqrt(np.mean(samples**2))).astype(np.float32)


def found(*parts, downbeats=BEATS[::4], least_sure=LEAST_SURE):
    return find_changes(np.concatenate(parts), BEATS, downbeats, 16, least_sure)


def test_a_hiss_that_joins_at_the_same_loudness_is_a_change():
    hiss_joins = at_level(tones(110) + noise())
    [change] = found(tones(110), hiss_joins)
    assert change.at == HALF_SECONDS
    assert abs(change.level) < 1
    assert change.high > 20
    assert change.strength > 8


def test_a_change_heard_over_a_few_beats_only_is_found():
    hiss_passes = at_level(tones(110, seconds=2) + noise(seconds=2))
    changes = found(tones(110), hiss_passes, tones(110, seconds=14))
    assert any(HALF_SECONDS <= change.at <= HALF_SECONDS + 2 for change in changes)


def test_a_downbeat_makes_a_place_surer():
    parts = tones(110), at_level(tones(110) + noise())
    [on_it] = found(*parts, downbeats=[16.0])
    [off_it] = found(*parts, downbeats=[], least_sure=0)[:1]
    assert on_it.at == off_it.at == HALF_SECONDS
    assert on_it.sure > off_it.sure


def test_a_chord_change_at_the_same_level_is_a_change_of_notes():
    [change] = found(tones(220, 277.2, 329.6), tones(233.1, 293.7, 349.2))
    assert change.at == HALF_SECONDS
    assert change.notes > 0.5
    assert abs(change.level) < 1


def test_a_steady_song_has_no_change():
    assert found(tones(110, seconds=32)) == []


def test_a_song_that_stops_changes_once_and_its_silence_has_no_notes():
    [change] = found(tones(220), np.zeros(HALF_SECONDS * RATE, np.float32))
    assert (change.at, change.notes) == (HALF_SECONDS, 0)
    assert -60 < change.level < -30


def test_a_silent_song_has_no_change():
    assert found(np.zeros(32 * RATE, np.float32)) == []


def test_beats_too_far_apart_to_be_a_pulse_are_filled_with_even_steps():
    samples = np.concatenate([tones(220, 277.2, 329.6), tones(233.1, 293.7, 349.2)])
    [change] = find_changes(samples, [2.0, 28.0], [2.0], 16, LEAST_SURE)
    assert abs(change.at - HALF_SECONDS) < 0.5


def write_wav(path, samples):
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        file.writeframes((samples * 32767).astype(np.int16).tobytes())


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    samples = np.concatenate([tones(220, 277.2, 329.6), tones(233.1, 293.7, 349.2)])
    write_wav(folder.root / "two chords.wav", samples)
    monkeypatch.setattr(song, "find_beats", lambda samples: (BEATS, BEATS[::4]))
    pmag("song", folder.root / "two chords.wav")
    return folder


def test_the_song_lists_its_changes_in_song_and_reel_time(folder):
    [change] = pmag("song")["changes"]
    assert (change["at"], change["reel"], change["beat"]) == (16, 16, "32b")
    assert set(change) == {
        *("at", "reel", "beat", "sure", "strength"),
        *("level", "low", "mid", "high", "notes"),
    }

    change_settings(folder, {"song": {"start": 17}})
    [change] = pmag("song")["changes"]
    assert (change["at"], change["reel"], change["beat"]) == (16, None, None)


def test_a_change_is_found_where_no_beats_were(folder, monkeypatch):
    late = BEATS[48:52] + BEATS[58:]
    monkeypatch.setattr(song, "find_beats", lambda samples: (late, late[::4]))
    monkeypatch.setattr(songs, "known_beats", lambda folder: None)

    found = pmag("song")

    [change] = found["changes"]
    assert (change["at"], change["reel"], change["beat"]) == (16, 16, None)
    assert found["no_beats"] == [{"start": 0, "end": 24, "reel": 0}]
    said = CliRunner().invoke(app, ["song"]).stdout
    assert "No beats from 0 to 24 s (reel 0 s)" in said

    change_settings(folder, {"song": {"start": 10, "delay": 2}})
    assert pmag("song")["no_beats"] == [{"start": 0, "end": 24, "reel": 2}]

    change_settings(folder, {"song": {"start": 24}})
    assert pmag("song")["no_beats"] == [{"start": 0, "end": 24, "reel": None}]


def test_a_folder_with_the_removed_loudness_setting_still_opens(folder):
    saved = {"song_changes": {"reach": 8, "least_db": 6.0}}
    (folder.state / "folder.json").write_text(json.dumps(saved))

    settings = folder_settings(folder).song_changes

    assert (settings.reach, settings.least_sure) == (8, LEAST_SURE)
    assert [change["at"] for change in pmag("song")["changes"]] == [16]


def test_changes_are_kept_until_the_beats_change(folder, monkeypatch):
    kept = song_changes.song_changes(folder)

    def refuse(path):
        raise AssertionError("decoded again")

    monkeypatch.setattr(song_changes, "decode_song", refuse)
    assert song_changes.song_changes(folder) == kept

    path = folder.artifacts / "beats.json"
    saved = Song.load(path)
    for changed in ({"beats": BEATS[1:]}, {"downbeats": BEATS[1::4]}):
        saved.model_copy(update=changed).save(path)
        with pytest.raises(AssertionError, match="decoded again"):
            song_changes.song_changes(folder)
