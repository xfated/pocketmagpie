import fcntl
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from helpers import build_two_shots, every_page, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import analyse, cli, eyes, state, watch
from pocketmagpie.analyse import Scores, Shot, Shots
from pocketmagpie.cli import app
from pocketmagpie.health import SHORT_OF_MEMORY, Health, ShortOfMemory
from pocketmagpie.motion import MotionStep
from pocketmagpie.proxies import (
    clips,
    kept_clips,
    make_proxies,
    proxy_path,
    ready_proxy,
)
from pocketmagpie.scan import library
from pocketmagpie.sheets import newest_draft
from pocketmagpie.sound import sight
from pocketmagpie.state import (
    Config,
    UserError,
    WatchSettings,
    config_path,
    folder_settings,
    open_folder,
)
from pocketmagpie.tools import run_tool
from pocketmagpie.watch import ClipResult

EDGE = 192
SMALL_EDGE = 64


def notes_reply(**more):
    found = {
        "action_arc": "A person walks across.",
        "camera": "static",
        "mood": "calm",
        "events": [{"start": 0.2, "end": 0.8, "what": "A person walks.", "sure": True}],
        "awkward": [],
    }
    return json.dumps(found | more)


class Fake:
    name = "fake"
    version = "1"
    model = Path("/models/watch-test")

    def __init__(self, reply=lambda job: notes_reply()):
        self.reply = reply
        self.checked = 0
        self.batches = []

    def check_ready(self):
        self.checked += 1

    def watch(self, jobs, scratch):
        assert scratch.is_dir()
        assert scratch.parent.name == "watch"
        assert scratch.name.startswith("work-")
        batch = []
        for job in jobs:
            facts = run_tool(
                *("ffprobe", "-select_streams", "v:0", "-show_entries"),
                "stream=width,height,codec_name,r_frame_rate:format=duration",
                *("-of", "json", job.video),
            )
            streams = json.loads(facts)["streams"]
            audio = run_tool(
                *("ffprobe", "-select_streams", "a", "-show_entries", "stream=index"),
                *("-of", "csv=p=0", job.video),
            )
            batch.append((job, streams[0], audio.strip()))
        self.batches.append(batch)
        return [self.reply(job) for job in jobs]


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        make_trip(made, EDGE)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(open_folder(made))

    return shared_template("watch", build)


@pytest.fixture
def folder(tmp_path, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    files = {file.clip: file for file in library(folder).files}
    scores = Scores(steadiness=1, sharpness=1, exposure=1, motion=0)
    places = [("s1", "c001", 0.4, 1.2), ("s2", "c002", 1.0, 2.2), ("s3", "c001", 2, 3)]
    shots = [
        Shot(
            id=name,
            file=files[clip].id,
            **{"in": a},
            out=b,
            scores=scores,
            total=0.9,
        )
        for name, clip, a, b in places
    ]
    Shots(shots=shots, lengths={}).save(folder.analysis / "shots.json")
    return folder


def watch_clip(folder, clip, start, end, watcher=None):
    return watch.watch_parts(
        folder, watch.clip_parts(folder, clip, start, end), watcher
    )


def watch_top(folder, top, watcher=None):
    return watch.watch_parts(folder, watch.top_parts(folder, top), watcher)


def spans(found):
    return [(each.clip, each.start, each.end) for each in found]


def test_the_best_windows_are_widened_by_the_margin_and_kept_inside_the_clip(folder):
    found = watch_top(folder, 2, Fake())
    length = {file.clip: file.video.duration for file in library(folder).files}
    assert spans(found) == [("c001", 0, 2.2), ("c002", 0, min(3.2, length["c002"]))]


def test_without_a_number_the_setting_decides_how_many_windows_are_watched(folder):
    assert len(watch_top(folder, None, Fake())) == 3
    pmag("set-folder", "watch.top=1", "watch.margin=0")
    found = watch_top(folder, None, Fake())
    assert spans(found) == [("c001", 0.4, 1.2)]


def test_the_default_longest_part_cuts_a_14_second_clip_into_three():
    cut = watch.pieces(0, 14, WatchSettings().max_seconds)
    assert cut == [(0, 4.667), (4.667, 9.333), (9.333, 14)]


def test_a_clip_is_watched_in_pieces_of_the_longest_part(folder):
    pmag("set-folder", "watch.max_seconds=1")
    found = watch_clip(folder, "c001", 0.5, 2.5, Fake())
    assert spans(found) == [("c001", 0.5, 1.5), ("c001", 1.5, 2.5)]


def test_a_clip_that_is_not_there_or_a_range_without_footage_is_refused(folder):
    with pytest.raises(UserError, match="c009 isn't a clip"):
        watch.clip_parts(folder, "c009", 0, None)
    with pytest.raises(UserError, match="nothing to watch from 5 to 3.*c001 is"):
        watch.clip_parts(folder, "c001", 5, None)


def test_the_small_copy_has_the_settings_no_sound_and_is_deleted_afterwards(folder):
    pmag("set-folder", f"watch.long_edge={SMALL_EDGE}", "watch.fps=4")
    fake = Fake()
    watch_clip(folder, "c002", 0, 1.5, fake)
    [[(job, stream, audio)]] = fake.batches
    assert (job.fps, job.max_tokens > 0) == (4, True)
    assert max(stream["width"], stream["height"]) == SMALL_EDGE
    assert stream["codec_name"] == "h264"
    assert stream["r_frame_rate"] == "4/1"
    assert audio == b""
    assert not job.video.exists()
    assert list((folder.analysis / "watch").glob("*.mp4")) == []
    assert list((folder.analysis / "watch").glob("work-*")) == []


def test_times_come_back_in_seconds_of_the_clip_and_those_outside_the_part_are_dropped(
    folder,
):
    reply = notes_reply(
        events=[
            {"start": 0.2, "end": 0.8, "what": "A man waves.", "sure": False},
            {"start": 0.5, "end": 7, "what": "Too long."},
        ],
        awkward=[{"at": 0.3, "why": "A jolt."}, {"at": 9, "why": "Nowhere."}],
    )
    [found] = watch_clip(folder, "c001", 1, 2, Fake(lambda job: reply))
    notes = found.notes
    assert [(e.start, e.end, e.what, e.sure) for e in notes.events] == [
        (1.2, 1.8, "A man waves.", False)
    ]
    assert [(each.at, each.why) for each in notes.awkward] == [(1.3, "A jolt.")]
    assert found.watched


def test_an_event_that_ends_before_it_starts_is_dropped(folder):
    reply = notes_reply(events=[{"start": 0.9, "end": 0.4, "what": "Backwards."}])
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert found.notes.events == []


def test_an_event_with_a_missing_time_or_words_is_dropped_and_the_rest_are_kept(folder):
    reply = notes_reply(
        events=[
            {"start": None, "end": 0.5, "what": "No start."},
            {"start": 0.1, "end": None, "what": "No end."},
            {"start": 0.1, "end": 0.5, "what": None},
            {"start": 0.1, "end": 0.5, "what": "Kept.", "sure": True},
        ]
    )
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert [(e.what, e.sure) for e in found.notes.events] == [("Kept.", True)]


def test_only_five_events_are_kept(folder):
    many = [{"start": 0.1, "end": 0.2, "what": f"Step {n}."} for n in range(12)]
    [found] = watch_clip(
        folder, "c001", 0, 1, Fake(lambda job: notes_reply(events=many))
    )
    assert [e.what for e in found.notes.events] == [f"Step {n}." for n in range(5)]


def test_events_with_the_same_words_that_follow_at_once_become_one():
    events = [
        {"start": 0, "end": 0.2, "what": "A man waves.", "sure": True},
        {"start": 0.2, "end": 0.4, "what": "a man waves", "sure": False},
        {"start": 0.4, "end": 0.6, "what": "He sits.", "sure": True},
        {"start": 0.6, "end": 0.8, "what": "A man waves.", "sure": True},
        {"start": 1.2, "end": 1.5, "what": "A man waves.", "sure": True},
    ]
    found = watch.read_reply(notes_reply(events=events), part()).notes.events
    assert [(e.start, e.end, e.what, e.sure) for e in found] == [
        (0, 0.4, "A man waves.", False),
        (0.4, 0.6, "He sits.", True),
        (0.6, 0.8, "A man waves.", True),
        (1.2, 1.5, "A man waves.", True),
    ]


def test_a_time_is_one_of_the_marks_two_frames_apart_or_the_end_of_the_part():
    assert watch.time_marks(3.4, 2) == [0, 1, 2, 3.4]
    assert watch.time_marks(3.6, 2) == [0, 1, 2, 3, 3.6]
    assert watch.time_marks(4, 2) == [0, 1, 2, 3, 4]
    assert watch.time_marks(1.5, 4) == [0, 0.5, 1, 1.5]
    assert watch.time_marks(0.3, 2) == [0, 0.3]


def test_the_schema_holds_the_reply_to_the_keys_and_the_bounds():
    def shape(schema):
        assert schema["required"] == list(schema["properties"])
        assert schema["additionalProperties"] is False
        return schema["properties"]

    clip = shape(watch.clip_schema(watch.time_marks(2.5, 2)))
    assert list(clip) == list(watch.ClipNotes.model_fields)
    assert clip["action_arc"] == {"type": "string", "maxLength": 300}
    assert clip["events"]["maxItems"] == watch.MAX_EVENTS
    assert clip["awkward"]["maxItems"] == watch.MAX_AWKWARD
    assert clip["shapes"]["maxItems"] == watch.MAX_SHAPES
    event = shape(clip["events"]["items"])
    assert (event["start"], event["end"]) == (
        {"enum": [0, 1, 2]},
        {"enum": [1, 2, 2.5]},
    )
    assert shape(clip["awkward"]["items"])["at"] == {"enum": [0, 1, 2, 2.5]}
    assert event["what"]["maxLength"] == 160
    assert clip["camera_in"] == {"enum": list(watch.CAMERA_PLACES)}
    assert clip["sound_sources"]["items"] == {"enum": list(watch.SOUND_SOURCES)}
    assert clip["sound_sources"]["maxItems"] == 6
    where = shape(clip["shapes"]["items"])["where"]
    assert where == {"enum": list(watch.FRAME_PLACES)}
    story = shape(watch.story_schema(watch.time_marks(2.5, 2)))
    assert list(story) == list(watch.StoryNotes.model_fields)
    assert story["events"] == clip["events"]


def test_good_replies_are_kept_when_asking_again_for_a_bad_one_stops(folder):
    pmag("set-folder", "watch.max_seconds=1")

    class Stops(Fake):
        def watch(self, jobs, scratch):
            if self.batches:
                raise ShortOfMemory(SHORT_OF_MEMORY)
            return super().watch(jobs, scratch)

    stops = Stops(lambda job: "?" if job.video.name == "part-0.mp4" else notes_reply())
    with pytest.raises(ShortOfMemory):
        watch_clip(folder, "c001", 0, 2, stops)
    again = watch_clip(folder, "c001", 0, 2, Fake())
    assert [each.watched for each in again] == [True, False]


def test_an_old_note_without_events_still_loads(folder):
    old = {"action_arc": "x", "camera": "y", "mood": "z", "best_in": 1, "best_out": 2}
    notes = watch.ClipNotes.model_validate(old)
    assert notes.events == []


def test_a_reply_that_is_not_valid_is_asked_again_once_and_is_not_saved_as_failed(
    folder,
):
    pmag("set-folder", "watch.max_seconds=1")
    calls = []

    def reply(job):
        calls.append(job.video.name)
        if job.video.name == "part-0.mp4":
            return "Sorry, I can't."
        if calls.count("part-1.mp4") == 1:
            return '```json\n{"action_arc": "x"}\n```'
        return notes_reply()

    fake = Fake(reply)
    first, second = watch_clip(folder, "c001", 0, 2, fake)
    assert [len(batch) for batch in fake.batches] == [2, 2]
    assert first.failed == "The model's reply was not JSON."
    assert first.notes is None
    assert second.failed is None
    assert second.notes.camera.startswith("static ")
    assert len(list((folder.analysis / "watch").glob("*.json"))) == 1
    again = watch_clip(folder, "c001", 0, 2, Fake())
    assert [each.failed for each in again] == [None, None]
    assert [each.watched for each in again] == [True, False]


def test_the_second_try_has_a_stricter_prompt_and_a_warmer_temperature(folder):
    fake = Fake(lambda job: notes_reply() if job.temperature else "no")
    [found] = watch_clip(folder, "c001", 0, 1, fake)
    assert found.failed is None
    [[(first, _, _)], [(second, _, _)]] = fake.batches
    assert (first.temperature, second.temperature) == (0, watch.RETRY_TEMPERATURE)
    assert second.prompt == first.prompt + watch.RETRY_PROMPT
    assert "only the JSON object" in second.prompt


def test_the_same_part_twice_is_watched_once_and_each_result_is_kept_by_its_part(
    folder,
):
    def reply(job):
        return notes_reply(mood=f"{job.prompt.split()[3]} s")

    short = watch.clip_parts(folder, "c001", 0, 1)
    long = watch.clip_parts(folder, "c002", 0, 1.5)
    fake = Fake(reply)
    found = watch.watch_parts(folder, [*short, *long, *short], fake)
    assert [each.notes.mood for each in found] == ["1.0 s", "1.5 s", "1.0 s"]
    assert [len(batch) for batch in fake.batches] == [2]
    for path in (folder.analysis / "watch").glob("*.json"):
        saved = watch.ClipResult.load(path)
        assert saved.notes.mood == (
            "1.0 s" if "-0.000-1.000-" in path.name else "1.5 s"
        )
    assert len(list((folder.analysis / "watch").glob("*.json"))) == 2


def test_windows_that_become_the_same_part_are_watched_once(folder):
    pmag("set-folder", "watch.margin=6")
    fake = Fake()
    found = watch_top(folder, 3, fake)
    assert len(found) == 3
    assert sum(len(batch) for batch in fake.batches) == 2
    assert all(each.notes for each in found)


def test_only_the_parts_with_a_bad_reply_are_watched_the_second_time(folder):
    pmag("set-folder", "watch.max_seconds=1")
    seen = []

    def reply(job):
        seen.append(job.video.name)
        return (
            "no"
            if job.video.name == "part-1.mp4" and seen.count("part-1.mp4") < 2
            else notes_reply()
        )

    fake = Fake(reply)
    found = watch_clip(folder, "c001", 0, 2, fake)
    assert [len(batch) for batch in fake.batches] == [2, 1]
    assert all(each.failed is None for each in found)


def test_text_that_names_a_place_is_dropped_and_counted(folder):
    reply = notes_reply(
        action_arc="Standing at 51.5074, -0.1278 by the water.",
        mood="warm",
        events=[
            {"start": 0.1, "end": 0.2, "what": "Stands at 51.5074, -0.1278."},
            {"start": 0.2, "end": 0.3, "what": "Waves."},
        ],
        awkward=[
            {"at": 0.5, "why": "Faces 40.7128° north."},
            {"at": 0.6, "why": "Blur."},
        ],
    )
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert found.notes.action_arc == ""
    assert found.notes.mood == "warm"
    assert [each.why for each in found.notes.awkward] == ["Blur."]
    assert [each.what for each in found.notes.events] == ["Waves."]
    assert found.dropped == 3
    assert json.loads(found.model_dump_json())["dropped"] == 3


def test_a_part_that_was_watched_is_not_watched_again(folder):
    first = Fake()
    [made] = watch_clip(folder, "c001", 0, 1, first)
    assert made.watched
    second = Fake()
    [kept] = watch_clip(folder, "c001", 0, 1, second)
    assert not kept.watched
    assert kept.notes == made.notes
    assert (second.batches, second.checked) == ([], 0)
    assert first.checked == 1
    [name] = [path.name for path in (folder.analysis / "watch").glob("*.json")]
    assert name.startswith(f"{library(folder).files[0].id}-0.000-1.000-")


def test_a_kept_part_becomes_the_newest_file_of_the_cache(folder):
    watch_clip(folder, "c001", 0, 1, Fake())
    [path] = (folder.analysis / "watch").glob("*.json")
    os.utime(path, (1, 1))
    watch_clip(folder, "c001", 0, 1, Fake())
    assert path.stat().st_mtime > 1_000_000


@pytest.mark.parametrize(
    "setting", ["watch.fps=3", "watch.long_edge=100", "watch.max_seconds=5"]
)
def test_a_changed_setting_of_the_small_copy_watches_the_part_again(folder, setting):
    watch_clip(folder, "c001", 0, 1, Fake())
    pmag("set-folder", setting)
    [found] = watch_clip(folder, "c001", 0, 1, Fake())
    assert found.watched


def test_another_model_or_prompt_watches_the_part_again(folder, monkeypatch):
    watch_clip(folder, "c001", 0, 1, Fake())
    other = Fake()
    other.model = Path("/models/another")
    assert watch_clip(folder, "c001", 0, 1, other)[0].watched
    newer = watch.CLIP_VIEWING._replace(version=watch.PROMPT_VERSION + 1)
    parts = watch.clip_parts(folder, "c001", 0, 1)
    assert watch.watch_parts(folder, parts, Fake(), newer)[0].watched
    monkeypatch.setattr(eyes, "model_fingerprint", lambda: "changed")
    assert watch_clip(folder, "c001", 0, 1, Fake())[0].watched


def test_the_prompt_asks_for_json_and_never_for_places():
    text = watch.clip_prompt([0, 1, 2.5])
    assert "Every time is one of: 0; 1; 2.5." in text
    assert "JSON" in text
    assert f"at most {watch.MAX_EVENTS} objects" in text
    assert f"at most {watch.MAX_AWKWARD} objects" in text
    for word in (
        "Never name a place",
        "city",
        "country",
        "landmark",
        "written text",
    ):
        assert word in text
    assert "under 15 words" in text
    assert "under 15 words" in watch.story_prompt([0, 4])
    assert "something" in text


def test_the_draft_check_finds_a_frozen_and_a_black_stretch_and_uses_no_model(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    draft = newest_draft(folder)
    moving = "testsrc=size=64x64:rate=10:duration=1"
    graph = (
        f"{moving}[a];{moving},tpad=stop_mode=clone:stop_duration=1[b];"
        "color=black:size=64x64:rate=10:duration=1[c];"
        f"{moving}[d];[a][b][c][d]concat=n=4"
    )
    ffmpeg("-y", "-f", "lavfi", "-i", graph, "-pix_fmt", "yuv420p", draft.video)
    monkeypatch.setattr(watch, "newest_draft", lambda _: draft._replace(length=5))
    monkeypatch.setattr(eyes, "chosen_watcher", lambda *_: pytest.fail("used a model"))
    [part] = pmag("watch", "--draft")["parts"]
    assert part["draft"] is True
    held = [(each["kind"], each["at"], each["until"]) for each in part["defects"]]
    assert held == [("frozen", 1.9, 3.0), ("black", 3.0, 4.0)]
    [later] = pmag("watch", "--draft", "--start", 3)["parts"]
    assert later["defects"][0]["at"] == 3
    plain = CliRunner().invoke(app, ["watch", "--draft", "--end", "1"])
    assert plain.stdout.splitlines()[1:] == [
        "draft  0.00-1.00 s  no black or frozen pictures"
    ]


def test_black_shorter_than_half_a_second_is_not_a_defect_and_an_open_one_runs_to_the_end():
    printed = "lavfi.black_start=1\nlavfi.black_end=1.467\nlavfi.black_start=1.5\nlavfi.black_end=2\nlavfi.freezedetect.freeze_start=2\n"
    assert [
        (each.kind, each.at, each.until) for each in watch._held(printed, 10, 14)
    ] == [("black", 11.5, 12), ("frozen", 12, 14)]


def test_the_cli_refuses_a_clip_with_the_draft_and_times_without_either(folder):
    for arguments in (["c001", "--draft"], ["c001", "--top", "2"], ["--start", "1"]):
        assert CliRunner().invoke(app, ["watch", *arguments]).exit_code != 0


def test_only_five_awkward_moments_are_kept(folder):
    many = [{"at": 0.1, "why": "x"}] * 9
    [found] = watch_clip(
        folder, "c001", 0, 1, Fake(lambda job: notes_reply(awkward=many))
    )
    assert len(found.notes.awkward) == 5


def test_a_reply_without_a_needed_field_says_which(folder):
    reply = json.dumps({"action_arc": "x", "camera": "y"})
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert found.failed == "The model's reply had no valid mood."


def test_watch_settings_are_folder_settings_that_set_folder_changes(folder):
    shown = pmag("set-folder")["watch"]
    assert shown == {
        "top": 20,
        "margin": 1,
        "max_seconds": 6,
        "long_edge": 480,
        "fps": 2,
    }
    assert pmag("set-folder", "watch.top=5")["watch"]["top"] == 5
    result = CliRunner().invoke(app, ["set-folder", "watch.fps=0"])
    assert result.exit_code == 1


def test_an_unknown_watcher_setting_names_the_choices(folder):
    Config(active_folder=folder.root, watcher="nope").save(config_path())
    with pytest.raises(UserError, match="no watcher nope.*local"):
        watch_clip(folder, "c001", 0, 1)


def test_cli_prints_parts_as_json_and_as_one_line_each(folder, monkeypatch):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    shown = pmag("watch", "c001", "--start", 0.5, "--end", 2)
    [part] = shown["parts"]
    assert set(shown) == {"parts"}
    assert set(part) == {"clip", "start", "end", "watched", "notes", "dropped"}
    assert part["notes"]["events"][0]["start"] == 0.7
    assert (part["clip"], part["watched"]) == ("c001", True)
    plain = CliRunner().invoke(app, ["watch", "c001", "--start", "0.5", "--end", "2"])
    assert plain.stdout.splitlines()[1:] == [
        "c001  0.50-2.00 s  1 events, 0 awkward: A person walks across.",
        "1 parts (0 watched now).",
    ]
    top = pmag("watch", "--top", 2)
    assert [each["clip"] for each in top["parts"]] == ["c001", "c002"]


def test_failed_parts_show_the_reason_in_both_forms(folder, monkeypatch):
    monkeypatch.setitem(
        eyes.WATCHERS, "fake", lambda settings, limits: Fake(lambda job: "?")
    )
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    [part] = pmag("watch", "c001", "--end", 1)["parts"]
    assert part["failed"] == "The model's reply was not JSON."
    assert "notes" not in part
    plain = CliRunner().invoke(app, ["watch", "c001", "--end", "1"])
    assert "failed: The model's reply was not JSON." in plain.stdout


def test_more_parts_than_the_limit_are_refused_and_exactly_the_limit_is_allowed():
    parts = [part()] * watch.MAX_PARTS
    assert watch._checked_parts(parts) == parts
    with pytest.raises(UserError, match="at most 100.*--start and --end"):
        watch._checked_parts([*parts, part()])


def part(clip="c001", length=2.0, start=0.0, key="k"):
    return watch.Part(key, Path("/x"), clip, start, start + length, (2, 2))


def test_a_time_at_the_edge_of_the_part_is_kept_and_one_beyond_it_is_dropped():
    edge = watch.TIME_TOLERANCE

    def read(start, end):
        events = [{"start": start, "end": end, "what": "Waves."}]
        return watch.read_reply(notes_reply(events=events), part(start=10)).notes.events

    assert [(e.start, e.end) for e in read(-edge, 2 + edge)] == [(10, 12)]
    assert read(-edge * 2, 2) == []
    assert read(0, 2 + edge * 2) == []
    assert [(e.start, e.end) for e in read(1, 1)] == [(11, 12)]
    assert [(e.start, e.end) for e in read(1.5, 1.5)] == [(11.5, 12)]


@pytest.mark.parametrize("text", ["no braces", "} then {", "{", '{"a": 1} tail }'])
def test_a_reply_that_has_no_json_object_is_refused(text):
    with pytest.raises(ValueError):
        watch.read_reply(text, part())


def test_a_failed_clip_part_names_the_clip(folder):
    [clip] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: "no"))
    assert (clip.clip, clip.watched, clip.failed is None) == ("c001", True, False)


def test_the_small_copy_gets_a_keyframe_each_second_and_time_to_be_cut(
    folder, monkeypatch
):
    seen = []
    real = watch.run_tool

    def spy(*args, **options):
        seen.append((args, options))
        return real(*args, **options)

    monkeypatch.setattr(watch, "run_tool", spy)
    watch_clip(folder, "c001", 0.5, 1.5, Fake())
    [(args, options)] = seen
    assert args[args.index("-g") + 1] == "2"
    assert args[args.index("-ss") + 1] == "0.500"
    assert args[args.index("-t") + 1] == "1.000"
    assert (
        options["timeout"]
        == watch.COPY_TIMEOUT_BASE_SECONDS + watch.COPY_TIMEOUT_SECONDS_PER_SECOND
    )
    assert options["folder"] == folder.state


def test_a_part_asks_for_the_clip_notes(folder):
    fake = Fake()
    watch_clip(folder, "c001", 0, 1, fake)
    [[(job, _, _)]] = fake.batches
    assert job.max_tokens == watch.CLIP_MAX_TOKENS
    assert job.prompt == watch.clip_prompt([0, 1])
    assert job.schema == watch.clip_schema([0, 1])


def test_the_cache_name_has_the_part_and_twelve_characters_of_what_it_depends_on(
    folder,
):
    watch_clip(folder, "c001", 0, 1, Fake())
    [name] = [path.name for path in (folder.analysis / "watch").glob("*.json")]
    assert len(name.rsplit("-", 1)[1].removesuffix(".json")) == 12
    assert "b2:" not in name


def test_a_part_with_no_length_is_refused_and_a_photo_is_not_a_clip(folder):
    with pytest.raises(UserError, match="nothing to watch from 1 to 1 s"):
        watch.clip_parts(folder, "c001", 1, 1)


def test_there_must_be_shots_to_watch_the_best_ones(folder):
    Shots(shots=[], lengths={}).save(folder.analysis / "shots.json")
    with pytest.raises(UserError, match="no shots to watch. Fix: pmag analyse"):
        watch.top_parts(folder, None)


def test_a_line_says_what_was_watched_in_the_part():
    notes = watch.ClipNotes(
        action_arc="Walks.",
        camera="static",
        mood="calm",
        events=[watch.Event(start=1, end=2.5, what="A man walks.")],
        awkward=[watch.Awkward(at=1.2, why="x")],
    )
    result = watch.ClipResult(clip="c001", start=0, end=3, watched=True, notes=notes)
    assert watch.summary(result) == "c001  0.00-3.00 s  1 events, 1 awkward: Walks."
    dropped = result.model_copy(update={"dropped": 2})
    assert watch.summary(dropped) == (
        "c001  0.00-3.00 s  1 events, 1 awkward: Walks. (2 texts dropped)"
    )
    long = result.model_copy(
        update={"notes": notes.model_copy(update={"action_arc": "w" * 500})}
    )
    assert len(watch.summary(long)) == watch.SUMMARY_CHARACTERS
    failed = watch.ClipResult(
        clip="c001", start=0, end=3, watched=True, failed="No reply."
    )
    assert watch.summary(failed) == "c001  0.00-3.00 s  failed: No reply."


def test_the_chosen_watcher_is_made_from_the_settings(monkeypatch, tmp_path):
    made = []
    monkeypatch.setitem(
        eyes.WATCHERS, "fake", lambda settings, limits: made.append(settings) or Fake()
    )
    Config(watcher="fake").save(config_path())
    assert isinstance(eyes.chosen_watcher(), Fake)
    assert made == [Config(watcher="fake")]


def test_a_long_range_is_cut_into_equal_pieces():
    assert watch.pieces(1, 7, 2) == [(1, 3), (3, 5), (5, 7)]
    assert watch.pieces(0, 5, 2) == [(0, 1.667), (1.667, 3.333), (3.333, 5)]
    assert watch.pieces(0, 2, 2) == [(0, 2)]


def test_json_in_a_code_block_or_after_words_is_read_up_to_its_closing_brace():
    for text in (
        f"```json\n{notes_reply()}\n```",
        f"Here you go: {notes_reply()} Done.",
        notes_reply() + "x",
    ):
        assert watch.read_reply(text, part()).notes.camera == "static"
    with pytest.raises(ValueError):
        watch.read_reply(notes_reply() + " and {more}", part())


def clip_names(folder):
    return [file.clip for file in clips(folder)]


def queue_file(folder):
    return folder.state / "watch-queue.json"


def dead_pid():
    finished = subprocess.Popen(["true"])
    finished.wait()
    return finished.pid


def write_queue(folder, finished=None, **more):
    saved = {
        "started": "2026-12-20T10:00:00+00:00",
        "finished": finished,
        "total": 40,
        "done": 12,
        "current": "c013",
        "failed": {},
    }
    queue_file(folder).write_text(json.dumps(saved | more))


class Held:
    def __init__(self, folder):
        self.descriptor = os.open(
            folder.state / "watch-queue.lock", os.O_RDWR | os.O_CREAT
        )
        fcntl.flock(self.descriptor, fcntl.LOCK_EX)

    def close(self):
        if self.descriptor is not None:
            os.close(self.descriptor)
            self.descriptor = None

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.close()


def hold_lock(folder):
    return Held(folder)


@pytest.fixture
def running(folder):
    with hold_lock(folder) as held:
        yield held


class FakeDetached:
    started: ClassVar[list] = []

    def __init__(self, command, output=None, errors=None):
        self.command, self.output, self.errors = command, output, errors
        self.started.append(self)

    def running(self):
        return False


@pytest.fixture
def detached(folder, monkeypatch):
    FakeDetached.started = []
    monkeypatch.setattr(watch.tools, "Detached", FakeDetached)
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    return FakeDetached.started


def test_all_watches_every_clip_once_with_the_parts_of_its_shots(folder):
    pmag("set-folder", "watch.margin=0")
    fake = Fake()
    found = watch.watch_all(folder, fake)
    length = {file.clip: file.video.duration for file in library(folder).files}
    assert clip_names(folder) == ["c001", "c002"]
    assert [len(batch) for batch in fake.batches] == [3]
    assert spans(found.parts) == [
        ("c001", 0.4, 1.2),
        ("c001", 2, 3),
        ("c002", 1, min(2.2, length["c002"])),
    ]
    assert found.failed == {}


def test_a_clip_without_shots_is_watched_whole(folder):
    (folder.analysis / "shots.json").unlink()
    found = watch.watch_all(folder, Fake())
    assert [(each.clip, each.start) for each in found.parts] == [
        ("c001", 0),
        ("c002", 0),
    ]


def test_all_skips_cached_parts_and_returns_at_once(folder):
    pmag("set-folder", "watch.margin=0")
    watch.watch_all(folder, Fake())
    fake = Fake()
    again = watch.watch_all(folder, fake)
    assert fake.batches == []
    assert [each.watched for each in again.parts] == [False] * 3


def test_a_run_that_breaks_is_tried_clip_by_clip_so_one_clip_fails_alone(folder):
    calls = []

    class Breaks(Fake):
        def watch(self, jobs, scratch):
            calls.append(len(jobs))
            if len(calls) <= 2:
                raise UserError("The video model stopped.")
            return super().watch(jobs, scratch)

    found = watch.watch_all(folder, Breaks())
    assert found.failed == {"c001": "The video model stopped."}
    assert {each.clip for each in found.parts} == {"c002"}
    assert calls == [2, 1, 1]
    saved = json.loads(queue_file(folder).read_text())
    assert (saved["done"], saved["seen"]) == (2, 2)


def test_a_part_the_model_could_not_read_counts_as_a_failed_clip(folder):
    found = watch.watch_all(folder, Fake(lambda job: "?"))
    assert list(found.failed) == ["c001", "c002"]
    assert found.failed["c001"] == "The model's reply was not JSON."
    assert all(each.failed for each in found.parts)


def test_all_writes_progress_as_it_goes(folder, monkeypatch):
    monkeypatch.setattr(watch, "WATCH_PARTS_PER_RUN", 1)
    seen = []

    class Looks(Fake):
        def watch(self, jobs, scratch):
            seen.append(json.loads(queue_file(folder).read_text()))
            return super().watch(jobs, scratch)

    watch.watch_all(folder, Looks())
    assert [(each["current"], each["done"]) for each in seen] == [
        ("c001", 0),
        ("c002", 1),
    ]
    last = json.loads(queue_file(folder).read_text())
    assert (last["total"], last["done"], last["current"]) == (2, 2, None)
    assert last["finished"] and last["failed"] == {}


def test_the_best_part_of_every_clip_is_watched_first_then_the_rest_in_runs(
    folder, monkeypatch
):
    pmag("set-folder", "watch.margin=0", "watch.max_seconds=1")
    saved_shots = folder.analysis / "shots.json"
    shots = Shots.load(saved_shots)
    shots.shots[1].in_, shots.shots[1].out = 0.6, 1.8
    shots.save(saved_shots)
    monkeypatch.setattr(watch, "WATCH_PARTS_PER_RUN", 3)
    runs, progress = [], []
    real = watch.watch_parts

    def spy(folder, parts, watcher):
        saved = json.loads(queue_file(folder).read_text())
        progress.append((saved["done"], saved.get("seen", 0), saved["current"]))
        runs.append([(each.clip, each.start) for each in parts])
        return real(folder, parts, watcher)

    monkeypatch.setattr(watch, "watch_parts", spy)
    found = watch.watch_all(folder, Fake())
    assert runs == [[("c001", 0.4), ("c002", 0.6), ("c001", 2)], [("c002", 1.2)]]
    assert progress == [(0, 0, "c001"), (1, 2, "c002")]
    assert [(each.clip, each.start) for each in found.parts] == [
        ("c001", 0.4),
        ("c001", 2),
        ("c002", 0.6),
        ("c002", 1.2),
    ]
    last = json.loads(queue_file(folder).read_text())
    assert (last["done"], last["seen"]) == (2, 2)


def test_without_shots_the_best_part_is_the_middle_one(folder, monkeypatch):
    (folder.analysis / "shots.json").unlink()
    pmag("set", "exclude_clips=c002")
    pmag("set-folder", "watch.max_seconds=1")
    monkeypatch.setattr(watch, "WATCH_PARTS_PER_RUN", 1)
    fake = Fake(lambda job: notes_reply(mood=str(len(fake.batches))))
    found = watch.watch_all(folder, fake)
    order = [each.notes.mood for each in found.parts]
    assert len(order) == 3
    assert order == ["2", "1", "3"]


def test_the_other_parts_of_a_clip_that_broke_are_not_tried(folder, monkeypatch):
    pmag("set", "exclude_clips=c002")
    pmag("set-folder", "watch.margin=0", "watch.max_seconds=1")
    monkeypatch.setattr(watch, "WATCH_PARTS_PER_RUN", 1)
    calls = []

    class Breaks(Fake):
        def watch(self, jobs, scratch):
            calls.append(len(jobs))
            raise UserError("The video model stopped.")

    found = watch.watch_all(folder, Breaks())
    assert calls == [1]
    assert found.failed == {"c001": "The video model stopped."}


def test_a_queue_is_refused_while_another_holds_the_lock(folder, detached, running):
    write_queue(folder)
    with pytest.raises(UserError, match="already being watched"):
        watch.watch_all(folder, Fake())
    second = watch.start_queue(folder)
    assert (second.started, second.total) == (False, 40)
    assert detached == []


def test_a_queue_runs_only_while_its_lock_is_held(folder, detached):
    watch.watch_all(folder, Fake())
    assert not watch._queue_running(folder)
    write_queue(folder, pid=os.getpid(), done=3)
    assert not watch._queue_running(folder)
    assert watch.status_line(folder) is None
    assert watch.start_queue(folder).started
    assert len(detached) == 1


class NotReady(Fake):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def check_ready(self):
        raise self.error


MISSING = UserError("The video model is missing. Fix: run: pmag models fetch watch")


def test_a_model_that_is_missing_stops_the_queue_with_the_reason(folder):
    with pytest.raises(UserError, match="missing"):
        watch.watch_all(folder, NotReady(MISSING))
    saved = json.loads(queue_file(folder).read_text())
    assert saved["error"] == str(MISSING)
    assert saved["failed"] == {} and saved["done"] == 0
    assert watch.status_line(folder) == f"Watching clips stopped: {MISSING}"
    assert str(MISSING) in watch.progress_line(watch.progress(folder))


def test_a_busy_model_stops_the_queue_instead_of_failing_every_clip(folder):
    class BusyModel(Fake):
        def watch(self, jobs, scratch):
            raise state.Busy("The video model is busy with another clip.")

    with pytest.raises(UserError, match="busy"):
        watch.watch_all(folder, BusyModel())
    saved = json.loads(queue_file(folder).read_text())
    assert (saved["done"], saved["failed"]) == (0, {})
    assert "busy" in saved["error"]


def test_the_foreground_queue_exits_non_zero_with_the_error(folder, monkeypatch):
    monkeypatch.setitem(
        eyes.WATCHERS, "fake", lambda settings, limits: NotReady(MISSING)
    )
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    ended = CliRunner().invoke(app, ["watch", "--all"])
    assert ended.exit_code != 0
    assert "missing" in ended.output


def test_background_checks_the_model_before_starting(folder, detached, monkeypatch):
    monkeypatch.setitem(
        eyes.WATCHERS, "fake", lambda settings, limits: NotReady(MISSING)
    )
    with pytest.raises(UserError, match="missing"):
        watch.start_queue(folder)
    assert detached == []


def test_the_queue_folder_is_chosen_by_the_user(folder, tmp_path):
    Config(active_folder=folder.root).save(config_path())
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    refused = CliRunner().invoke(app, ["watch", "--all", "--folder", str(elsewhere)])
    assert refused.exit_code != 0
    assert "Only the user" in refused.output


def test_all_prints_every_clip_and_the_failed_list_as_json(folder, monkeypatch):
    pmag("set-folder", "watch.margin=0")
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    shown = pmag("watch", "--all")
    assert set(shown) == {"parts", "failed"}
    assert [each["clip"] for each in shown["parts"]] == ["c001", "c001", "c002"]
    assert shown["failed"] == {}
    plain = CliRunner().invoke(app, ["watch", "--all"])
    assert plain.stdout.splitlines()[-1] == "3 parts (0 watched now)."


def test_background_starts_one_detached_queue_and_says_where_to_look(folder, detached):
    started = pmag("watch", "--all", "--background")
    assert started == {"started": True, "total": 2}
    [only] = detached
    assert only.command == [
        *(sys.executable, "-m", "pocketmagpie", "watch", "--all"),
        *("--folder", str(folder.root)),
    ]
    assert only.output == folder.state / "watch-queue.log"
    assert not queue_file(folder).exists()
    plain = CliRunner().invoke(app, ["watch", "--all", "--background"])
    assert plain.stdout.splitlines()[-1] == (
        "Watching 2 clips in the background, the best part of each first. "
        "pmag watch --progress shows how far."
    )


def test_progress_says_no_queue_and_the_fix(folder):
    Config(active_folder=folder.root).save(config_path())
    plain = CliRunner().invoke(app, ["watch", "--progress"])
    assert plain.stdout.splitlines()[-1] == (
        "No clips are being watched. Fix: pmag watch --all --background"
    )
    shown = pmag("watch", "--progress")
    assert shown["running"] is False
    assert shown["fix"] == "pmag watch --all --background"


def test_progress_shows_how_far_the_queue_is(folder, running):
    Config(active_folder=folder.root).save(config_path())
    write_queue(folder, failed={"c004": "no proxy"})
    shown = pmag("watch", "--progress")
    assert (shown["total"], shown["done"], shown["current"]) == (40, 12, "c013")
    assert (shown["failed"], shown["running"]) == ({"c004": "no proxy"}, True)
    assert "fix" not in shown
    plain = CliRunner().invoke(app, ["watch", "--progress"])
    assert plain.stdout.splitlines()[-1] == (
        "Watched 12 of 40 clips (c013 now). 1 failed: c004."
    )


def test_progress_counts_the_clips_of_which_only_the_best_part_is_watched(
    folder, running
):
    write_queue(folder, seen=30)
    line = "12 of 40 clips, and the best part of 18 more (c013 now)"
    assert watch.progress_line(watch.progress(folder)) == f"Watched {line}."
    assert watch.status_line(folder) == (
        "Watching clips: 12 of 40, and the best part of 18 more (c013 now)"
    )


def test_progress_waits_until_the_queue_finishes(folder, monkeypatch, running):
    monkeypatch.setattr(watch, "QUEUE_POLL_SECONDS", 0.01)
    write_queue(folder)

    def finish():
        time.sleep(0.1)
        write_queue(folder, finished="2026-12-20T11:00:00+00:00", done=40, current=None)
        running.close()

    thread = threading.Thread(target=finish)
    thread.start()
    began = time.monotonic()
    found = watch.progress(folder, wait=30)
    thread.join()
    assert time.monotonic() - began < 5
    assert (found.done, found.running) == (40, False)


def test_progress_returns_at_the_deadline(folder, monkeypatch, running):
    monkeypatch.setattr(watch, "QUEUE_POLL_SECONDS", 0.01)
    write_queue(folder)
    began = time.monotonic()
    found = watch.progress(folder, wait=0.2)
    assert 0.2 <= time.monotonic() - began < 5
    assert found.running


def test_progress_does_not_wait_for_a_queue_that_died(folder):
    write_queue(folder)
    began = time.monotonic()
    found = watch.progress(folder, wait=30)
    assert time.monotonic() - began < 5
    assert (found.running, found.finished) == (False, None)
    assert "stopped after 12 of 40" in watch.progress_line(found)


def test_the_wait_stays_inside_the_default_timeout_of_the_bash_tool(
    folder, monkeypatch
):
    waited = []
    monkeypatch.setattr(watch, "sleep", waited.append)
    monkeypatch.setattr(watch, "_queue_running", lambda folder: True)
    clock = iter([0, 0, 50, 100, 150, 200])
    monkeypatch.setattr(watch, "monotonic", lambda: next(clock))
    assert watch.progress(folder, wait=9999).running
    assert len(waited) == 2


def test_the_status_line_shows_only_while_the_queue_runs(folder):
    assert watch.status_line(folder) is None
    write_queue(folder)
    assert watch.status_line(folder) is None
    with hold_lock(folder):
        assert watch.status_line(folder) == "Watching clips: 12 of 40 (c013 now)"


def test_status_json_and_text_carry_the_line(folder, running):
    Config(active_folder=folder.root).save(config_path())
    write_queue(folder)
    assert pmag("status")["watching"] == "Watching clips: 12 of 40 (c013 now)"
    plain = CliRunner().invoke(app, ["status"])
    assert "Watching clips: 12 of 40 (c013 now)" in plain.stdout


class Forbidden(Fake):
    def watch(self, jobs, scratch):
        raise AssertionError("the model was started")

    def check_ready(self):
        raise AssertionError("the model was checked")


def test_results_read_only_the_kept_parts_and_never_start_the_model(
    folder, monkeypatch
):
    pmag("set-folder", "watch.margin=0")
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    first = clips(folder)[0]
    shots = [shot for shot in watch._known_shots(folder) if shot.file == first.id]
    settings = folder_settings(folder).watch
    parts = watch._clip_all_parts(
        folder, first, shots, settings, ready_proxy, "unsaved"
    )
    watch.watch_parts(folder, parts, Fake())
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Forbidden())
    shown = pmag("watch", "--results", "c001")
    assert shown["missing"] == 0
    assert len(shown["parts"]) == 2
    assert all(not each["watched"] for each in shown["parts"])
    by_clip = {each["clip"]: each for each in pmag("watch", "--results")["clips"]}
    assert (by_clip["c001"]["parts"], "failed" in by_clip["c001"]) == (2, False)
    assert len(by_clip["c001"]["notes"]) == 2
    assert (by_clip["c002"]["parts"], by_clip["c002"]["unwatched"]) == (1, 1)


def test_a_clip_with_more_than_a_hundred_shots_is_watched_in_merged_parts(
    folder, monkeypatch
):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    first = clips(folder)[0]
    scores = Scores(steadiness=1, sharpness=1, exposure=1, motion=0)
    many = [
        Shot(
            id=f"s{number}",
            file=first.id,
            **{"in": number * 0.01},
            out=number * 0.01 + 0.005,
            scores=scores,
            total=0.9,
        )
        for number in range(120)
    ]
    Shots(shots=many, lengths={}).save(folder.analysis / "shots.json")
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    found = watch.watch_all(folder, Fake())
    assert found.failed == {}
    own = [each for each in found.parts if each.clip == "c001"]
    assert 0 < len(own) <= watch.MAX_PARTS
    assert watch.saved_results(folder, "c001").missing == 0
    summary = {
        each["clip"]: each for each in watch.saved_summary(folder).model_dump()["clips"]
    }
    assert summary["c001"]["parts"] == len(own)
    assert "unwatched" not in summary["c001"]


def test_a_clip_whose_shot_parts_are_too_many_is_watched_as_whole_pieces(
    folder, monkeypatch
):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    pmag("set-folder", "watch.margin=0")
    monkeypatch.setattr(watch, "MAX_PARTS", 1)
    found = watch.watch_all(folder, Fake())
    assert found.failed == {}
    assert spans([each for each in found.parts if each.clip == "c001"]) == [
        ("c001", 0, 3)
    ]
    assert watch.saved_results(folder, "c001").missing == 0


def test_results_count_the_parts_of_a_failed_clip_as_failed(folder, monkeypatch):
    pmag("set-folder", "watch.margin=0")
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Forbidden())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    watch.watch_all(folder, Fake(lambda job: "?"))
    first = pmag("watch", "--results")["clips"][0]
    assert (first["parts"], first["failed"], "notes" in first) == (2, 2, False)
    assert "not JSON" in first["reason"]


def test_the_results_summary_of_300_clips_lists_every_clip(folder, monkeypatch):
    long = ClipResult(
        clip="c001",
        start=0,
        end=20,
        watched=True,
        notes=watch.ClipNotes(action_arc="word " * 100, camera="", mood=""),
    )
    names = [f"c{number:03d}" for number in range(1, 301)]
    stubs = [SimpleNamespace(clip=name, id=name) for name in names]
    monkeypatch.setattr(watch, "clips", lambda folder: stubs)
    monkeypatch.setattr(watch, "_known_shots", lambda folder: [])
    monkeypatch.setattr(
        watch, "_kept_results", lambda *args: watch.KeptResults([long] * 3, 1)
    )
    reason = "the model said something long " * 10
    queue = watch.Queue(failed={name: reason for name in names[::2]})
    monkeypatch.setattr(watch, "_saved_queue", lambda folder: queue)
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    rows = [row for page in every_page("watch", "--results") for row in page["clips"]]
    assert [row["clip"] for row in rows] == names
    assert {len(note) for row in rows for note in row["notes"]} == {120}


def test_results_still_come_back_after_the_proxies_were_cleaned(folder, monkeypatch):
    pmag("set-folder", "watch.margin=0")
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    first = clips(folder)[0]
    shots = [shot for shot in watch._known_shots(folder) if shot.file == first.id]
    settings = folder_settings(folder).watch
    watch.watch_parts(
        folder,
        watch._clip_all_parts(folder, first, shots, settings, ready_proxy, "unsaved"),
        Fake(),
    )
    proxy_path(folder, first).unlink()
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Forbidden())
    shown = pmag("watch", "--results", "c001")
    assert (len(shown["parts"]), shown["missing"]) == (2, 0)


def test_a_recently_opened_folder_is_not_the_queue_folder(folder, tmp_path):
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    Config(active_folder=folder.root, recent_folders=[elsewhere]).save(config_path())
    refused = CliRunner().invoke(app, ["watch", "--all", "--folder", str(elsewhere)])
    assert "Only the user" in refused.output


def test_progress_json_carries_the_memory_line(folder, monkeypatch):
    Config(active_folder=folder.root).save(config_path())
    monkeypatch.setattr(
        watch.health,
        "read",
        lambda: Health.unknown().model_copy(update={"pressure": "warn"}),
    )
    assert pmag("watch", "--progress")["health"] == "Mac: memory warn"


def test_progress_offers_no_fix_after_an_error(folder):
    Config(active_folder=folder.root).save(config_path())
    write_queue(folder, error="the model is missing")
    assert "fix" not in pmag("watch", "--progress")


REFUSED_OPTIONS = [
    ["c001", "--all"],
    ["--top", "2", "--all"],
    ["--draft", "--all"],
    ["--all", "--start", "1"],
    ["--background"],
    ["--wait", "5"],
    ["--progress", "--all"],
    ["--progress", "c001"],
    ["--all", "--background", "--folder", "ROOT"],
    ["--all", "--progress", "--folder", "ROOT"],
    ["--all", "--results", "--folder", "ROOT"],
    ["--all", "c001", "--folder", "ROOT"],
    ["--results", "--folder", "ROOT"],
    ["--progress", "--folder", "ROOT"],
    ["c001", "--folder", "ROOT"],
    ["--results", "--all"],
    ["--results", "--top", "2"],
    ["--results", "--draft"],
    ["--results", "--progress"],
    ["--results", "--wait", "5"],
    ["--story"],
    ["--draft", "--top", "2"],
]


@pytest.mark.parametrize("args", REFUSED_OPTIONS)
def test_options_that_do_not_go_together_are_refused(folder, args):
    Config(active_folder=folder.root).save(config_path())
    shown = [str(folder.root) if each == "ROOT" else each for each in args]
    assert CliRunner().invoke(app, ["watch", *shown]).exit_code != 0


def test_all_and_the_queue_skip_a_left_out_clip_and_count_without_it(folder, detached):
    pmag("set", "exclude_clips=c002")
    found = watch.watch_all(folder, Fake())
    assert {each.clip for each in found.parts} == {"c001"}
    assert json.loads(queue_file(folder).read_text())["total"] == 1
    assert watch.start_queue(folder).total == 1


def test_the_top_shots_skip_a_left_out_clip_but_a_named_clip_is_still_watched(folder):
    pmag("set", "exclude_clips=c002")
    assert {each.clip for each in watch.top_parts(folder, 3)} == {"c001"}
    assert {each.clip for each in watch.clip_parts(folder, "c002", 0, 1)} == {"c002"}


def memory_gate(monkeypatch, *, give_up_at=None):
    asked = []

    def gate(kind, settings, on_wait):
        asked.append(kind)
        if len(asked) == give_up_at:
            on_wait("Waiting for memory before it: memory warn")
            raise ShortOfMemory(SHORT_OF_MEMORY)

    monkeypatch.setattr(watch.health, "wait_for_room", gate)
    return asked


def test_the_queue_waits_for_room_before_each_run(folder, monkeypatch):
    monkeypatch.setattr(watch, "WATCH_PARTS_PER_RUN", 1)
    asked = memory_gate(monkeypatch)
    watch.watch_all(folder, Fake())
    assert asked == ["watching c001", "watching c002"]


def test_a_queue_that_gives_up_for_memory_marks_the_clip_waiting_not_failed(
    folder, monkeypatch
):
    monkeypatch.setattr(watch, "WATCH_PARTS_PER_RUN", 1)
    memory_gate(monkeypatch, give_up_at=2)
    with pytest.raises(ShortOfMemory):
        watch.watch_all(folder, Fake())
    saved = json.loads(queue_file(folder).read_text())
    assert (saved["done"], saved["failed"], saved["waiting"]) == (1, {}, "c002")
    assert saved["error"] == SHORT_OF_MEMORY
    line = watch.progress_line(watch.progress(folder))
    assert line == (
        "The watching stopped after 1 of 2 clips: This Mac is short of memory. Fix: "
        "close apps or stop other work, then run it again. c002 is waiting, not "
        f"failed. To go on: {watch.START_COMMAND}"
    )


def test_a_run_ended_at_critical_pauses_the_queue_and_then_goes_on(folder, monkeypatch):
    monkeypatch.setattr(watch, "WATCH_PARTS_PER_RUN", 1)
    asked = memory_gate(monkeypatch)
    calls = []

    class Ended(Fake):
        def watch(self, jobs, scratch):
            calls.append(1)
            if len(calls) == 1:
                raise ShortOfMemory(SHORT_OF_MEMORY)
            return super().watch(jobs, scratch)

    found = watch.watch_all(folder, Ended())
    assert asked == ["watching c001", "watching c001", "watching c002"]
    assert found.failed == {}
    assert {each.clip for each in found.parts} == {"c001", "c002"}
    assert "waiting" not in json.loads(queue_file(folder).read_text())


def test_event_actions_are_the_saved_events_of_the_watched_clips(folder, monkeypatch):
    pmag("set-folder", "watch.margin=0")
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    first = clips(folder)[0]
    shots = [shot for shot in watch._known_shots(folder) if shot.file == first.id]
    settings = folder_settings(folder).watch
    parts = watch._clip_all_parts(
        folder, first, shots, settings, ready_proxy, "unsaved"
    )
    watch.watch_parts(folder, parts, Fake())
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Forbidden())
    found = watch.event_actions(folder)
    saved = {
        (event.start, event.end, event.what, event.sure)
        for result in watch.saved_results(folder, first.clip).parts
        for event in result.notes.events
    }
    assert found
    assert {(each.start, each.end, each.what, each.sure) for each in found} == saved
    assert {each.file for each in found} == {first.id}
    assert {each.source for each in found} == {"notes"}
    assert len(found) == len(set(found))
    by_clip = watch.saved_parts(folder, kept_clips(folder))
    assert by_clip["c001"] == watch.saved_results(folder, "c001").parts
    assert by_clip["c002"] == []
    ready = watch.proxy_path

    def missing_for_the_first_clip(folder, file, setup):
        if file.clip == "c001":
            raise UserError("no copy")
        return ready(folder, file, setup)

    with monkeypatch.context() as patched:
        patched.setattr(watch, "proxy_path", missing_for_the_first_clip)
        assert watch.saved_parts(folder, kept_clips(folder)) == {"c002": []}
    monkeypatch.delitem(eyes.WATCHERS, "fake")
    assert watch.saved_parts(folder, kept_clips(folder)) == {}
    assert watch.event_actions(folder) == []


def story_reply(**more):
    found = {
        "what_happens": "A person walks across a field.",
        "who": "one walker",
        "mood": "calm",
        "events": [{"start": 0.5, "end": 1.5, "what": "Walks.", "sure": True}],
    }
    return json.dumps(found | more)


def story_draft(folder, monkeypatch, length=13):
    build_two_shots(folder, monkeypatch)
    draft = newest_draft(folder)
    moving = f"testsrc=size=64x64:rate=10:duration={length}"
    ffmpeg("-y", "-f", "lavfi", "-i", moving, "-pix_fmt", "yuv420p", draft.video)
    monkeypatch.setattr(watch, "newest_draft", lambda _: draft._replace(length=length))
    return draft


def test_the_story_is_watched_in_pieces_of_the_draft_with_the_story_prompt(
    folder, monkeypatch
):
    story_draft(folder, monkeypatch)
    fake = Fake(
        lambda job: story_reply(
            who="Stands at 51.5074, -0.1278.",
            events=[{"start": 1, "end": 2, "what": "Walks.", "sure": True}],
        )
    )
    found = watch.watch_parts(
        folder, watch.draft_parts(folder, 0, None), fake, watch.STORY_VIEWING
    )
    assert [(each.clip, each.start, each.end) for each in found] == [
        ("draft", 0, 4.333),
        ("draft", 4.333, 8.667),
        ("draft", 8.667, 13),
    ]
    assert all(each.end - each.start <= 6 for each in found)
    [batch] = fake.batches
    for (job, _, _), each in zip(batch, found):
        times = watch.time_marks(each.end - each.start, 2)
        assert job.prompt == watch.story_prompt(times)
        assert job.schema == watch.story_schema(times)
    second = found[1].notes
    assert second.what_happens == "A person walks across a field."
    assert second.who == ""
    assert [(each.start, each.end) for each in second.events] == [(5.333, 6.333)]
    assert found[1].dropped == 1


def test_a_story_is_kept_for_the_same_draft_and_watched_again_for_a_changed_one(
    folder, monkeypatch
):
    draft = story_draft(folder, monkeypatch, length=5)
    fake = Fake(lambda job: story_reply())
    watch.watch_parts(
        folder, watch.draft_parts(folder, 0, None), fake, watch.STORY_VIEWING
    )
    again = watch.watch_parts(
        folder, watch.draft_parts(folder, 0, None), fake, watch.STORY_VIEWING
    )
    assert [each.watched for each in again] == [False]
    assert isinstance(again[0].notes, watch.StoryNotes)
    draft.video.write_bytes(draft.video.read_bytes() + b"x")
    changed = watch.watch_parts(
        folder, watch.draft_parts(folder, 0, None), fake, watch.STORY_VIEWING
    )
    assert [each.watched for each in changed] == [True]


def test_the_story_is_shown_as_json_and_as_one_line_per_piece(folder, monkeypatch):
    story_draft(folder, monkeypatch, length=7)
    monkeypatch.setitem(
        eyes.WATCHERS, "fake", lambda settings, limits: Fake(lambda job: story_reply())
    )
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    shown = pmag("watch", "--draft", "--story", "--start", 1, "--end", 4)
    [part] = shown["parts"]
    assert set(part["notes"]) == {"what_happens", "who", "mood", "events"}
    assert (part["clip"], part["start"], part["end"]) == ("draft", 1, 4)
    plain = CliRunner().invoke(app, ["watch", "--draft", "--story", "--end", "7"])
    assert plain.stdout.splitlines()[1:] == [
        "draft  0.00-3.50 s  A person walks across a field.",
        "draft  3.50-7.00 s  A person walks across a field.",
        "2 parts (2 watched now).",
    ]


def test_a_clip_watched_whole_before_its_shots_were_found_is_not_watched_again(
    folder, detached
):
    pmag("set-folder", "watch.margin=0")
    shots = folder.analysis / "shots.json"
    found = shots.read_bytes()
    shots.unlink()
    watch.watch_all(folder, Fake())
    shots.write_bytes(found)
    fake = Fake()
    again = watch.watch_all(folder, fake)
    assert fake.batches == []
    assert [(each.clip, each.start) for each in again.parts] == [
        ("c001", 0),
        ("c002", 0),
    ]
    assert watch.saved_results(folder, "c001").missing == 0


def test_a_clip_added_while_the_queue_runs_is_watched_before_it_ends(folder):
    pmag("set", "exclude_clips=c002")

    class Adds(Fake):
        def watch(self, jobs, scratch):
            pmag("set", "exclude_clips=null")
            return super().watch(jobs, scratch)

    found = watch.watch_all(folder, Adds())
    assert {each.clip for each in found.parts} == {"c001", "c002"}
    last = json.loads(queue_file(folder).read_text())
    assert (last["total"], last["done"]) == (2, 2)


def test_proxies_name_the_kept_clips_not_watched_yet(folder, detached):
    pmag("set", "exclude_clips=c002")
    assert pmag("proxies")["unwatched"] == ["c001"]
    watch.watch_all(folder, Fake())
    assert pmag("proxies")["unwatched"] == []


def test_a_clip_the_queue_failed_on_is_not_listed_as_unwatched(folder, detached):
    watch.watch_all(folder, Fake(lambda job: "?"))
    assert watch.watch_gaps(folder).not_watched == []


def test_status_tells_clips_not_watched_from_failed_ones(folder, detached):
    def counted():
        found = pmag("status")
        assert found["clips_without_a_written_note"] == 2
        return found["clips_not_watched"], found.get("clips_failed_to_watch")

    assert counted() == (2, None)
    pmag("set", "exclude_clips=c002")
    watch.watch_all(folder, Fake())
    pmag("set", "exclude_clips=null")
    assert counted() == (1, None)
    watch.watch_all(folder, Fake(lambda job: "?"))
    assert counted() == (0, 1)
    pmag("watch", "c002")
    assert list(watch.failed_clips(folder)) == ["c002"]
    assert counted() == (0, None)
    Config(active_folder=folder.root, watcher="gone").save(config_path())
    assert counted() == (None, None)


def test_shot_parts_that_are_all_saved_stay_the_parts_of_the_clip(folder, detached):
    pmag("set-folder", "watch.margin=0")
    watch.watch_all(folder, Fake())
    watch.watch_parts(folder, watch.clip_parts(folder, "c001", 0, None), Fake())
    assert spans(watch.saved_results(folder, "c001").parts) == [
        ("c001", 0.4, 1.2),
        ("c001", 2, 3),
    ]


def test_the_queue_waits_for_a_clips_proxy_instead_of_failing_it(folder):
    second = clips(folder)[1]
    proxy_path(folder, second).unlink()
    found = watch.watch_all(folder, Fake())
    assert ({each.clip for each in found.parts}, found.failed) == ({"c001"}, {})


def test_the_queue_does_not_start_before_the_proxies(folder, detached):
    for file in clips(folder):
        proxy_path(folder, file).unlink()
    with pytest.raises(UserError, match="pmag proxies"):
        watch.start_queue(folder)


def test_a_clip_without_a_proxy_is_not_listed_as_unwatched(folder, detached):
    proxy_path(folder, clips(folder)[1]).unlink()
    assert watch.watch_gaps(folder).not_watched == ["c001"]


def test_only_known_camera_places_and_sound_sources_are_kept(folder):
    reply = notes_reply(
        camera_in="A car or bus.", sound_sources=["a  train", "Birds", "birds"]
    )
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert (found.notes.camera_in, found.notes.sound_sources) == (
        "a car or bus",
        ["a train", "birds"],
    )
    for odd in (["a train", "a dragon"], [{"name": "a train"}]):
        unlisted = notes_reply(sound_sources=odd)
        [found] = watch_clip(
            folder, "c001", 2, 3, Fake(lambda job, reply=unlisted: reply)
        )
        assert found.notes.sound_sources is None
    odd = notes_reply(camera_in=None, sound_sources="birds")
    [found] = watch_clip(folder, "c001", 1, 2, Fake(lambda job: odd))
    assert (found.notes.camera_in, found.notes.sound_sources) == ("", None)
    assert found.notes.action_arc


def test_still_shapes_are_kept_with_a_known_place_in_the_frame(folder):
    clock = {"what": "a round clock", "where": "Upper Center."}
    reply = notes_reply(
        shapes=[{"what": "a tower", "where": "far away"}, {"where": "lower left"}]
        + [clock] * 4,
        light="warm, low, from the left",
    )
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert [(each.what, each.where) for each in found.notes.shapes] == [
        ("a round clock", "upper centre")
    ] * watch.MAX_SHAPES
    assert found.notes.light == "warm, low, from the left"


@pytest.mark.parametrize("answer", [None, {}, "a tower", ["a tower", None], [{}]])
def test_an_unreadable_answer_on_shapes_or_light_keeps_the_rest(folder, answer):
    light = answer if not isinstance(answer, str) else None
    reply = notes_reply(shapes=answer, light=light)
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert found.notes.action_arc
    assert (found.notes.shapes, found.notes.light) == ([], "")


def test_shapes_and_light_never_keep_a_place(folder):
    spot = "48.85837, 2.294481"
    reply = notes_reply(shapes=[{"what": spot, "where": "lower left"}], light=spot)
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert (found.notes.shapes, found.notes.light, found.dropped) == ([], "", 2)


def test_sights_are_read_from_the_saved_watch_of_a_clip(folder, monkeypatch):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    pmag("set-folder", "watch.margin=0")
    monkeypatch.setattr(watch, "MAX_PARTS", 1)
    reply = notes_reply(camera_in="on foot", sound_sources=["birds"])
    watch.watch_all(folder, Fake(lambda job: reply))
    assert sight.sights(folder, "c001") == [
        sight.Sight(0, 3, {"on foot", "birds"}, True)
    ]
    assert sight.sights(folder, "c009") == []


def test_a_part_with_an_answer_off_the_list_is_not_complete(folder, monkeypatch):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    pmag("set-folder", "watch.margin=0")
    monkeypatch.setattr(watch, "MAX_PARTS", 1)
    reply = notes_reply(camera_in="on foot", sound_sources=["a stream", "birds"])
    watch.watch_all(folder, Fake(lambda job: reply))
    assert sight.sights(folder, "c001") == [sight.Sight(0, 3, {"on foot"}, False)]


def test_the_prompt_offers_every_choice():
    prompt = watch.clip_prompt([0, 3])
    assert f"at most {watch.MAX_EVENTS} objects" in prompt
    assert f"at most {watch.MAX_AWKWARD} objects" in prompt
    assert f"at most {watch.MAX_SHAPES} objects" in prompt
    choices = watch.CAMERA_PLACES + watch.SOUND_SOURCES + watch.FRAME_PLACES
    assert all(name in prompt for name in choices)


def test_camera_words_are_measured_and_keep_the_shake_the_model_saw(
    folder, monkeypatch
):
    steps = [
        MotionStep(start=0, dx=0, dy=0, zoom=0, jitter=0),
        MotionStep(start=0.5, dx=0, dy=0, zoom=1, jitter=0),
    ]
    monkeypatch.setattr(analyse, "_steps_around", lambda *_: steps)
    fake = Fake(lambda job: notes_reply(camera="static, handheld"))
    [found] = watch_clip(folder, "c001", 0, 1, fake)
    assert found.notes.camera == "static 0-0.5 s, push in 0.5-1 s, handheld"
    assert watch_clip(folder, "c001", 0, 1, fake)[0].notes == found.notes


def test_the_model_answers_for_the_camera_when_it_cannot_be_measured(
    folder, monkeypatch
):
    def unreadable(*_):
        raise UserError("The copy can't be read.")

    monkeypatch.setattr(analyse, "_steps_around", unreadable)
    [found] = watch_clip(folder, "c001", 0, 1, Fake())
    assert found.notes.camera == "static"


def test_a_reply_is_saved_before_its_camera_is_measured(folder, monkeypatch):
    def broken(*_):
        raise RuntimeError

    monkeypatch.setattr(watch, "camera_segments", broken)
    with pytest.raises(RuntimeError):
        watch_clip(folder, "c001", 0, 1, Fake())
    [found] = watch_clip(folder, "c001", 0, 1, Fake())
    assert (found.watched, found.notes.mood) == (False, "calm")


def test_moves_of_a_part_match_those_of_the_whole_clip(folder):
    file = next(each for each in library(folder).files if each.clip == "c001")
    alone = analyse._steps_around(folder, file, 1, 3)
    whole = analyse.clip_features(folder, file).steps
    assert alone == [each for each in whole if 1 <= each.start < 3]


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("A boat passes the Sydney Opera House.", "A boat passes the [name]."),
        ("Bondi Beach is busy, and Sam waves.", "[name] is busy, and [name] waves."),
        (
            "A man in a T-shirt waves. He laughs.",
            "A man in a T-shirt waves. He laughs.",
        ),
        ("A TV shows a game.", "A TV shows a game."),
        ("A view of Mt. Fuji at dawn", "A view of [name]. [name] at dawn"),
        ("A sign (St. Pancras) glows", "A sign [name]. [name]) glows"),
        ("A sign says “Paris” on a wall", "A sign says [name]” on a wall"),
        ("A sign reads 48.8584 North, 2.2945 East", ""),
    ],
)
def test_names_are_left_out_of_what_the_model_says(said, kept):
    assert watch.Cleaner().text(said) == kept


def test_capitalised_moods_are_kept():
    reply = notes_reply(mood="Warm, Nostalgic", light="Low, Golden")
    part = watch.Part("k", Path("x"), "c001", 0, 1, (64, 64))
    notes = watch.read_reply(reply, part).notes
    assert (notes.mood, notes.light) == ("Warm, Nostalgic", "Low, Golden")


def test_a_clip_is_unread_until_its_results_were_shown_and_again_when_they_change(
    folder, monkeypatch
):
    pmag("set-folder", "watch.margin=0")
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert watch.unread_results(folder) == []
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    watch.watch_all(folder, Fake())
    assert watch.unread_results(folder) == ["c001", "c002"]
    pmag("watch", "--results", "c001")
    assert watch.unread_results(folder) == ["c002"]
    pmag("watch", "--results")
    assert watch.unread_results(folder) == []
    pmag("set-folder", "watch.margin=0.2")
    watch.watch_all(folder, Fake())
    assert watch.unread_results(folder) == ["c001", "c002"]
    pmag("set", "exclude_clips=c002")
    assert watch.unread_results(folder) == ["c001"]


def test_only_the_clips_on_the_page_of_results_that_was_shown_are_read(
    folder, monkeypatch
):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    watch.watch_all(folder, Fake())
    monkeypatch.setattr(cli, "PAGE_LIMIT", 100)
    assert [row["clip"] for row in pmag("watch", "--results")["clips"]] == ["c001"]
    assert watch.unread_results(folder) == ["c002"]


def test_a_clip_is_read_once_claude_was_shown_every_part(folder, monkeypatch):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    pmag("set-folder", "watch.max_seconds=1", "watch.margin=0")
    watch.watch_all(folder, Fake())
    pmag("watch", "--results", "c001")
    assert "c001" in watch.unread_results(folder)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr(cli, "PAGE_LIMIT", 100)
    pages = pmag("watch", "--results", "c001")["pages"]
    assert pages > 1
    for page in range(pages, 1, -1):
        assert "c001" in watch.unread_results(folder)
        pmag("watch", "--results", "c001", "--page", str(page))
    assert "c001" not in watch.unread_results(folder)


def test_an_unreadable_list_of_read_results_counts_as_empty(folder, monkeypatch):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings, limits: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    watch.watch_all(folder, Fake())
    (folder.state / "watch-read.json").write_text("{")
    assert watch.unread_results(folder) == ["c001", "c002"]
    pmag("watch", "--results")
    assert watch.unread_results(folder) == []


STILL_GOOD = watch.CLIP_NOTES_STILL_GOOD[0]


def older_notes(folder, monkeypatch, asked, written_as=int, **more):
    def source(watcher, settings, _):
        return watch._asked_source(watcher, settings, asked, written_as)

    with monkeypatch.context() as older:
        older.setattr(watch, "_source", source)
        older.setattr(watch, "CLIP_NOTES_STILL_GOOD", ())
        older.setattr(watch, "camera_segments", lambda *_: [])
        older.setattr(watch.Cleaner, "text", lambda _, text: text)
        watch.watch_all(folder, Fake(lambda job: notes_reply(**more)))


@pytest.mark.parametrize(
    "asked", [STILL_GOOD, watch.Asked(Fake.version, watch.PROMPT_VERSION)]
)
def test_notes_are_kept_when_a_folder_setting_is_saved_for_the_first_time(
    folder, monkeypatch, asked
):
    fake = Fake()
    older_notes(folder, monkeypatch, asked)
    pmag("set-folder", "health.parts_at_once=1")
    watch.watch_all(folder, fake)
    assert fake.batches == []


def test_notes_saved_under_settings_written_with_a_decimal_point_are_kept(
    folder, monkeypatch
):
    older_notes(folder, monkeypatch, STILL_GOOD, written_as=float)
    fake = Fake()
    watch.watch_all(folder, fake)
    assert fake.batches == []


def test_older_notes_that_are_still_good_are_kept_and_brought_up_to_date(
    folder, monkeypatch
):
    older_notes(
        folder,
        monkeypatch,
        STILL_GOOD,
        action_arc="A boat passes the Sydney Opera House.",
        camera="static, handheld",
    )
    fake = Fake()
    found = watch.watch_all(folder, fake)
    assert (fake.batches, found.failed) == ([], {})
    assert len(found.parts) == 2
    for part in found.parts:
        assert part.notes.action_arc == "A boat passes the [name]."
        assert part.notes.camera.endswith(" s, handheld")
        [event] = part.notes.events
        assert part.start < event.start < event.end < part.end


def test_notes_from_questions_that_are_not_still_good_are_watched_again(
    folder, monkeypatch
):
    older_notes(folder, monkeypatch, STILL_GOOD._replace(prompt_version=1))
    fake = Fake()
    watch.watch_all(folder, fake)
    assert sum(len(batch) for batch in fake.batches) == 2


def test_newer_notes_win_over_older_ones(folder, monkeypatch):
    watch.watch_all(folder, Fake(lambda job: notes_reply(mood="new")))
    older_notes(folder, monkeypatch, STILL_GOOD, mood="old")
    found = watch.watch_all(folder, Fake())
    assert {part.notes.mood for part in found.parts} == {"new"}


def test_older_notes_that_cannot_be_read_are_watched_again(folder, monkeypatch):
    older_notes(folder, monkeypatch, STILL_GOOD)
    for path in (folder.analysis / "watch").glob("*.json"):
        path.write_text("broken")
    fake = Fake()
    found = watch.watch_all(folder, fake)
    assert (len(found.parts), found.failed) == (2, {})
