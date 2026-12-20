import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie.analyse import Features, Scores
from pocketmagpie.cli import app
from pocketmagpie.colour import Tone
from pocketmagpie.fits import (
    Look,
    places_of,
    same_framing_of,
    song_facts,
    stills_of,
)
from pocketmagpie.framing import Subject
from pocketmagpie.motion import STEP_SECONDS
from pocketmagpie.project import project_folder
from pocketmagpie.scan import scan
from pocketmagpie.song import Bar, Song, Waveform
from pocketmagpie.state import FitsSettings, MotionSettings, open_folder
from tests.test_motion import step

FIXTURES = Path(__file__).parent / "synthetic"
SETTINGS = FitsSettings()
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def features(moves, subjects=(), light=0.4):
    steps = [step(n * STEP_SECONDS, move) for n, move in enumerate(moves)]
    seconds = int(len(moves) * STEP_SECONDS)
    return Features(
        seconds=[
            Scores(steadiness=1, sharpness=1, exposure=1, motion=0)
            for _ in range(seconds)
        ],
        length=seconds,
        subjects=list(subjects),
        tones=[Tone(light=light, black=0, white=0)] * seconds,
        steps=steps,
    )


def person(top, height=0.4):
    return Subject(kind="person", box=(0.4, top, 0.2, height))


def thing(top, height=0.2):
    return Subject(kind="object", box=(0.1, top, 0.2, height))


def stills(made):
    return stills_of("c014", made, MotionSettings(), SETTINGS)


def test_a_clip_still_for_long_enough_is_a_still_shot():
    made = features(["static"] * 12 + ["pan_left"] * 4)
    (found,) = stills(made)
    assert (found.clip, found.start, found.end) == ("c014", 0, 6)
    assert found.light == 0.4
    assert found.subject is None


def test_a_short_still_run_is_not_listed():
    assert stills(features(["static"] * 4 + ["pan_left"] * 4 + ["static"] * 4)) == []


def test_the_subject_of_a_still_shot_is_the_median_of_the_seconds_it_is_seen():
    seen = [[person(0.3 + n * 0.01)] for n in range(5)]
    (found,) = stills(features(["static"] * 12, [*seen, []]))
    assert found.subject
    assert found.subject.kind == "person"
    assert found.subject.seen == pytest.approx(0.833, abs=0.001)
    assert found.subject.height == 0.4
    assert found.subject.centre == pytest.approx((0.5, 0.52), abs=0.001)


def test_an_object_is_the_subject_when_no_person_is_seen():
    (found,) = stills(features(["static"] * 12, [[thing(0.5)]] * 6))
    assert found.subject
    assert found.subject.kind == "object"
    assert found.subject.height == 0.2


def test_a_face_and_a_body_of_one_person_are_one_subject():
    both = [[person(0.3, 0.1), person(0.3, 0.4)]] * 6
    (found,) = stills(features(["static"] * 12, both))
    assert found.subject
    assert found.subject.height == 0.4


def test_the_kind_is_chosen_over_the_whole_stretch_before_the_seconds_are_counted():
    mixed = [[person(0.3)]] * 2 + [[thing(0.5)]] * 2 + [[]] * 2
    (found,) = stills(features(["static"] * 12, mixed))
    assert found.subject is None
    seen = [[person(0.3)]] * 4 + [[thing(0.5)]] * 2
    (found,) = stills(features(["static"] * 12, seen))
    assert found.subject
    assert (found.subject.kind, found.subject.seen) == ("person", 0.667)


def test_one_second_with_a_passer_by_does_not_hide_an_object_seen_throughout():
    seen = [[thing(0.5)]] * 5 + [[thing(0.5), person(0.3)]]
    (found,) = stills(features(["static"] * 12, seen))
    assert found.subject
    assert found.subject.kind == "object"
    assert found.subject.seen == 1


def test_a_subject_seen_in_less_than_half_the_seconds_is_left_out():
    seen = [[person(0.3)], [], [], [], [], []]
    (found,) = stills(features(["static"] * 12, seen))
    assert found.subject is None


def scene(seed, back=(200, 180, 150), mix=1.0, tint=(0, 0, 0)):
    drawn = np.random.default_rng(seed)
    picture = np.full((36, 64, 3), back, np.float64)
    for _ in range(6):
        left, top = drawn.integers(0, 50), drawn.integers(0, 24)
        width, height = drawn.integers(6, 14), drawn.integers(5, 11)
        colour = drawn.integers(20, 90, 3)
        picture[top : top + height, left : left + width] = colour
    return (picture * mix + tint).clip(0, 255).astype(np.uint8)


def look(shot, clip, picture):
    return Look(shot=shot, clip=clip, picture=picture)


def test_a_blank_picture_has_no_framing_to_match():
    blank = np.zeros((36, 64, 3), np.uint8)
    pairs = same_framing_of(
        [look("c014_w01", "c014", blank), look("c021_w01", "c021", blank)], SETTINGS
    )
    assert pairs == []


def test_the_same_view_by_day_and_by_night_has_the_same_framing():
    night = scene(1, mix=0.4, tint=(0, 0, 40))
    pairs = same_framing_of(
        [look("c014_w02", "c014", scene(1)), look("c021_w01", "c021", night)],
        SETTINGS,
    )
    assert [(p.a, p.b) for p in pairs] == [("c014_w02", "c021_w01")]
    assert pairs[0].match > 0.8


def test_two_unrelated_busy_textures_do_not_have_the_same_framing():
    drawn = np.random.default_rng(1)

    def foliage():
        grain = cv2.GaussianBlur(
            drawn.normal(0, 1, (36, 64)).astype(np.float32), (0, 0), 1
        )
        grey = ((grain - grain.min()) / (grain.max() - grain.min()) * 255).astype(
            np.uint8
        )
        return np.repeat(grey[:, :, None], 3, axis=2)

    pairs = same_framing_of(
        [look("c014_w02", "c014", foliage()), look("c021_w01", "c021", foliage())],
        SETTINGS,
    )
    assert pairs == []


def test_a_different_view_does_not_have_the_same_framing():
    pairs = same_framing_of(
        [look("c014_w02", "c014", scene(1)), look("c021_w01", "c021", scene(2))],
        SETTINGS,
    )
    assert pairs == []


def test_the_clip_is_filtered_before_the_most_pairs_cut():
    few = FitsSettings(most_pairs=1)
    looks = [
        look("c001_w01", "c001", scene(1)),
        look("c002_w01", "c002", scene(1)),
        look("c003_w01", "c003", scene(2)),
        look("c004_w01", "c004", scene(2, mix=0.5)),
    ]
    assert len(same_framing_of(looks, few)) == 1
    (pair,) = same_framing_of(looks, few, "c004")
    assert pair.a == "c003_w01" and pair.b == "c004_w01"


def test_two_shots_of_one_clip_are_not_paired():
    pairs = same_framing_of(
        [look("c014_w01", "c014", scene(1)), look("c014_w02", "c014", scene(1))],
        SETTINGS,
    )
    assert pairs == []


def test_shots_of_another_shape_are_not_compared():
    wide = np.zeros((36, 80, 3), np.uint8)
    pairs = same_framing_of(
        [look("c014_w01", "c014", scene(1)), look("c021_w01", "c021", wide)],
        SETTINGS,
    )
    assert pairs == []


def flat(colour):
    return np.full((8, 8, 3), colour, np.uint8)


def test_a_dark_noisy_picture_has_no_framing_to_match():
    noisy = [
        np.clip(
            3 + np.random.default_rng(seed).normal(0, 2, (36, 64, 3)), 0, 255
        ).astype(np.uint8)
        for seed in (1, 2)
    ]
    pairs = same_framing_of(
        [look("c001_w01", "c001", noisy[0]), look("c002_w01", "c002", noisy[1])],
        SETTINGS,
    )
    assert pairs == []


def test_four_shots_of_one_colour_make_a_place_with_its_clip_count():
    looks = [
        look("c003_w01", "c003", flat((200, 120, 40))),
        look("c003_w02", "c003", flat((200, 120, 40))),
        look("c007_w01", "c007", flat((200, 120, 40))),
        look("c009_w03", "c009", flat((200, 120, 40))),
        look("c010_w01", "c010", flat((20, 40, 200))),
    ]
    (place,) = places_of(looks, SETTINGS)
    assert place.shots == ["c003_w01", "c003_w02", "c007_w01", "c009_w03"]
    assert place.clips == 3


def test_three_shots_of_one_colour_are_not_a_place():
    looks = [look(f"c00{n}_w01", f"c00{n}", flat((200, 120, 40))) for n in range(3)]
    assert places_of(looks, SETTINGS) == []


def made_song(peaks, beats=None):
    beats = beats if beats is not None else [n * 0.5 for n in range(20)]
    bars = [
        Bar(start=0, end=2, energy=0.1, band="low"),
        Bar(start=2, end=4, energy=0.5, band="high"),
        Bar(start=4, end=10, energy=0.3, band="mid"),
    ]
    song = Song(duration=10, beats=beats, downbeats=beats[::4], bars=bars)
    return song, Waveform(peaks_per_second=50, peaks=peaks)


def quiet(peaks, *stretches):
    for start, end in stretches:
        peaks[start:end] = [0.0] * (end - start)
    return peaks


def gaps_of(*stretches, settings=SETTINGS):
    song, wave = made_song(quiet([0.5] * 500, *stretches))
    return song_facts(song, wave, settings).gaps


def test_the_song_gives_tempo_and_beat_and_downbeats():
    song, wave = made_song([0.5] * 500)
    found = song_facts(song, wave, SETTINGS)
    assert (found.tempo, found.beat) == (120, 0.5)
    assert found.downbeats == song.downbeats
    assert found.loud_bars == [(2, 4)]


def test_a_song_with_one_beat_has_no_tempo():
    song, wave = made_song([0.5] * 500, beats=[1.0])
    found = song_facts(song, wave, SETTINGS)
    assert (found.tempo, found.beat) == (None, None)


def test_a_quiet_stretch_in_the_middle_is_a_gap():
    assert gaps_of((200, 225)) == [(4, 4.5)]


def test_quiet_stretches_in_the_fades_are_not_gaps():
    assert gaps_of((0, 25), (475, 500)) == []


def test_a_quiet_stretch_shorter_than_the_limit_is_not_a_gap():
    assert gaps_of((300, 305)) == []


def test_a_quiet_stretch_of_exactly_the_limit_is_a_gap():
    assert gaps_of((300, 310)) == [(6, 6.2)]


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    shutil.copy(FIXTURES / "two_scenes.mp4", folder.root)
    scan(folder)
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


@pytest.fixture
def analysed(folder):
    assert pmag("proxies").exit_code == 0
    assert pmag("analyse").exit_code == 0
    return folder


def test_fits_needs_the_shots_first(folder):
    assert "Fix: pmag analyse" in pmag("fits").stderr


def test_fits_json_lists_everything_and_says_what_is_missing(analysed):
    result = pmag("fits", "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    assert set(found) == {"stills", "same_framing", "places", "song", "missing"}
    assert found["song"] is None
    assert set(found["missing"]) == {"song", "cut_outs", "crossings"}


def test_fits_of_the_only_clip_is_all_of_it(analysed):
    everything = json.loads(pmag("fits", "--json").stdout)
    assert json.loads(pmag("fits", "--clip", "c001", "--json").stdout) == everything


def test_fits_refuses_a_clip_that_is_not_there(analysed):
    assert "isn't a clip" in pmag("fits", "--clip", "c099").stderr


def test_a_shot_of_a_file_that_is_gone_is_skipped(analysed):
    shots = project_folder(analysed) / "shots.json"
    data = json.loads(shots.read_text())
    gone = data["shots"][0]["id"]
    data["shots"][0]["file"] = "gone"
    shots.write_text(json.dumps(data))
    assert pmag("fits", "--json").exit_code == 0
    kept = {
        path.name.split("-")[0]
        for path in (analysed.state / "cache/fits").glob("*.npy")
    }
    assert kept == {each["id"] for each in data["shots"][1:]}
    assert gone not in kept


def test_the_text_output_names_what_is_missing(analysed):
    result = pmag("fits")
    assert result.exit_code == 0, result.stderr
    assert "Missing song: Run pmag song" in result.stdout


def test_the_text_output_of_a_one_beat_song_has_no_tempo(analysed):
    song, wave = made_song([0.5] * 500, beats=[1.0])
    song.save(project_folder(analysed) / "beats.json")
    wave.save(project_folder(analysed) / "waveform.json")
    result = pmag("fits")
    assert result.exit_code == 0, result.stderr
    assert "Song 0 gaps" in result.stdout


def test_the_text_output_names_the_light_of_a_still(analysed):
    result = pmag("fits")
    assert "light None" not in result.stdout
