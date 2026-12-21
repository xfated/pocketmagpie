import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from helpers import blue_strip_photo, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.scan import library, scan
from pocketmagpie.sound import timeline
from pocketmagpie.sound.timeline import (
    AppleSoundAnalysis,
    Window,
    events,
    loudness,
    parse_loudness,
    per_second,
    sound_timeline,
)
from pocketmagpie.state import Config, UserError, config_path, open_folder
from pocketmagpie.tools import run_tool

GROUPS = {"laughter": ["laughter", "giggling"], "music": ["music"]}


class Fake:
    name = "fake"
    version = "1"

    def __init__(self):
        self.calls = 0
        self.tags: list[bytes] = []

    def check_ready(self):
        pass

    def classify(self, wav):
        self.calls += 1
        self.tags.append(
            run_tool(
                *("ffprobe", "-show_entries", "format_tags", "-of", "csv=p=0"), wav
            )
        )
        return [
            Window(0, 1, {"laughter": 0.9}),
            Window(1, 2, {"music": 0.6}),
            Window(2, 3, {"music": 0.2}),
        ]


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 160)
    open_folder(made)
    return made


@pytest.fixture
def folder(tmp_path, monkeypatch, trip):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def test_loudness_has_one_value_a_second_from_real_ffmpeg(tmp_path):
    wav = tmp_path / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=2.5", str(wav)],
        check=True,
    )
    found = loudness(wav, tmp_path, 2.5)
    assert len(found) == 3
    assert all(-30 < each < -10 for each in found)


def test_parse_loudness_keeps_the_loudest_value_of_each_second_and_null_for_silence():
    text = (
        "frame:0    pts:4800    pts_time:0.1\nlavfi.r128.M=-30.040000\n"
        "frame:1    pts:9600    pts_time:0.2\nlavfi.r128.M=-12.340000\n"
        "frame:9    pts:48000    pts_time:1.0\nlavfi.r128.M=-inf\n"
        "frame:10   pts:52800    pts_time:1.1\nlavfi.r128.M=-70.000000\n"
        "frame:20   pts:96000    pts_time:2.0\nlavfi.r128.M=-20.000000\n"
    )
    assert parse_loudness(text) == [-12.3, None, -20.0]


def test_a_second_takes_the_highest_window_and_the_highest_identifier_of_its_group():
    windows = [
        Window(0, 1.5, {"laughter": 0.4, "giggling": 0.7, "music": 0.1}),
        Window(1, 2.5, {"laughter": 0.5, "music": 0.3}),
    ]
    found = per_second(windows, 3, GROUPS)
    assert found["laughter"] == [0.7, 0.7, 0.5]
    assert found["music"] == [0.1, 0.3, 0.3]


def test_events_merge_seconds_above_the_threshold_and_clip_to_the_part_shown():
    scores = {"laughter": [0.6, 0.9, 0.2, 0.7, 0.8], "music": [0.0] * 5}
    assert events(scores, 0.5, 0, 4.5, 4.5) == [
        timeline.Event(label="laughter", start=0, end=2, peak=0.9),
        timeline.Event(label="laughter", start=3, end=4.5, peak=0.8),
    ]
    assert events(scores, 0.5, 1.5, 3.5, 4.5) == [
        timeline.Event(label="laughter", start=1.5, end=2, peak=0.9),
        timeline.Event(label="laughter", start=3, end=3.5, peak=0.7),
    ]


def test_each_clip_is_heard_once(folder):
    fake = Fake()
    first = sound_timeline(folder, "c002", 0, None, 0.5, fake)
    second = sound_timeline(folder, "c002", 0, None, 0.5, fake)
    assert (fake.calls, first.heard, second.heard) == (1, True, False)
    assert first.events == second.events
    assert [e.label for e in first.events] == ["laughter", "music"]


def test_a_clip_without_sound_is_not_classified(folder):
    fake = Fake()
    found = sound_timeline(folder, "c001", 0, None, 0.5, fake)
    assert (found.loudness, found.events, fake.calls) == ([], [], 0)


def test_the_extracted_sound_has_no_metadata_and_is_removed(folder):
    fake = Fake()
    sound_timeline(folder, "c002", 0, None, 0.5, fake)
    [tags] = fake.tags
    assert len(tags.splitlines()) == 1
    assert tags.startswith(b"Lavf")
    assert list((folder.state / "cache/sounds").glob("work-*")) == []


def test_the_original_is_unchanged(folder):
    path = folder.root / "b.mov"
    before = hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns
    sound_timeline(folder, "c002", 0, None, 0.5, Fake())
    after = hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns
    assert before == after


def test_a_start_after_the_end_names_the_length(folder):
    with pytest.raises(UserError, match="c002 is .* s long"):
        sound_timeline(folder, "c002", 9, None, 0.5, Fake())


def test_a_start_equal_to_the_end_is_refused(folder):
    with pytest.raises(UserError, match="no sound from 1 to 1 s"):
        sound_timeline(folder, "c002", 1, 1, 0.5, Fake())


def test_a_classifier_that_hears_nothing_in_a_clip_with_sound_is_not_cached(folder):
    class Deaf(Fake):
        def classify(self, wav):
            return []

    with pytest.raises(UserError, match="heard nothing"):
        sound_timeline(folder, "c002", 0, None, 0.5, Deaf())
    assert not list((folder.state / "cache/sounds").glob("*.json"))


def test_a_clip_shorter_than_a_window_may_be_heard_as_nothing(folder):
    class Deaf(Fake):
        def classify(self, wav):
            return []

    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "sine=d=0.5",
        "-f",
        "lavfi",
        "-i",
        "color=d=0.5",
        folder.root / "d.mp4",
    )
    scan(folder)
    assert sound_timeline(folder, "c003", 0, None, 0.5, Deaf()).events == []


def test_changing_the_groups_or_silence_level_hears_the_clip_again(folder, monkeypatch):
    fake = Fake()
    sound_timeline(folder, "c002", 0, None, 0.5, fake)
    monkeypatch.setattr(timeline, "SILENCE_LUFS", -60)
    sound_timeline(folder, "c002", 0, None, 0.5, fake)
    monkeypatch.setitem(timeline.GROUPS, "music", ("music", "singing"))
    sound_timeline(folder, "c002", 0, None, 0.5, fake)
    assert fake.calls == 3


def test_a_clip_says_whether_it_has_a_sound_track(folder):
    assert not sound_timeline(folder, "c001", 0, None, 0.5, Fake()).has_sound
    assert sound_timeline(folder, "c002", 0, None, 0.5, Fake()).has_sound


def test_plain_output_says_when_there_is_no_sound_track(folder, monkeypatch):
    monkeypatch.setitem(timeline.CLASSIFIERS, "fake", lambda: Fake())
    Config(active_folder=folder.root, sound_classifier="fake").save(config_path())
    result = CliRunner().invoke(app, ["sound-timeline", "c001"])
    assert "No sound track." in result.stdout
    assert "Loudness" not in result.stdout


def test_the_apple_classifier_needs_a_mac(monkeypatch):
    monkeypatch.setattr(timeline.sys, "platform", "linux")
    with pytest.raises(UserError, match="need a Mac"):
        AppleSoundAnalysis().check_ready()


def test_cli_json_shape_and_min_confidence_option(folder, monkeypatch):
    monkeypatch.setitem(timeline.CLASSIFIERS, "fake", lambda: Fake())
    Config(active_folder=folder.root, sound_classifier="fake").save(config_path())
    shown = pmag("sound-timeline", "c002")
    assert set(shown) == {
        *("clip", "length", "start", "end", "classifier", "min_confidence"),
        *("has_sound", "heard", "loudness", "events"),
    }
    assert shown["min_confidence"] == 0.5
    assert [e["label"] for e in shown["events"]] == ["laughter", "music"]
    result = CliRunner().invoke(
        app, ["sound-timeline", "c002", "--min-confidence", "0.95", "--json"]
    )
    assert json.loads(result.stdout)["events"] == []


def test_an_unknown_classifier_setting_names_the_choices(folder):
    Config(active_folder=folder.root, sound_classifier="nope").save(config_path())
    with pytest.raises(UserError, match="apple_sound_analysis"):
        sound_timeline(folder, "c002", 0, None, 0.5)


# Apple's SNClassifierIdentifierVersion1 knownClassifications, as two macOS 27 dumps list them.
APPLE_CLASSES = set(
    (Path(__file__).parent / "apple_sound_classes.txt").read_text().split()
)


def test_every_group_names_only_classes_that_apple_has():
    named = {name for names in timeline.GROUPS.values() for name in names}
    assert named - APPLE_CLASSES == set()


def test_all_clips_sum_each_kind_of_sound_in_clips_with_sound_that_are_kept(folder):
    blue_strip_photo(folder.root / "a.jpg")
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "sine=d=2",
        "-f",
        "lavfi",
        "-i",
        "color=d=2",
        folder.root / "d.mp4",
    )
    scan(folder)
    fake = Fake()
    found = timeline.every_clip(folder, 0.5, fake)
    lengths = {file.clip: file.video.duration for file in library(folder).files}
    assert [(each.clip, each.length) for each in found] == [
        ("c002", round(lengths["c002"], 3)),
        ("c004", round(lengths["c004"], 3)),
    ]
    assert [(s.label, s.seconds, s.peak) for s in found[0].sounds] == [
        ("laughter", 1, 0.9),
        ("music", 1, 0.6),
    ]
    pmag("set", "exclude_clips=c002")
    assert [each.clip for each in timeline.every_clip(folder, 0.5, fake)] == ["c004"]
    assert fake.calls == 2


def test_kinds_are_summed_over_their_spans_longest_first():
    found = timeline._kept(
        [
            timeline.Event(label="wind", start=0, end=1, peak=0.6),
            timeline.Event(label="train", start=1, end=3, peak=0.7),
            timeline.Event(label="wind", start=4, end=5.5, peak=0.8),
        ]
    )
    assert [(s.label, s.seconds, s.peak) for s in found] == [
        ("wind", 2.5, 0.8),
        ("train", 2, 0.7),
    ]


def test_cli_hears_every_clip_with_all_and_wants_a_clip_or_all(folder, monkeypatch):
    monkeypatch.setitem(timeline.CLASSIFIERS, "fake", lambda: Fake())
    Config(active_folder=folder.root, sound_classifier="fake").save(config_path())
    shown = pmag("sound-timeline", "--all")
    assert [each["clip"] for each in shown["clips"]] == ["c002"]
    assert set(shown["clips"][0]) == {"clip", "length", "sounds"}
    plain = CliRunner().invoke(app, ["sound-timeline", "--all"]).stdout
    assert plain.endswith("\nc002  laughter 1 s (0.90), music 1 s (0.60)\n")
    pmag("set", "exclude_clips=c002")
    quiet = CliRunner().invoke(app, ["sound-timeline", "--all"]).stdout
    assert quiet.endswith("\nNo clip has a sound track.\n")
    for args, problem in (
        (["c002", "--all"], "--all hears whole clips"),
        (["--all", "--start", "1"], "--all hears whole clips"),
        ([], "give a clip, such as c014, or --all"),
    ):
        result = CliRunner().invoke(app, ["sound-timeline", *args])
        assert problem in result.stderr
