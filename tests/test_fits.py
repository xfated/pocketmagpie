import json
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import every_page
from typer.testing import CliRunner

from pocketmagpie import cli, fits
from pocketmagpie.analyse import Features, Scores, Shots, load_shots
from pocketmagpie.cli import _still_facts, app
from pocketmagpie.colour import Tone
from pocketmagpie.cutouts import CutoutsReport, NoSubject, Of
from pocketmagpie.fits import (
    Crossing,
    FitSubject,
    Look,
    Still,
    _crossings_in,
    _look,
    _still_frames,
    places_of,
    same_framing_of,
    song_facts,
    still_cut_out,
    stills_of,
)
from pocketmagpie.framing import Subject
from pocketmagpie.motion import STEP_SECONDS
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import clips, ready_proxy
from pocketmagpie.reference import distance
from pocketmagpie.scan import scan
from pocketmagpie.scenes import colour_histogram
from pocketmagpie.sheets import first_frame
from pocketmagpie.song import Bar, Song, Waveform
from pocketmagpie.state import (
    FitsSettings,
    FolderSettings,
    HitsSettings,
    MotionSettings,
    open_folder,
)
from tests.test_motion import step

FIXTURES = Path(__file__).parent / "synthetic"
SETTINGS = FitsSettings()
BUSY = HitsSettings()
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


def test_a_still_run_of_exactly_the_limit_is_a_still_shot():
    (found,) = stills(features(["static"] * 6))
    assert (found.start, found.end) == (0, 3)


def test_a_still_shot_has_the_light_rounded_and_none_without_tones():
    (found,) = stills(features(["static"] * 12, light=0.123456))
    assert found.light == 0.123
    (found,) = stills(features(["static"] * 12).model_copy(update={"tones": []}))
    assert found.light is None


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


def test_a_subject_is_rounded_to_three_places():
    box = Subject(kind="person", box=(0.1234, 0.2345, 0.3, 0.4567))
    (found,) = stills(features(["static"] * 12, [[box]] * 6))
    assert found.subject
    assert found.subject.height == 0.457
    assert found.subject.centre == (0.273, 0.463)


def test_the_main_subject_is_the_one_with_the_most_area_not_the_tallest():
    wide = Subject(kind="object", box=(0.1, 0.5, 0.5, 0.2))
    tall = Subject(kind="object", box=(0.7, 0.2, 0.1, 0.3))
    (found,) = stills(features(["static"] * 12, [[tall, wide]] * 6))
    assert found.subject
    assert found.subject.height == 0.2


def test_a_subject_seen_in_exactly_half_the_seconds_is_kept():
    seen = [[person(0.3)]] * 3 + [[]] * 3
    (found,) = stills(features(["static"] * 12, seen))
    assert found.subject
    assert (found.subject.kind, found.subject.seen) == ("person", 0.5)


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
    assert pairs[0].match == 0.965


def test_pairs_are_listed_best_match_first_and_only_from_the_threshold():
    looks = [
        look("c001_w01", "c001", scene(1)),
        look("c002_w01", "c002", scene(1, mix=0.4, tint=(0, 0, 40))),
        look("c003_w01", "c003", scene(1)),
    ]
    exact = FitsSettings(same_framing=1)
    assert [(p.a, p.b, p.match) for p in same_framing_of(looks, exact)] == [
        ("c001_w01", "c003_w01", 1)
    ]
    found = same_framing_of(looks, SETTINGS)
    assert [(p.a, p.b) for p in found] == [
        ("c001_w01", "c003_w01"),
        ("c001_w01", "c002_w01"),
        ("c002_w01", "c003_w01"),
    ]
    assert found[0].match == 1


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


def test_places_are_listed_by_their_first_shot_and_split_at_the_colour_limit():
    red, blue = flat((200, 20, 20)), flat((20, 20, 200))
    looks = [
        look("c002_w01", "c002", blue),
        look("c003_w01", "c003", blue),
        look("c001_w01", "c001", red),
        look("c009_w01", "c009", red),
    ]
    two = FitsSettings(place_shots=2)
    assert [p.shots for p in places_of(looks, two)] == [
        ["c001_w01", "c009_w01"],
        ["c002_w01", "c003_w01"],
    ]
    apart = distance(colour_histogram(red), colour_histogram(blue))
    assert places_of(looks[1:3], FitsSettings(place_shots=2, same_place=apart)) == []
    assert places_of(looks[1:3], FitsSettings(place_shots=2, same_place=apart + 0.01))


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


def facts(song, wave, settings=SETTINGS, hits=(), busy=BUSY, start=0):
    return song_facts(song, wave, hits, settings, busy, 4, start)


def gaps_of(*stretches, settings=SETTINGS):
    song, wave = made_song(quiet([0.5] * 500, *stretches))
    return facts(song, wave, settings).gaps


def test_the_song_gives_tempo_and_beat_and_downbeats():
    song, wave = made_song([0.5] * 500)
    found = facts(song, wave)
    assert (found.tempo, found.beat) == (120, 0.5)
    assert found.downbeats == song.downbeats
    assert found.loud_bars == [(2, 4)]


def busy_of(*times, busy=BUSY, peaks=None, start=0):
    song, wave = made_song(peaks or [0.5] * 500)
    return facts(song, wave, hits=times, busy=busy, start=start).busy


def test_hits_a_step_or_two_apart_for_a_second_are_a_busy_stretch():
    [found] = busy_of(2, 2.125, 2.25, 2.5, 2.75, 3, 3.25, 3.5, 3.75, 4)
    assert (found.start, found.end, found.hits, found.level_db) == (2, 4, 10, 0)


def test_a_stretch_of_exactly_the_busy_seconds_and_busy_steps_is_busy():
    times = [2, 2.25, 2.5, 2.75, 3]
    assert len(busy_of(*times)) == 1
    assert busy_of(*times, busy=HitsSettings(busy_seconds=1.01)) == []
    assert busy_of(*times, busy=HitsSettings(busy_steps=1.99)) == []


def test_a_busy_stretch_has_the_level_of_its_peaks_against_the_median():
    peaks = [0.5] * 500
    peaks[100:200] = [1.0] * 100
    [found] = busy_of(2, 2.25, 2.5, 2.75, 3, peaks=peaks)
    assert found.level_db == 6.0


def test_a_busy_stretch_is_in_reel_seconds_and_its_level_is_read_from_the_song_time():
    peaks = [0.5] * 500
    peaks[100:200] = [1.0] * 100
    [found] = busy_of(0, 0.25, 0.5, 0.75, 1, peaks=peaks, start=2)
    assert (found.start, found.end, found.level_db) == (0, 1, 6.0)


def test_two_beats_are_enough_for_a_tempo_and_a_beat_rounded_to_three_places():
    song, wave = made_song([0.5] * 500, beats=[0, 0.1237])
    found = facts(song, wave)
    assert (found.tempo, found.beat) == (485.0, 0.124)


def test_a_song_with_one_beat_has_no_tempo():
    song, wave = made_song([0.5] * 500, beats=[1.0])
    found = facts(song, wave)
    assert (found.tempo, found.beat) == (None, None)


def test_a_quiet_stretch_in_the_middle_is_a_gap():
    assert gaps_of((200, 225)) == [(4, 4.5)]


def test_gap_times_are_rounded_to_three_places():
    peaks = quiet([0.5] * 300, (100, 112))
    song, _ = made_song(peaks)
    wave = Waveform(peaks_per_second=30, peaks=peaks)
    assert facts(song, wave).gaps == [(3.333, 3.733)]


def test_every_quiet_stretch_between_the_fades_is_a_gap():
    assert gaps_of((50, 75), (200, 225), (425, 450)) == [
        (1, 1.5),
        (4, 4.5),
        (8.5, 9),
    ]


def test_a_stretch_is_quiet_by_the_decibels_below_the_median():
    just_below, just_above = 0.1 - 0.001, 0.1 + 0.001
    song, _ = made_song([])
    for level, expected in ((just_below, 1), (0.1, 0), (just_above, 0)):
        peaks = [1.0] * 500
        peaks[200:225] = [level] * 25
        wave = Waveform(peaks_per_second=50, peaks=peaks)
        assert len(facts(song, wave).gaps) == expected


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


@pytest.fixture(autouse=True)
def on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")


@pytest.fixture(scope="module")
def analysed_trip(shared_template):
    def build(root):
        shutil.copy(FIXTURES / "two_scenes.mp4", root)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(sys, "platform", "linux")
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            scan(open_folder(root))
            assert pmag("proxies").exit_code == 0
            assert pmag("analyse").exit_code == 0

    return shared_template("fits", build)


@pytest.fixture
def analysed(tmp_path, analysed_trip):
    return open_folder(shutil.copytree(analysed_trip, tmp_path / "Trip"))


def test_fits_needs_the_shots_first(folder):
    assert "Fix: pmag analyse" in pmag("fits").stderr


def test_fits_json_lists_everything_and_says_what_is_missing(analysed, monkeypatch):
    result = pmag("fits", "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    assert set(found) == {
        "stills",
        "crossings",
        "same_framing",
        "places",
        "song",
        "missing",
    }
    assert found["song"] is None
    assert set(found["missing"]) == {"song", "cut_outs"}


def test_busy_scenery_is_unknown_without_a_mac(analysed):
    found = json.loads(pmag("fits", "--json").stdout)
    assert all(each["busy_scenery"] is None for each in found["stills"])


def test_fits_of_the_only_clip_is_all_of_it(analysed):
    everything = json.loads(pmag("fits", "--json").stdout)
    assert json.loads(pmag("fits", "--clip", "c001", "--json").stdout) == everything


def test_the_stills_and_crossings_of_a_big_folder_come_whole(analysed, monkeypatch):
    names = [f"c{number}" for number in range(400)]
    still = Still(clip="", start=0, end=3, subject=None, light=0.5)
    crossing = Crossing(
        clip="", start=1, end=2, entry="left", exit="right", widest=1.5, cover=0.9
    )
    many = {
        "stills": [still.model_copy(update={"clip": name}) for name in names],
        "crossings": [crossing.model_copy(update={"clip": name}) for name in names],
    }
    whole = fits.clip_fits(analysed, None).model_copy(update=many)
    monkeypatch.setattr(cli, "clip_fits", lambda *_: whole)
    pages = every_page("fits")
    for each in many:
        assert [row["clip"] for page in pages for row in page[each]] == names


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


def test_the_text_output_names_what_is_missing(analysed, monkeypatch):
    result = pmag("fits")
    assert result.exit_code == 0, result.stderr
    assert "Missing song: Run pmag song" in result.stdout


def test_the_text_output_of_a_one_beat_song_has_no_tempo(analysed, monkeypatch):
    song, wave = made_song([0.5] * 500, beats=[1.0])
    song.save(project_folder(analysed) / "beats.json")
    wave.save(project_folder(analysed) / "waveform.json")
    monkeypatch.setattr(fits, "reel_onsets", lambda folder, start: [])
    result = pmag("fits")
    assert result.exit_code == 0, result.stderr
    assert "Song 0 gaps, 0 busy stretches" in result.stdout
    assert "Missing song" not in result.stdout
    assert "Missing cut_outs" in result.stdout


def test_a_still_shot_is_described_by_its_subject_and_light():
    subject = FitSubject(kind="person", seen=1, height=0.4, centre=(0.5, 0.5))
    still = Still(clip="c001", start=0, end=4, subject=subject, light=0.25)
    assert _still_facts(still) == "  person height 0.4  light 0.25"
    assert _still_facts(still.model_copy(update={"subject": None})) == "  light 0.25"
    assert _still_facts(still.model_copy(update={"light": 0})) == (
        "  person height 0.4  light 0"
    )
    assert _still_facts(still.model_copy(update={"subject": None, "light": None})) == ""


@pytest.fixture
def three_clips(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    for name in ("two_scenes", "landscape", "wide"):
        shutil.copy(FIXTURES / f"{name}.mp4", folder.root)
    scan(folder)
    assert pmag("proxies").exit_code == 0
    assert pmag("analyse").exit_code == 0
    return folder


def test_a_look_is_the_middle_frame_of_the_shot_in_rgb_and_is_cached(three_clips):
    shots = load_shots(three_clips).shots
    files = {file.id: file for file in clips(three_clips)}
    shot = shots[0]
    file = files[shot.file]
    found = _look(three_clips, shot, file, SETTINGS)
    assert (found.shot, found.clip) == (shot.id, str(file.clip))
    width, height = found.picture.shape[1], found.picture.shape[0]
    middle = first_frame(
        ready_proxy(three_clips, file),
        (shot.in_ + shot.out) / 2,
        ["-vf", f"scale={width}:{height}:flags=area"],
        (width, height),
        pix_fmt="rgb24",
    )
    assert np.array_equal(found.picture, middle)
    assert np.array_equal(_look(three_clips, shot, file, SETTINGS).picture, middle)
    assert len(list((three_clips.state / "cache/fits").glob("*.npy"))) == 1


def test_a_look_is_made_again_when_the_size_or_the_shot_changes(three_clips):
    shots = load_shots(three_clips).shots
    shot = shots[0]
    file = {each.id: each for each in clips(three_clips)}[shot.file]
    _look(three_clips, shot, file, SETTINGS)
    small = _look(three_clips, shot, file, FitsSettings(look_edge=32))
    assert max(small.picture.shape) == 32
    _look(three_clips, shot.model_copy(update={"out": shot.in_ + 1}), file, SETTINGS)
    assert len(list((three_clips.state / "cache/fits").glob("*.npy"))) == 3


def test_fits_of_a_clip_keeps_only_what_that_clip_has(three_clips, monkeypatch):
    pictures = {"c001": scene(1), "c002": scene(1), "c003": flat((10, 10, 10))}
    monkeypatch.setattr(
        fits,
        "_look",
        lambda folder, shot, file, settings: Look(
            shot=shot.id, clip=str(file.clip), picture=pictures[str(file.clip)]
        ),
    )
    FolderSettings(fits=FitsSettings(place_shots=2)).save(
        three_clips.state / "folder.json"
    )

    def found(*clip):
        return json.loads(pmag("fits", "--json", *clip).stdout)

    everything = found()
    assert [(s["clip"], s["start"], s["end"]) for s in everything["stills"]] == [
        ("c002", 0, 6)
    ]
    assert [(p["a"], p["b"]) for p in everything["same_framing"]] == [
        ("c001_w01", "c002_w01")
    ]
    assert [p["shots"] for p in everything["places"]] == [["c001_w01", "c002_w01"]]
    first = found("--clip", "c001")
    assert first["stills"] == []
    assert first["same_framing"] == everything["same_framing"]
    assert first["places"] == everything["places"]
    third = found("--clip", "c003")
    assert (third["stills"], third["same_framing"], third["places"]) == ([], [], [])
    assert found("--clip", "c002")["stills"] == everything["stills"]


def fake_cutouts(monkeypatch, asked, box=(0.4, 0.3, 0.2, 0.5)):
    def report(folder, clip, start, end, target):
        of = target.of
        asked.append((clip, start, end, of, target.at))
        return CutoutsReport(
            clip=clip,
            start=start,
            end=end,
            of=of,
            frames=9,
            fps=3,
            empty_share=0.04,
            filled=1,
            jump=None,
            cover=0.2,
            box=box,
            path="",
        )

    picture = np.zeros((36, 64, 3), np.uint8)
    picture[5:30, 44:60] = 255
    monkeypatch.setattr(fits, "clip_cutouts", report)
    monkeypatch.setattr(fits, "_frame", lambda folder, file, time, edge: picture)


def a_still(subject=None, start=2, end=12):
    return Still(clip="c001", start=start, end=end, subject=subject, light=0.4)


A_PERSON = FitSubject(kind="person", seen=1, height=0.5, centre=(0.5, 0.5))


def cut_out_of(folder, monkeypatch, still, **fake):
    asked = []
    fake_cutouts(monkeypatch, asked, **fake)
    (file,) = clips(folder)
    return still_cut_out(folder, file, still, SETTINGS), asked


def test_a_cut_out_fact_asks_for_the_middle_seconds_of_the_still(folder, monkeypatch):
    _, asked = cut_out_of(folder, monkeypatch, a_still(A_PERSON))
    assert asked == [("c001", 5.5, 8.5, Of.people, None)]


def test_a_cut_out_fact_has_the_matte_share_the_cover_and_the_box(folder, monkeypatch):
    found, _ = cut_out_of(folder, monkeypatch, a_still(A_PERSON))
    cut_out = found.cut_out
    assert (cut_out.matte_share, cut_out.cover, cut_out.box) == (
        0.96,
        0.2,
        (0.4, 0.3, 0.2, 0.5),
    )


def test_the_free_sides_are_listed_with_their_share_and_edge_detail(
    folder, monkeypatch
):
    found, _ = cut_out_of(folder, monkeypatch, a_still(A_PERSON))
    above, left, right = found.cut_out.free
    assert [(each.side, each.share) for each in (above, left, right)] == [
        ("above", 0.3),
        ("left", 0.4),
        ("right", 0.4),
    ]
    assert left.detail == 0
    assert 0 < above.detail < right.detail


def test_a_side_below_the_free_share_is_not_listed(folder, monkeypatch):
    found, _ = cut_out_of(folder, monkeypatch, a_still(end=4), box=(0.1, 0.1, 0.5, 0.5))
    assert [each.side for each in found.cut_out.free] == ["right"]


def test_a_cut_out_of_a_thing_when_the_subject_is_not_a_person(folder, monkeypatch):
    _, asked = cut_out_of(folder, monkeypatch, a_still(end=4))
    assert asked == [("c001", 2, 4, Of.things, None)]


def refusing(monkeypatch, *refused):
    asked = []
    fake_cutouts(monkeypatch, asked)
    works = fits.clip_cutouts

    def clip_cutouts(folder, clip, start, end, target):
        if target.of in refused:
            raise NoSubject("No clear subject in c001 2-4 s.")
        return works(folder, clip, start, end, target)

    monkeypatch.setattr(fits, "clip_cutouts", clip_cutouts)


@pytest.mark.parametrize("subject", [None, A_PERSON])
def test_busy_scenery_has_no_cut_out_and_says_so(folder, monkeypatch, subject):
    refusing(monkeypatch, Of.people, Of.things)
    (file,) = clips(folder)
    found = still_cut_out(folder, file, a_still(subject, end=4), SETTINGS)
    assert found.cut_out is None
    assert found.busy_scenery is True


def test_a_person_without_a_people_matte_is_cut_out_as_a_thing(folder, monkeypatch):
    refusing(monkeypatch, Of.people)
    (file,) = clips(folder)
    found = still_cut_out(folder, file, a_still(A_PERSON, end=4), SETTINGS)
    assert found.cut_out.of == Of.things
    assert found.busy_scenery is False


def lavfi_clip(path, graph, *codec):
    subprocess.run(
        [shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", graph, *codec]
        + ["-y", path],
        check=True,
    )
    return path


def sliding(path, x, size=40, rate=12):
    graph = (
        f"color=c=gray:s=128x72:r={rate}:d=3[back];"
        f"color=c=white:s={size}x{size}:r={rate}:d=3[box];"
        f"[back][box]overlay=x='{x}':y=10"
    )
    return lavfi_clip(path, graph)


def crossings_of_clip(path, settings=SETTINGS):
    frames = _still_frames(path, 0, 3, (64, 36), settings.crossing_fps)
    return _crossings_in(frames, "c001", 0, settings)


def test_frames_are_read_at_their_own_times(tmp_path):
    clip = tmp_path / "numbered.mp4"
    graph = "color=s=32x18:r=30:d=2,format=gray,geq=lum='N*4'"
    lavfi_clip(clip, graph, "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p")
    frames = _still_frames(clip, 0.5, 1.5, (32, 18), 6)
    numbers = [round(float(each.mean()) / 4) for each in frames]
    assert numbers == pytest.approx([15, 20, 25, 30, 35, 40], abs=1)


def test_a_box_sliding_across_a_still_clip_is_a_crossing(tmp_path):
    clip = sliding(tmp_path / "slide.mp4", "-40+t*60")
    (found,) = crossings_of_clip(clip)
    assert (found.clip, found.entry, found.exit) == ("c001", "left", "right")


def test_a_box_that_enters_and_leaves_on_one_side_is_not_a_crossing(tmp_path):
    clip = sliding(tmp_path / "back.mp4", "-40+60*t*(2-t)")
    assert crossings_of_clip(clip) == []


def test_noise_only_has_no_crossing():
    noise = np.random.default_rng(2).integers(100, 106, (18, 36, 64), np.uint8)
    assert _crossings_in(noise, "c001", 0, SETTINGS) == []


def boxes_in_frames(paths, size=12, tall=24, shift=None):
    frames = np.full((len(paths[0]), 36, 64), 100, np.int16)
    for path in paths:
        for number, left in enumerate(path):
            frames[number, 4 : 4 + tall, max(left, 0) : max(left + size, 0)] = 220
    if shift:
        frames += np.array(shift, np.int16)[:, None, None]
    return frames.astype(np.uint8)


def test_a_box_that_stands_in_the_frame_for_most_of_the_run_still_crosses():
    positions = (
        [-12 + 8 * n for n in range(7)] + [44] * 20 + [44 + 8 * n for n in range(1, 8)]
    )
    (found,) = _crossings_in(boxes_in_frames([positions]), "c001", 0, SETTINGS)
    assert (found.entry, found.exit) == ("left", "right")


def test_a_change_of_exposure_larger_than_the_level_does_not_hide_a_crossing():
    positions = [-12 + 8 * n for n in range(14)]
    shift = [0] * 3 + [-40] * 8 + [0] * 3
    frames = boxes_in_frames([positions], shift=shift)
    (found,) = _crossings_in(frames, "c001", 0, SETTINGS)
    assert (found.entry, found.exit) == ("left", "right")


def test_other_movement_in_the_box_columns_does_not_add_to_its_cover():
    positions = [-12 + 8 * n for n in range(14)]
    frames = boxes_in_frames([positions], tall=10)
    frames[::2, 30:36, 28:32] = 220
    assert _crossings_in(frames, "c001", 0, FitsSettings(crossing_cover=0.3)) == []


def test_a_run_of_fewer_than_two_frames_has_no_crossing():
    frames = boxes_in_frames([[10, 20]])
    assert _crossings_in(frames[:0], "c001", 0, SETTINGS) == []
    assert _crossings_in(frames[:1], "c001", 0, SETTINGS) == []


def test_an_object_wider_than_half_the_frame_is_widest_while_it_is_whole():
    frames = boxes_in_frames([[-45 + 8 * n for n in range(14)]], size=45)
    (found,) = _crossings_in(frames, "c001", 0, SETTINGS)
    assert 1 <= found.widest <= 3.5


def test_an_object_that_jumps_most_of_the_frame_between_frames_still_crosses():
    frames = boxes_in_frames([[-30, 8, 28, 46, 80]], size=14)
    (found,) = _crossings_in(frames, "c001", 0, SETTINGS)
    assert (found.entry, found.exit) == ("left", "right")
    assert (found.start, found.end) == pytest.approx((1 / 6, 4 / 6), abs=0.001)


def test_an_object_seen_for_one_frame_is_not_a_crossing():
    frames = boxes_in_frames([[-30, -30, 24, -30, -30]], size=14)
    assert _crossings_in(frames, "c001", 0, SETTINGS) == []


def test_two_objects_crossing_in_opposite_directions_are_both_found():
    frames = boxes_in_frames(
        [[-12 + 8 * n for n in range(14)], [64 - 8 * n for n in range(14)]]
    )
    found = _crossings_in(frames, "c001", 0, SETTINGS)
    assert sorted((each.entry, each.exit) for each in found) == [
        ("left", "right"),
        ("right", "left"),
    ]


def test_an_object_leaving_by_an_edge_as_another_enters_there_are_two_crossings():
    leaving = [-12 + 8 * n for n in range(16)]
    entering = [80] * 8 + [64 - 8 * n for n in range(1, 9)]
    found = _crossings_in(boxes_in_frames([leaving, entering]), "c001", 0, SETTINGS)
    assert sorted((each.entry, each.exit) for each in found) == [
        ("left", "right"),
        ("right", "left"),
    ]


@pytest.mark.parametrize(
    ("follower", "crossed"),
    [
        ([-68 + 8 * n for n in range(18)], ("left", "right")),
        ([104 - 8 * n for n in range(18)], ("right", "left")),
    ],
    ids=["same direction", "opposite directions"],
)
def test_boxes_in_the_frame_together_for_a_while_are_both_found(follower, crossed):
    leader = [-28 + 8 * n for n in range(18)]
    frames = boxes_in_frames([leader, follower], size=20, tall=32)
    found = _crossings_in(frames, "c001", 0, SETTINGS)
    assert sorted((each.entry, each.exit) for each in found) == sorted(
        [("left", "right"), crossed]
    )


def tiles_that_change_bottom_to_top_and_stay():
    rng = np.random.default_rng(1)
    grey = np.kron(rng.integers(60, 120, (3, 3)), np.ones((12, 22), int))[:36, :64]
    colour = grey + np.kron(rng.choice([-50, 50], (3, 3)), np.ones((12, 22)))[:36, :64]
    frames = np.repeat(grey[None], 30, 0)
    for row, at in ((2, 6), (1, 12), (0, 18)):
        frames[at:, row * 12 : (row + 1) * 12] = colour[row * 12 : (row + 1) * 12]
    return frames.astype(np.uint8)


def test_tiles_that_change_one_after_another_and_stay_are_not_a_crossing():
    frames = tiles_that_change_bottom_to_top_and_stay()
    assert _crossings_in(frames, "c001", 0, SETTINGS) == []


def textured_background():
    rng = np.random.default_rng(1)
    return np.kron(rng.integers(40, 150, (6, 8)), np.ones((6, 8), int))


def paint_box(frame, left, width, top=0, bottom=36):
    frame[top:bottom, max(left, 0) : max(min(left + width, 64), 0)] = 220


def passer_over_a_flickering_bottom_strip():
    frames = np.repeat(textured_background()[None], 18, 0)
    for number, frame in enumerate(frames):
        paint_box(frame, -20 + 6 * (number - 2), 20, top=10, bottom=32)
        if number % 3:
            frame[-4:] += 70
    return frames.astype(np.uint8)


def test_a_passer_over_a_flickering_strip_along_the_bottom_edge_is_a_crossing():
    frames = passer_over_a_flickering_bottom_strip()
    found = _crossings_in(frames, "c001", 0, SETTINGS)
    assert [(each.entry, each.exit) for each in found] == [("left", "right")]


def test_a_slow_passer_wider_than_the_frame_is_one_crossing_widest_over_all_of_it():
    frames = np.repeat(textured_background()[None], 18, 0)
    lefts = [-90 + 14 * (number - 2) for number in range(len(frames))]
    for frame, left in zip(frames, lefts):
        paint_box(frame, left, 90)
    (found,) = _crossings_in(frames.astype(np.uint8), "c001", 0, SETTINGS)
    assert (found.entry, found.exit) == ("left", "right")
    widest = lefts[round(found.widest * SETTINGS.crossing_fps)]
    assert widest <= 0 and widest + 90 >= 64


def test_a_passer_is_a_crossing_after_a_real_step_of_light():
    positions = [-12 + 8 * n for n in range(14)]
    frames = boxes_in_frames([positions], shift=[0] * 6 + [-40] * 8)
    (found,) = _crossings_in(frames, "c001", 0, SETTINGS)
    assert (found.entry, found.exit) == ("left", "right")


def test_a_crossing_is_found_once_and_read_from_the_cache_after(folder, monkeypatch):
    (file,) = clips(folder)
    asked = []
    monkeypatch.setattr(fits, "ready_proxy", lambda folder, file: None)

    def frames(*args):
        asked.append(args)
        return boxes_in_frames([[-12 + 8 * n for n in range(14)]])

    monkeypatch.setattr(fits, "_still_frames", frames)
    still = Still(clip="c001", start=0, end=2.5, subject=None, light=None)
    first = fits._crossings(folder, file, still, SETTINGS)
    assert first == fits._crossings(folder, file, still, SETTINGS)
    assert len(asked) == 1


def test_a_crossing_is_timed_from_the_first_frame_read_not_the_still_start(
    folder, monkeypatch
):
    (file,) = clips(folder)
    monkeypatch.setattr(fits, "ready_proxy", lambda folder, file: None)
    frames = boxes_in_frames([[-12 + 8 * n for n in range(14)]])
    monkeypatch.setattr(fits, "_still_frames", lambda *args: frames)
    still = Still(clip="c001", start=0.45, end=3, subject=None, light=None)
    (found,) = fits._crossings(folder, file, still, FitsSettings(crossing_fps=5))
    assert found.start == pytest.approx(0.8, abs=0.001)


def test_the_text_output_shows_the_cut_out_and_the_crossing(folder, monkeypatch):
    cut = fits.CutOut(
        of="things",
        start=1.25,
        end=4.125,
        matte_share=0.96,
        cover=0.2,
        box=(0.4, 0.3, 0.2, 0.5),
        free=[fits.FreeSide(side="above", share=0.3, detail=0.01)],
    )
    still = a_still(end=6).model_copy(update={"cut_out": cut})
    busy = a_still().model_copy(update={"busy_scenery": True})
    crossing = fits.Crossing(
        clip="c001", start=1, end=3, entry="left", exit="right", widest=2, cover=0.5
    )
    monkeypatch.setattr(
        "pocketmagpie.cli.clip_fits",
        lambda folder, clip: fits.Fits(
            stills=[still, busy],
            crossings=[crossing],
            same_framing=[],
            places=[],
            song=None,
            missing={},
        ),
    )
    text = pmag("fits").stdout
    assert (
        "Cut-out of things 1.25-4.125 s  matte 0.96  cover 0.2  free above 0.3" in text
    )
    assert "Cut-out: busy scenery, no matte" in text
    assert "Crossing c001  1-3 s  left to right  widest at 2 s  cover 0.5" in text


@pytest.fixture
def two_clips(folder):
    shutil.copy(FIXTURES / "wide.mp4", folder.root)
    scan(folder)
    assert [file.clip for file in clips(folder)] == ["c001", "c002"]
    return folder


def test_stills_skip_a_left_out_clip_unless_it_is_named(two_clips, monkeypatch):
    asked = []

    def stills_of_each(clip, features, motion, settings):
        asked.append(clip)
        return []

    monkeypatch.setattr(fits, "stills_of", stills_of_each)
    monkeypatch.setattr(fits, "clip_features", lambda folder, file: None)
    monkeypatch.setattr(fits, "_song", lambda folder, settings: None)
    Shots(shots=[], lengths={}).save(project_folder(two_clips) / "shots.json")
    assert pmag("set", "exclude_clips=c002").exit_code == 0

    fits.clip_fits(two_clips, None)
    assert asked == ["c001"]
    asked.clear()
    fits.clip_fits(two_clips, "c002")
    assert asked == ["c002"]
