import json
import shutil
from pathlib import Path

import pytest
from helpers import build_two_shots, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import eyes, watch
from pocketmagpie.analyse import Scores, Shot, Shots
from pocketmagpie.cli import app
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library
from pocketmagpie.sheets import newest_draft
from pocketmagpie.state import Config, UserError, config_path, open_folder
from pocketmagpie.tools import run_tool

EDGE = 192
SMALL_EDGE = 64


def notes_reply(**more):
    found = {
        "action_arc": "A person walks across.",
        "camera": "static",
        "mood": "calm",
        "reveal_at": None,
        "best_in": 0.5,
        "best_out": 1.5,
        "awkward": [],
    }
    return json.dumps(found | more)


def checklist_reply(**more):
    found = {"defects": [], "pacing": "Even."}
    return json.dumps(found | more)


def default_reply(job):
    return checklist_reply() if "finished reel" in job.prompt else notes_reply()


class Fake:
    name = "fake"
    version = "1"
    model = Path("/models/watch-test")

    def __init__(self, reply=default_reply):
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
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), EDGE)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        make_proxies(open_folder(made))
    return made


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
    Shots(shots=shots, lengths={}).save(project_folder(folder) / "shots.json")
    return folder


def watch_clip(folder, clip, start, end, watcher=None):
    return watch.watch_parts(
        folder, watch.clip_parts(folder, clip, start, end), watcher
    )


def watch_draft(folder, start, end, watcher=None):
    return watch.watch_parts(folder, watch.draft_parts(folder, start, end), watcher)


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
    assert list((folder.state / "cache/watch").glob("*.mp4")) == []
    assert list((folder.state / "cache/watch").glob("work-*")) == []


def test_times_come_back_in_seconds_of_the_clip_and_those_outside_the_part_are_dropped(
    folder,
):
    reply = notes_reply(
        reveal_at=0.7,
        best_in=0.2,
        best_out=1.0,
        awkward=[{"at": 0.3, "why": "A jolt."}, {"at": 9, "why": "Nowhere."}],
    )
    [found] = watch_clip(folder, "c001", 1, 2, Fake(lambda job: reply))
    notes = found.notes
    assert (notes.reveal_at, notes.best_in, notes.best_out) == (1.7, 1.2, 2)
    assert [(each.at, each.why) for each in notes.awkward] == [(1.3, "A jolt.")]
    assert found.watched

    outside = notes_reply(reveal_at=-3, best_in=0.5, best_out=7)
    [found] = watch_clip(folder, "c002", 0, 1, Fake(lambda job: outside))
    assert found.notes.reveal_at is None
    assert (found.notes.best_in, found.notes.best_out) == (None, None)


def test_a_best_part_that_ends_before_it_starts_is_dropped(folder):
    reply = notes_reply(best_in=0.9, best_out=0.4)
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert (found.notes.best_in, found.notes.best_out) == (None, None)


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
    assert second.notes.camera == "static"
    assert len(list((folder.state / "cache/watch").glob("*.json"))) == 1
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
        return notes_reply(camera=f"{job.prompt.split()[3]} s")

    short = watch.clip_parts(folder, "c001", 0, 1)
    long = watch.clip_parts(folder, "c002", 0, 1.5)
    fake = Fake(reply)
    found = watch.watch_parts(folder, [*short, *long, *short], fake)
    assert [each.notes.camera for each in found] == ["1.0 s", "1.5 s", "1.0 s"]
    assert [len(batch) for batch in fake.batches] == [2]
    for path in (folder.state / "cache/watch").glob("*.json"):
        saved = watch.ClipResult.load(path)
        assert saved.notes.camera == (
            "1.0 s" if "-0.000-1.000-" in path.name else "1.5 s"
        )
    assert len(list((folder.state / "cache/watch").glob("*.json"))) == 2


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
        awkward=[
            {"at": 0.5, "why": "Faces 40.7128° north."},
            {"at": 0.6, "why": "Blur."},
        ],
    )
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert found.notes.action_arc == ""
    assert found.notes.mood == "warm"
    assert [each.why for each in found.notes.awkward] == ["Blur."]
    assert found.dropped == 2
    assert json.loads(found.model_dump_json())["dropped"] == 2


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
    [name] = [path.name for path in (folder.state / "cache/watch").glob("*.json")]
    assert name.startswith(f"{library(folder).files[0].id}-0.000-1.000-")


@pytest.mark.parametrize("setting", ["watch.fps=3", "watch.long_edge=100"])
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
    monkeypatch.setattr(watch, "PROMPT_VERSION", watch.PROMPT_VERSION + 1)
    assert watch_clip(folder, "c001", 0, 1, Fake())[0].watched
    monkeypatch.setattr(eyes, "model_fingerprint", lambda: "changed")
    assert watch_clip(folder, "c001", 0, 1, Fake())[0].watched


def test_the_prompt_asks_for_json_and_never_for_places():
    for prompt in (watch.CLIP_PROMPT, watch.DRAFT_PROMPT):
        text = prompt.format(length=4)
        assert "JSON" in text
        for word in (
            "Never name a place",
            "city",
            "country",
            "landmark",
            "written text",
        ):
            assert word in text
    assert "best_in" in watch.CLIP_PROMPT
    assert "pacing" in watch.DRAFT_PROMPT


def test_the_draft_is_watched_in_reel_seconds_in_pieces(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("set-folder", "watch.max_seconds=1")
    defect = {"at": 0.25, "kind": "jolt", "why": "Shake."}
    odd = {"at": 0.5, "kind": "wobble", "why": "Odd."}
    late = {"at": 5, "kind": "jolt", "why": "Too late."}

    def reply(job):
        return checklist_reply(defects=[defect, odd, late], pacing="Slow start.")

    found = watch_draft(folder, 0, None, Fake(reply))
    assert [(each.start, each.end, each.draft) for each in found] == [
        (0, 0.55, True),
        (0.55, 1.1, True),
    ]
    first, second = found
    assert not hasattr(first, "clip")
    assert [(d.at, d.kind) for d in first.checklist.defects] == [
        (0.25, "jolt"),
        (0.5, "other"),
    ]
    assert [d.at for d in second.checklist.defects] == [0.8, 1.05]
    assert first.checklist.pacing == "Slow start."


def test_only_ten_defects_and_five_awkward_moments_are_kept(folder):
    many = [{"at": 0.1, "why": "x"}] * 9
    [found] = watch_clip(
        folder, "c001", 0, 1, Fake(lambda job: notes_reply(awkward=many))
    )
    assert len(found.notes.awkward) == 5
    part = watch.Part("k", Path("/x"), None, 0, 1, (2, 2))
    text = checklist_reply(defects=[{"at": 0.1, "kind": "jolt", "why": "x"}] * 12)
    assert len(watch.read_reply(text, part).checklist.defects) == 10


def test_a_reply_without_a_needed_field_says_which(folder):
    reply = json.dumps({"action_arc": "x", "camera": "y", "mood": "z"})
    [found] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert found.failed == "The model's reply had no valid best_in."


def test_watch_settings_are_folder_settings_that_set_folder_changes(folder):
    shown = pmag("set-folder")["watch"]
    assert shown == {
        "top": 20,
        "margin": 1,
        "max_seconds": 20,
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
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    shown = pmag("watch", "c001", "--start", 0.5, "--end", 2)
    [part] = shown["parts"]
    assert set(shown) == {"parts"}
    assert set(part) == {"clip", "start", "end", "watched", "notes", "dropped"}
    assert part["notes"]["best_in"] == 1
    assert (part["clip"], part["watched"]) == ("c001", True)
    plain = CliRunner().invoke(app, ["watch", "c001", "--start", "0.5", "--end", "2"])
    assert plain.stdout.splitlines() == [
        "c001  0.50-2.00 s  best 1.00-2.00 s, 0 awkward: A person walks across.",
        "1 parts (0 watched now).",
    ]
    top = pmag("watch", "--top", 2)
    assert [each["clip"] for each in top["parts"]] == ["c001", "c002"]


def test_cli_watches_the_draft_and_refuses_a_clip_with_it(folder, monkeypatch):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings: Fake())
    Config(active_folder=folder.root, watcher="fake").save(config_path())
    build_two_shots(folder, monkeypatch)
    [part] = pmag("watch", "--draft")["parts"]
    assert part["draft"] is True
    assert "clip" not in part
    assert part["checklist"] == {"defects": [], "pacing": "Even."}
    for arguments in (["watch", "c001", "--draft"], ["watch", "c001", "--top", "2"]):
        assert CliRunner().invoke(app, arguments).exit_code != 0
    assert CliRunner().invoke(app, ["watch", "--start", "1"]).exit_code != 0


def test_failed_parts_show_the_reason_in_both_forms(folder, monkeypatch):
    monkeypatch.setitem(eyes.WATCHERS, "fake", lambda settings: Fake(lambda job: "?"))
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
    reply = notes_reply(reveal_at=-edge, best_in=0, best_out=2 + edge)
    found = watch.read_reply(reply, part(start=10)).notes
    assert (found.reveal_at, found.best_in, found.best_out) == (10, 10, 12)
    beyond = notes_reply(reveal_at=-edge * 2, best_in=0, best_out=2 + edge * 2)
    found = watch.read_reply(beyond, part(start=10)).notes
    assert (found.reveal_at, found.best_in, found.best_out) == (None, None, None)
    exactly = notes_reply(best_in=1, best_out=1)
    assert watch.read_reply(exactly, part()).notes.best_in is None


@pytest.mark.parametrize("text", ["no braces", "} then {", "{", '{"a": 1} tail }'])
def test_a_reply_that_has_no_json_object_is_refused(text):
    with pytest.raises(ValueError):
        watch.read_reply(text, part())


def test_a_failed_draft_part_says_it_is_the_draft_and_a_failed_clip_part_names_the_clip(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    [draft] = watch_draft(folder, 0, None, Fake(lambda job: "no"))
    assert (draft.draft, draft.watched) == (True, True)
    assert draft.failed
    [clip] = watch_clip(folder, "c001", 0, 1, Fake(lambda job: "no"))
    assert (clip.clip, clip.watched, clip.failed is None) == ("c001", True, False)
    assert json.loads(draft.model_dump_json()).keys() == {
        "draft",
        "start",
        "end",
        "watched",
        "failed",
        "dropped",
    }


def test_the_draft_checklist_keeps_the_dropped_count(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    why = "Near 51.5074, -0.1278."
    reply = checklist_reply(defects=[{"at": 0.1, "kind": "jolt", "why": why}])
    [first] = watch_draft(folder, 0, None, Fake(lambda job: reply))
    assert (first.dropped, first.watched) == (1, True)
    assert first.checklist.defects == []


def test_the_draft_is_the_current_draft_at_the_size_of_the_draft(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("set-folder", "watch.long_edge=1920")
    fake = Fake()
    watch_draft(folder, 0, None, fake)
    size = newest_draft(folder).size
    [[(_, stream, _)]] = fake.batches
    assert (stream["width"], stream["height"]) == (size.width, size.height)
    [found, *_] = watch.draft_parts(folder, 0, None)
    assert found.source.parent == folder.state / "renders"
    assert found.source.name.endswith(".mp4") and "-draft-" in found.source.name
    assert found.key == found.source.stem
    assert any(
        path.name.startswith(found.key)
        for path in (folder.state / "cache/watch").glob("*.json")
    )
    with pytest.raises(UserError, match="nothing to watch from 9 to 1.1 s. The draft"):
        watch.draft_parts(folder, 9, None)
    [only] = watch.draft_parts(folder, 0.5, 0.9)
    assert (only.start, only.end) == (0.5, 0.9)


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


def test_a_clip_part_and_a_draft_part_ask_for_their_own_answers(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    fake = Fake()
    watch_clip(folder, "c001", 0, 1, fake)
    watch_draft(folder, 0, 0.6, fake)
    [[(clip, _, _)], [(draft, _, _)]] = fake.batches
    assert clip.max_tokens == watch.CLIP_MAX_TOKENS
    assert draft.max_tokens == watch.DRAFT_MAX_TOKENS
    assert clip.prompt == watch.CLIP_PROMPT.format(length=1)
    assert draft.prompt == watch.DRAFT_PROMPT.format(length=0.6)


def test_the_cache_name_has_the_part_and_twelve_characters_of_what_it_depends_on(
    folder,
):
    watch_clip(folder, "c001", 0, 1, Fake())
    [name] = [path.name for path in (folder.state / "cache/watch").glob("*.json")]
    assert len(name.rsplit("-", 1)[1].removesuffix(".json")) == 12
    assert "b2:" not in name


def test_a_part_with_no_length_is_refused_and_a_photo_is_not_a_clip(folder):
    with pytest.raises(UserError, match="nothing to watch from 1 to 1 s"):
        watch.clip_parts(folder, "c001", 1, 1)


def test_there_must_be_shots_to_watch_the_best_ones(folder):
    Shots(shots=[], lengths={}).save(project_folder(folder) / "shots.json")
    with pytest.raises(UserError, match="no shots to watch. Fix: pmag analyse"):
        watch.top_parts(folder, None)


def test_a_line_says_what_was_watched_in_the_part():
    notes = watch.ClipNotes(
        action_arc="Walks.",
        camera="static",
        mood="calm",
        reveal_at=None,
        best_in=1,
        best_out=2.5,
        awkward=[watch.Awkward(at=1.2, why="x")],
    )
    result = watch.ClipResult(clip="c001", start=0, end=3, watched=True, notes=notes)
    assert (
        watch.summary(result)
        == "c001  0.00-3.00 s  best 1.00-2.50 s, 1 awkward: Walks."
    )
    bare = notes.model_copy(update={"best_in": None, "best_out": None})
    dropped = result.model_copy(update={"notes": bare, "dropped": 2})
    assert watch.summary(dropped) == (
        "c001  0.00-3.00 s  no best part, 1 awkward: Walks. (2 texts dropped)"
    )
    checklist = watch.Checklist(
        defects=[watch.Defect(at=1, kind="jolt", why="x")], pacing="Even."
    )
    draft = watch.DraftResult(start=0, end=3, watched=True, checklist=checklist)
    assert watch.summary(draft) == "draft  0.00-3.00 s  1 defects: Even."
    broken = watch.DraftResult(start=0, end=3, watched=True, failed="no")
    assert watch.summary(broken) == "draft  0.00-3.00 s  failed: no"
    long = result.model_copy(
        update={"notes": notes.model_copy(update={"action_arc": "w" * 500})}
    )
    assert len(watch.summary(long)) == watch.SUMMARY_CHARACTERS


def test_the_chosen_watcher_is_made_from_the_settings(monkeypatch, tmp_path):
    made = []
    monkeypatch.setitem(
        eyes.WATCHERS, "fake", lambda settings: made.append(settings) or Fake()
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


def test_a_watched_draft_part_comes_back_from_the_cache_as_not_watched(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    first = watch_draft(folder, 0, 0.5, Fake())
    again = watch_draft(folder, 0, 0.5, Fake(lambda job: pytest.fail("watched again")))
    assert [each.watched for each in first + again] == [True, False]
    assert again[0].checklist == first[0].checklist
    assert again[0].draft is True
