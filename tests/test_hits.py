import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.project import SongSettings, change_settings, project_folder
from pocketmagpie.song import RATE, Bar, Beats, Song
from pocketmagpie.sound import onsets
from pocketmagpie.sound.onsets import Onset, loud_hits, song_hits
from pocketmagpie.state import FolderSettings, HitsSettings, UserError, open_folder

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"
KICKS = [0.251 + 2 * number for number in range(6)]


def pmag(*args):
    return CliRunner().invoke(app, args)


def song_with_beats(folder, first):
    beats = [first + 0.5 * number for number in range(32)]
    bars = [Bar(start=0, end=16, energy=0.1, band="low")]
    Song(duration=16, beats=beats, downbeats=beats[::4], bars=bars).save(
        project_folder(folder) / "beats.json"
    )


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    FolderSettings(hits=HitsSettings(least_db=8)).save(folder.state / "folder.json")
    (project_folder(folder) / "audio").mkdir(parents=True)
    shutil.copy(CLICKS, project_folder(folder) / "audio/song.flac")
    song_with_beats(folder, 0)
    return folder


@pytest.fixture
def kicks(monkeypatch):
    canned = [Onset(at=at, band="low", rise=0.01, strength=20) for at in KICKS]
    monkeypatch.setattr(onsets, "song_hits", lambda folder: canned)


def test_a_beat_split_in_four_names_a_sixteenth_and_nothing_between_steps():
    beats = Beats([0, 0.5, 1.0, 1.5], 30, 4)
    assert beats.name(1.125) == "2.25b"
    assert beats.name(1.2) is None


def test_steps_in_the_first_beat_are_placed_when_the_song_starts_inside_it():
    song = Song.model_construct(beats=[0.5 * number for number in range(4)])
    beats = Beats.of(song, SongSettings(start=0.08), 30)
    assert [beats.name(0.045), beats.name(0.17)] == ["0.25b", "0.5b"]


def test_a_beat_just_before_the_song_start_is_placed_where_the_song_comes_in():
    song = Song.model_construct(beats=[0.5, 1.0])
    beats = Beats.of(song, SongSettings(start=0.55, delay=2), 30)
    assert (beats.time(0), beats.time(1)) == (2, pytest.approx(2.45))


def test_hits_are_the_kicks_as_loud_as_the_median_and_are_kept_for_next_time(
    folder, monkeypatch
):
    heard = song_hits(folder)
    assert [each.at for each in heard] == pytest.approx(KICKS, abs=0.01)
    assert {each.band for each in heard} == {"low"}

    def refuse(path):
        raise AssertionError("decoded again")

    monkeypatch.setattr(onsets, "decode_song", refuse)
    assert song_hits(folder) == heard


def add(samples, sound, at):
    first = round(at * RATE)
    samples[first : first + len(sound)] += sound


def faded_tone(pitch, seconds, fade_in, decay):
    time = np.arange(round(seconds * RATE)) / RATE
    level = np.minimum(time / fade_in, 1) * np.exp(
        -np.maximum(time - fade_in, 0) / decay
    )
    return (
        np.minimum((seconds - time) / 0.05, 1)
        * level
        * np.sin(2 * np.pi * pitch * time)
    )


def test_swelling_notes_are_no_hits_but_soft_drums_and_a_slow_bass_drum_are():
    samples = np.random.default_rng(1).normal(size=12 * RATE) * 1e-4
    bed = np.arange(8 * RATE) / RATE
    samples[: 8 * RATE] += 0.05 * np.sin(2 * np.pi * 330 * bed)

    drums, notes, slow_drum = [1, 2, 3], [4.5, 5.5, 6.5], 10
    for at in drums:
        add(samples, 0.2 * faded_tone(60, 0.3, 0.002, 0.08), at)
    for at in notes:
        add(samples, 0.2 * faded_tone(200, 0.6, 0.09, 10), at)
    add(samples, 0.6 * faded_tone(35, 0.6, 0.03, 0.2), slow_drum)

    heard = loud_hits(samples.astype(np.float32), -100)

    assert [each.at for each in heard if each.at > 0.5 and each.at < 7.9] == (
        pytest.approx(drums, abs=0.03)
    )
    assert any(abs(each.at - slow_drum) < 0.05 for each in heard)


def noise(seconds, decay, seed):
    time = np.arange(round(seconds * RATE)) / RATE
    fade = np.minimum(time / 0.001, 1) * np.exp(-time / decay)
    return np.random.default_rng(seed).normal(size=len(time)) * fade


def sung_note(pitch, vibrato):
    seconds = 0.6
    time = np.arange(round(seconds * RATE)) / RATE
    phase = 2 * np.pi * pitch * (time + vibrato * np.sin(2 * np.pi * 5.5 * time))
    level = np.minimum(time / 0.05, 1) * np.minimum((seconds - time) / 0.08, 1)
    tone = sum(np.sin(part * phase) / part**1.2 for part in range(1, 14))
    return 0.25 * level * (1 + 0.15 * np.sin(2 * np.pi * 4 * time)) * tone


def clap_of_bursts():
    clap = np.zeros(round(0.4 * RATE))
    bursts = [(0.003, 0.35), (0.003, 0.35), (0.003, 0.35), (0.05, 0.2)]
    for number, (decay, loudness) in enumerate(bursts):
        sound = loudness * noise(0.3, decay, number)
        first = round(number * 0.011 * RATE)
        clap[first : first + len(sound)] += sound[: len(clap) - first]
    return np.diff(clap, prepend=0)


def hit_times(pad, *sounds):
    samples = np.random.default_rng(1).normal(size=3 * RATE) * 1e-4
    time = np.arange(len(samples)) / RATE
    for pitch in (110, 165, 220, 277, 330, 440):
        samples += pad * np.sin(2 * np.pi * pitch * time + pitch)
    for sound, at in sounds:
        add(samples, sound, at)
    return [each.at for each in loud_hits(samples.astype(np.float32), -100)]


@pytest.mark.parametrize(("pitch", "vibrato"), [(240, 0.0009), (315, 0), (330, 0.0009)])
def test_a_snare_on_a_sung_note_is_a_hit_and_the_note_alone_is_not(pitch, vibrato):
    note, snare = (sung_note(pitch, vibrato), 1), (0.2 * noise(0.25, 0.05, 2), 1.03)

    assert not any(abs(at - 1) < 0.1 for at in hit_times(0.03, note))
    assert any(abs(at - 1.02) < 0.03 for at in hit_times(0.03, note, snare))


def test_a_soft_hat_over_a_loud_held_bass_is_a_hit():
    bass = (0.4 * faded_tone(55, 1.5, 0.01, 10), 0.5)
    hat = (0.02 * np.diff(noise(0.1, 0.025, 3), prepend=0), 1)
    assert any(abs(at - 1) < 0.03 for at in hit_times(0.03, bass, hat))


def test_a_drum_whose_onset_is_found_a_moment_late_is_a_hit():
    samples = np.random.default_rng(1).normal(size=3 * RATE) * 0.01
    add(samples, 0.3 * noise(0.25, 0.05, 4), 1)
    late = Onset(at=1.014, band="low", rise=0.01, strength=20)
    assert onsets._struck(samples.astype(np.float32), [late]) == [late]


def test_fast_snares_that_still_ring_are_hits():
    strikes = [0.3 + 0.125 * number for number in range(20)]
    samples = np.random.default_rng(1).normal(size=3 * RATE) * 1e-4
    for number, at in enumerate(strikes):
        loudness = 0.5 if number % 4 == 0 else 0.3
        add(samples, loudness * noise(0.25, 0.05, number), at)
    samples = samples.astype(np.float32)
    found = onsets.find_onsets(samples)
    assert len(found) > 10
    assert onsets._struck(samples, found) == found


def test_a_clap_of_several_bursts_over_a_pad_is_a_hit():
    assert any(abs(at - 1) < 0.03 for at in hit_times(0.06, (clap_of_bursts(), 1)))


def test_hits_need_a_song(tmp_path):
    (tmp_path / "Bare").mkdir()
    with pytest.raises(UserError, match="pmag song"):
        song_hits(open_folder(tmp_path / "Bare"))


def test_hits_are_listed_in_reel_seconds_with_their_step_names(folder, kicks):
    song_with_beats(folder, 0.125)
    change_settings(folder, {"song": {"start": 2.125}})
    result = pmag("hits", "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    assert found["song_start"] == 2.125
    first = found["hits"][0]
    assert (first["at"], first["beat"], first["band"]) == (
        pytest.approx(0.126, abs=0.01),
        "0.25b",
        "low",
    )
    assert len(found["hits"]) == 5

    change_settings(folder, {"song": {"delay": 1.5}})
    later = json.loads(pmag("hits", "--json").stdout)
    assert (later["song_delay"], len(later["hits"])) == (1.5, 5)
    assert (later["hits"][0]["at"], later["hits"][0]["beat"]) == (
        pytest.approx(1.626, abs=0.01),
        "0.25b",
    )


def test_a_hit_off_every_step_has_no_beat_name_and_hits_can_be_limited(folder, kicks):
    song_with_beats(folder, 0.06)
    found = json.loads(pmag("hits", "--from", "1.9", "--to", "4.5", "--json").stdout)
    assert [each["beat"] for each in found["hits"]] == [None, None]
    assert [round(each["at"]) for each in found["hits"]] == [2, 4]


def test_the_steps_per_beat_name_thirds_in_the_hits(folder, kicks):
    song_with_beats(folder, 0.251 - 1 / 6)
    change_settings(folder, {"song": {"steps_per_beat": 3}})
    first = json.loads(pmag("hits", "--json").stdout)["hits"][0]
    assert first["beat"] == "0.333333b"


def test_the_plain_output_is_the_folder_and_a_line_for_each_hit(folder, kicks):
    assert len(pmag("hits", "--to", "4.5").stdout.splitlines()) == 4
