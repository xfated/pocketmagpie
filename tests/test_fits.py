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
from pocketmagpie.scan import scan
from pocketmagpie.song import Bar, Song, Waveform
from pocketmagpie.state import FitsSettings, MotionSettings, open_folder
from tests.test_motion import step

FIXTURES = Path(__file__).parent / "synthetic"
SETTINGS = FitsSettings()
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def features(moves, subjects=(), light=0.4):
    steps = [step(n / 2, move) for n, move in enumerate(moves)]
    seconds = len(moves) // 2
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


def stills(made):
    return stills_of("c014", made, MotionSettings(), SETTINGS)


def test_a_clip_still_for_long_enough_is_a_still_shot():
    made = features(["static"] * 12 + ["pan_left"] * 4)
    (found,) = stills(made)
    assert (found.clip, found.start, found.end, found.length) == ("c014", 0, 6, 6)
    assert found.light == 0.4
    assert found.subject is None


def test_a_short_still_run_is_not_listed():
    assert stills(features(["static"] * 4 + ["pan_left"] * 4 + ["static"] * 4)) == []


def test_the_subject_of_a_still_shot_is_the_median_of_the_seconds_it_is_seen():
    seen = [[person(0.3 + n * 0.01)] for n in range(5)]
    (found,) = stills(features(["static"] * 12, [*seen, []]))
    assert found.subject
    assert found.subject.kind == "person"
    assert found.subject.count == 1
    assert found.subject.seen == pytest.approx(0.833, abs=0.001)
    assert found.subject.height == 0.4
    assert found.subject.centre == pytest.approx((0.5, 0.52), abs=0.001)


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


def test_the_same_view_by_day_and_by_night_has_the_same_framing():
    night = scene(1, mix=0.4, tint=(0, 0, 40))
    pairs = same_framing_of(
        [look("c014_w02", "c014", scene(1)), look("c021_w01", "c021", night)],
        SETTINGS,
    )
    assert [(p.a, p.b) for p in pairs] == [("c014_w02", "c021_w01")]
    assert pairs[0].match > 0.8


def test_a_different_view_does_not_have_the_same_framing():
    pairs = same_framing_of(
        [look("c014_w02", "c014", scene(1)), look("c021_w01", "c021", scene(2))],
        SETTINGS,
    )
    assert pairs == []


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


def made_song(peaks):
    beats = [n * 0.5 for n in range(20)]
    bars = [
        Bar(start=0, end=2, energy=0.1, band="low"),
        Bar(start=2, end=4, energy=0.5, band="high"),
        Bar(start=4, end=10, energy=0.3, band="mid"),
    ]
    song = Song(duration=10, beats=beats, downbeats=beats[::4], bars=bars)
    return song, Waveform(peaks_per_second=50, peaks=peaks)


def test_the_song_gives_tempo_loud_bars_and_gaps_but_not_in_the_fades():
    peaks = [0.5] * 500
    peaks[:25] = [0.0] * 25
    peaks[200:225] = [0.0] * 25
    peaks[300:305] = [0.0] * 5
    song, wave = made_song(peaks)
    found = song_facts(song, wave, SETTINGS)
    assert (found.tempo, found.beat, found.sixteenth) == (120, 0.5, 0.125)
    assert found.downbeats == song.downbeats
    assert found.loud_bars == [(2, 4)]
    assert [(gap.start, gap.end) for gap in found.gaps] == [(4, 4.5)]


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    shutil.copy(FIXTURES / "two_scenes.mp4", folder.root)
    scan(folder)
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


def test_fits_needs_the_shots_and_then_lists_what_the_clips_allow(folder):
    assert "Fix: pmag analyse" in pmag("fits").stderr
    assert pmag("proxies").exit_code == 0
    assert pmag("analyse").exit_code == 0
    result = pmag("fits", "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    assert set(found) == {"still", "same_framing", "places", "song", "missing"}
    assert found["song"] is None
    assert "pmag song" in found["missing"]["song"]
    assert "cut_outs" in found["missing"] and "crossings" in found["missing"]
    assert json.loads(pmag("fits", "--clip", "c001", "--json").stdout) == found
    assert "isn't a clip" in pmag("fits", "--clip", "c099").stderr
    assert pmag("fits").exit_code == 0
