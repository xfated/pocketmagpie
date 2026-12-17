import hashlib
import json
import shutil
from pathlib import Path

import pytest
from helpers import build_two_shots, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import eyes, watch
from pocketmagpie.analyse import Scores, Shot, Shots
from pocketmagpie.cli import app
from pocketmagpie.eyes import Job, LocalWatcher, ModelList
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


def spans(found):
    return [(each.clip, each.start, each.end) for each in found]


def test_the_best_windows_are_widened_by_the_margin_and_kept_inside_the_clip(folder):
    found = watch.watch_top(folder, 2, Fake())
    length = {file.clip: file.video.duration for file in library(folder).files}
    assert spans(found) == [("c001", 0, 2.2), ("c002", 0, min(3.2, length["c002"]))]


def test_without_a_number_the_setting_decides_how_many_windows_are_watched(folder):
    assert len(watch.watch_top(folder, None, Fake())) == 3
    pmag("set-folder", "watch.top=1", "watch.margin=0")
    found = watch.watch_top(folder, None, Fake())
    assert spans(found) == [("c001", 0.4, 1.2)]


def test_a_part_longer_than_the_limit_is_watched_in_pieces():
    assert watch.pieces(1, 7, 2) == [(1, 3), (3, 5), (5, 7)]
    assert watch.pieces(0, 5, 2) == [(0, 1.667), (1.667, 3.333), (3.333, 5)]
    assert watch.pieces(0, 2, 2) == [(0, 2)]


def test_a_clip_is_watched_in_pieces_of_the_longest_part(folder):
    pmag("set-folder", "watch.max_seconds=1")
    found = watch.watch_clip(folder, "c001", 0.5, 2.5, Fake())
    assert spans(found) == [("c001", 0.5, 1.5), ("c001", 1.5, 2.5)]


def test_a_clip_that_is_not_there_or_a_range_without_footage_is_refused(folder):
    with pytest.raises(UserError, match="c009 isn't a clip"):
        watch.clip_parts(folder, "c009", 0, None)
    with pytest.raises(UserError, match="nothing to watch from 5 to 3.*c001 is"):
        watch.clip_parts(folder, "c001", 5, None)


def test_the_small_copy_has_the_settings_no_sound_and_is_deleted_afterwards(folder):
    pmag("set-folder", f"watch.long_edge={SMALL_EDGE}", "watch.fps=4")
    fake = Fake()
    watch.watch_clip(folder, "c002", 0, 1.5, fake)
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
    [found] = watch.watch_clip(folder, "c001", 1, 2, Fake(lambda job: reply))
    notes = found.notes
    assert (notes.reveal_at, notes.best_in, notes.best_out) == (1.7, 1.2, 2)
    assert [(each.at, each.why) for each in notes.awkward] == [(1.3, "A jolt.")]
    assert found.watched

    outside = notes_reply(reveal_at=-3, best_in=0.5, best_out=7)
    [found] = watch.watch_clip(folder, "c002", 0, 1, Fake(lambda job: outside))
    assert found.notes.reveal_at is None
    assert (found.notes.best_in, found.notes.best_out) == (None, None)


def test_a_best_part_that_ends_before_it_starts_is_dropped(folder):
    reply = notes_reply(best_in=0.9, best_out=0.4)
    [found] = watch.watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert (found.notes.best_in, found.notes.best_out) == (None, None)


def test_a_reply_that_is_not_valid_is_asked_again_once_and_then_saved_as_failed(folder):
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
    first, second = watch.watch_clip(folder, "c001", 0, 2, fake)
    assert [len(batch) for batch in fake.batches] == [2, 2]
    assert first.failed == "The model's reply was not JSON."
    assert first.notes is None
    assert second.failed is None
    assert second.notes.camera == "static"
    again = watch.watch_clip(folder, "c001", 0, 2, Fake())
    assert [each.failed for each in again] == [first.failed, None]
    assert [each.watched for each in again] == [False, False]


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
    found = watch.watch_clip(folder, "c001", 0, 2, fake)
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
    [found] = watch.watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
    assert found.notes.action_arc == ""
    assert found.notes.mood == "warm"
    assert [each.why for each in found.notes.awkward] == ["Blur."]
    assert found.dropped == 2
    assert json.loads(found.model_dump_json())["dropped"] == 2


def test_a_part_that_was_watched_is_not_watched_again(folder):
    first = Fake()
    [made] = watch.watch_clip(folder, "c001", 0, 1, first)
    assert made.watched
    second = Fake()
    [kept] = watch.watch_clip(folder, "c001", 0, 1, second)
    assert not kept.watched
    assert kept.notes == made.notes
    assert (second.batches, second.checked) == ([], 0)
    assert first.checked == 1
    [name] = [path.name for path in (folder.state / "cache/watch").glob("*.json")]
    assert name.startswith(f"{library(folder).files[0].id}-0.000-1.000-")


@pytest.mark.parametrize("setting", ["watch.fps=3", "watch.long_edge=100"])
def test_a_changed_setting_of_the_small_copy_watches_the_part_again(folder, setting):
    watch.watch_clip(folder, "c001", 0, 1, Fake())
    pmag("set-folder", setting)
    [found] = watch.watch_clip(folder, "c001", 0, 1, Fake())
    assert found.watched


def test_another_model_or_prompt_watches_the_part_again(folder, monkeypatch):
    watch.watch_clip(folder, "c001", 0, 1, Fake())
    other = Fake()
    other.model = Path("/models/another")
    assert watch.watch_clip(folder, "c001", 0, 1, other)[0].watched
    monkeypatch.setattr(watch, "PROMPT_VERSION", 2)
    assert watch.watch_clip(folder, "c001", 0, 1, Fake())[0].watched
    monkeypatch.setattr(eyes, "model_fingerprint", lambda: "changed")
    assert watch.watch_clip(folder, "c001", 0, 1, Fake())[0].watched


def test_the_prompt_asks_for_json_and_never_for_places():
    for prompt in (watch.CLIP_PROMPT, watch.DRAFT_PROMPT):
        text = prompt.format(length=4)
        assert "JSON" in text
        assert "Never name a place" in text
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

    found = watch.watch_draft(folder, 0, None, Fake(reply))
    assert [(each.start, each.end, each.draft) for each in found] == [
        (0, 0.55, True),
        (0.55, 1.1, True),
    ]
    first, second = found
    assert first.clip is None
    assert [(d.at, d.kind) for d in first.checklist.defects] == [
        (0.25, "jolt"),
        (0.5, "other"),
    ]
    assert [d.at for d in second.checklist.defects] == [0.8, 1.05]
    assert first.checklist.pacing == "Slow start."


def test_only_ten_defects_and_five_awkward_moments_are_kept(folder):
    many = [{"at": 0.1, "why": "x"}] * 9
    [found] = watch.watch_clip(
        folder, "c001", 0, 1, Fake(lambda job: notes_reply(awkward=many))
    )
    assert len(found.notes.awkward) == 5
    part = watch.Part("k", Path("/x"), None, 0, 1, (2, 2))
    text = checklist_reply(defects=[{"at": 0.1, "kind": "jolt", "why": "x"}] * 12)
    assert len(watch.read_reply(text, part).checklist.defects) == 10


def test_json_in_a_code_block_or_after_words_is_read():
    part = watch.Part("k", Path("/x"), "c001", 0, 2, (2, 2))
    for text in (
        f"```json\n{notes_reply()}\n```",
        f"Here you go: {notes_reply()} Done.",
    ):
        assert watch.read_reply(text, part).notes.camera == "static"


def test_a_reply_without_a_needed_field_says_which(folder):
    reply = json.dumps({"action_arc": "x", "camera": "y", "mood": "z"})
    [found] = watch.watch_clip(folder, "c001", 0, 1, Fake(lambda job: reply))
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


def test_a_saved_config_has_no_watch_settings_unless_they_were_set(tmp_path):
    Config().save(config_path())
    assert "watch" not in config_path().read_text()
    Config(watcher="fake").save(config_path())
    assert json.loads(config_path().read_text()) == {"watcher": "fake"}


def test_an_unknown_watcher_setting_names_the_choices(folder):
    Config(active_folder=folder.root, watcher="nope").save(config_path())
    with pytest.raises(UserError, match="no watcher nope.*local"):
        watch.watch_clip(folder, "c001", 0, 1)


def test_the_model_setting_is_a_path_with_a_default():
    assert eyes.model_path(Config()).name == "qwen3-vl-4b-instruct-4bit"
    assert eyes.model_path(Config(watch_model=Path("/a/b"))) == Path("/a/b")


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


def test_more_parts_than_the_limit_are_refused():
    with pytest.raises(UserError, match="at most 100.*--start and --end"):
        watch._checked_parts([None] * 101)


def listing(**files):
    return {name: hashlib.sha256(body).hexdigest() for name, body in files.items()}


def pinned(monkeypatch, files, revision="abc"):
    found = ModelList(repo="owner/model", revision=revision, files=files)
    monkeypatch.setattr(eyes, "model_list", lambda: found)


def test_the_model_cannot_be_fetched_before_it_is_pinned(tmp_path, monkeypatch):
    calls = []
    with pytest.raises(UserError, match="isn't pinned yet"):
        eyes.fetch_model(
            Config(watch_model=tmp_path / "m"), lambda *a, **k: calls.append(a)
        )
    assert calls == []
    assert eyes.pinned() is False


def test_a_fetched_model_is_checked_against_the_pinned_hashes(tmp_path, monkeypatch):
    monkeypatch.setattr(eyes.shutil, "which", lambda name: "/bin/uv")
    model = tmp_path / "model"
    pinned(monkeypatch, listing(**{"config.json": b"{}", "w.safetensors": b"w"}))
    commands = []
    body = {"config.json": b"{}", "w.safetensors": b"w"}

    def engine(command, **options):
        commands.append((command[1:3], command[-2:-1], options))
        if "fetch" in command:
            request = json.loads(Path(command[-1]).read_text())
            assert request == {
                "repo": "owner/model",
                "revision": "abc",
                "folder": str(model),
            }
            model.mkdir(exist_ok=True)
            for name, content in body.items():
                (model / name).write_bytes(content)

    assert eyes.pinned()
    assert eyes.fetch_model(Config(watch_model=model), engine) == model
    [sync, fetch] = commands
    assert sync[0] == ["sync", "--script"]
    assert fetch[0] == ["run", "--script"]
    assert sync[2]["online"] and fetch[2]["online"]

    body["w.safetensors"] = b"changed"
    with pytest.raises(UserError, match="w.safetensors is missing or is not the one"):
        eyes.fetch_model(Config(watch_model=model), engine)
    body["w.safetensors"] = b"w"
    body["extra.json"] = b"{}"
    with pytest.raises(UserError, match="not pinned: extra.json"):
        eyes.fetch_model(Config(watch_model=model), engine)


def test_fetch_without_an_argument_skips_a_model_that_is_not_pinned(monkeypatch):
    from pocketmagpie import models

    monkeypatch.setattr(models, "beat_model", lambda: Path("/x"))
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 0
    assert "Skipped the video model: it isn't pinned yet." in result.stdout
    named = CliRunner().invoke(app, ["models", "fetch", "watch"])
    assert named.exit_code == 1
    assert "isn't pinned yet" in named.stderr
    assert CliRunner().invoke(app, ["models", "fetch", "other"]).exit_code != 0


def test_fetch_without_an_argument_fetches_a_pinned_model_too(monkeypatch):
    from pocketmagpie import models

    monkeypatch.setattr(models, "beat_model", lambda: Path("/x"))
    monkeypatch.setattr(eyes, "pinned", lambda: True)
    monkeypatch.setattr(eyes, "fetch_model", lambda settings: Path("/y"))
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.stdout.splitlines() == [
        "The model weights are ready.",
        "The video model is ready.",
    ]


def test_the_watcher_needs_uv_and_the_model_folder(tmp_path, monkeypatch):
    model = tmp_path / "model"
    monkeypatch.setattr(eyes.shutil, "which", lambda name: None)
    with pytest.raises(UserError, match="uv is missing"):
        LocalWatcher(model).check_ready()
    monkeypatch.setattr(eyes.shutil, "which", lambda name: "/bin/uv")
    with pytest.raises(UserError, match="model is missing.*pmag models fetch watch"):
        LocalWatcher(model).check_ready()
    model.mkdir()
    (model / "config.json").write_text("{}")
    LocalWatcher(model).check_ready()


def test_the_local_watcher_runs_the_program_offline_with_a_request_and_reads_the_reply(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(eyes.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setenv("UV_CACHE_DIR", "/cache")
    monkeypatch.setenv("SECRET_TOKEN", "x")
    seen = {}

    def program(command, **options):
        seen["command"], seen["options"] = command, options
        request, reply = map(Path, command[-2:])
        asked = json.loads(request.read_text())
        seen["asked"] = asked
        reply.write_text(
            json.dumps({"texts": [f"{n}" for n, _ in enumerate(asked["jobs"])]})
        )

    jobs = [Job(tmp_path / "a.mp4", 2, "p1", 100), Job(tmp_path / "b.mp4", 3, "p2", 50)]
    texts = LocalWatcher(tmp_path / "m", program).watch(jobs, tmp_path)
    assert texts == ["0", "1"]
    assert seen["command"][:5] == [
        "/bin/uv",
        "run",
        "--script",
        "--locked",
        "--offline",
    ]
    assert seen["command"][5] == eyes.ENGINE
    assert seen["command"][6] == "watch"
    assert seen["asked"] == {
        "model": str(tmp_path / "m"),
        "jobs": [
            {
                "video": str(tmp_path / "a.mp4"),
                "fps": 2,
                "prompt": "p1",
                "max_tokens": 100,
            },
            {
                "video": str(tmp_path / "b.mp4"),
                "fps": 3,
                "prompt": "p2",
                "max_tokens": 50,
            },
        ],
    }
    options = seen["options"]
    assert options["what"] == "video model"
    assert not options.get("online")
    assert options["env"] == {
        "HOME": str(Path.home()),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "UV_CACHE_DIR": "/cache",
    }


def test_a_reply_with_the_wrong_number_of_texts_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(eyes.shutil, "which", lambda name: "/bin/uv")

    def program(command, **options):
        Path(command[-1]).write_text(json.dumps({"texts": []}))

    with pytest.raises(UserError, match="one text per part"):
        LocalWatcher(tmp_path, program).watch(
            [Job(tmp_path / "a", 1, "p", 1)], tmp_path
        )


def test_the_engine_script_asks_for_a_pinned_lock_and_nothing_else():
    script = eyes.ENGINE.read_text()
    assert 'dependencies = ["mlx-vlm==0.8.4"]' in script
    assert "trust_remote_code" not in script
    assert eyes.ENGINE.with_name("watch_mlx.py.lock").is_file()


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


def test_the_json_object_is_cut_at_its_closing_brace():
    reply = notes_reply() + " and {more}"
    with pytest.raises(ValueError):
        watch.read_reply(reply, part())
    assert watch.read_reply(notes_reply() + "x", part()).notes.mood == "calm"
    assert watch.read_reply(notes_reply() + "\n", part()).notes.mood == "calm"


def test_a_failed_draft_part_says_it_is_the_draft_and_a_failed_clip_part_names_the_clip(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    [draft] = watch.watch_draft(folder, 0, None, Fake(lambda job: "no"))
    assert (draft.draft, draft.clip, draft.watched) == (True, None, True)
    assert draft.failed
    [clip] = watch.watch_clip(folder, "c001", 0, 1, Fake(lambda job: "no"))
    assert (clip.draft, clip.clip, clip.watched) == (None, "c001", True)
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
    [first] = watch.watch_draft(folder, 0, None, Fake(lambda job: reply))
    assert (first.dropped, first.watched) == (1, True)
    assert first.checklist.defects == []


def test_the_draft_is_the_current_draft_at_the_size_of_the_draft(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("set-folder", "watch.long_edge=1920")
    fake = Fake()
    watch.watch_draft(folder, 0, None, fake)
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
    watch.watch_clip(folder, "c001", 0.5, 1.5, Fake())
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
    watch.watch_clip(folder, "c001", 0, 1, fake)
    watch.watch_draft(folder, 0, 0.6, fake)
    [[(clip, _, _)], [(draft, _, _)]] = fake.batches
    assert clip.max_tokens == watch.CLIP_MAX_TOKENS
    assert draft.max_tokens == watch.DRAFT_MAX_TOKENS
    assert clip.prompt == watch.CLIP_PROMPT.format(length=1)
    assert draft.prompt == watch.DRAFT_PROMPT.format(length=0.6)


def test_the_cache_name_has_the_part_and_twelve_characters_of_what_it_depends_on(
    folder,
):
    watch.watch_clip(folder, "c001", 0, 1, Fake())
    [name] = [path.name for path in (folder.state / "cache/watch").glob("*.json")]
    assert len(name.rsplit("-", 1)[1].removesuffix(".json")) == 12
    assert "b2:" not in name


def test_exactly_the_most_parts_are_allowed():
    parts = [part()] * watch.MAX_PARTS
    assert watch._checked_parts(parts) == parts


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
    result = watch.Result(clip="c001", start=0, end=3, watched=True, notes=notes)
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
    draft = watch.Result(draft=True, start=0, end=3, watched=True, checklist=checklist)
    assert watch.summary(draft) == "draft  0.00-3.00 s  1 defects: Even."
    long = result.model_copy(
        update={"notes": notes.model_copy(update={"action_arc": "w" * 500})}
    )
    assert len(watch.summary(long)) == watch.SUMMARY_CHARACTERS


def test_a_model_list_that_is_pinned_needs_a_revision_and_files(monkeypatch):
    for revision, files, expected in [
        ("abc", {}, False),
        (None, {"a": "b"}, False),
        ("abc", {"a": "b"}, True),
    ]:
        pinned(monkeypatch, files, revision)
        assert eyes.pinned() is expected


def test_what_the_model_is_checked_by_changes_with_the_pinned_files(monkeypatch):
    pinned(monkeypatch, {"a": "1"})
    first = eyes.model_fingerprint()
    pinned(monkeypatch, {"a": "2"})
    assert eyes.model_fingerprint() != first
    pinned(monkeypatch, {"a": "1"}, revision="other")
    assert eyes.model_fingerprint() == first


def test_files_the_downloader_keeps_for_itself_are_not_counted_as_the_model(tmp_path):
    (tmp_path / ".cache/huggingface").mkdir(parents=True)
    (tmp_path / ".cache/huggingface/x.json").write_text("{}")
    (tmp_path / "sub").mkdir()
    (tmp_path / "w.safetensors").write_bytes(b"w")
    eyes.check_files(tmp_path, listing(**{"w.safetensors": b"w"}))
    (tmp_path / "sub/more.json").write_text("{}")
    with pytest.raises(UserError, match="not pinned: sub/more.json"):
        eyes.check_files(tmp_path, listing(**{"w.safetensors": b"w"}))


def test_the_fetch_runs_each_step_online_with_its_own_name_and_a_long_wait(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(eyes.shutil, "which", lambda name: "/bin/uv")
    model = tmp_path / "model"
    pinned(monkeypatch, listing(**{"w.safetensors": b"w"}))
    seen = []

    def engine(command, **options):
        seen.append((command, options))
        if "fetch" in command:
            model.mkdir(exist_ok=True)
            (model / "w.safetensors").write_bytes(b"w")

    eyes.fetch_model(Config(watch_model=model), engine)
    [(sync, first), (fetch, second)] = seen
    assert sync == ["/bin/uv", "sync", "--script", eyes.ENGINE]
    assert fetch[:5] == ["/bin/uv", "run", "--script", "--locked", eyes.ENGINE]
    assert "--offline" not in fetch
    assert (first["what"], first["failure"]) == (
        "video model setup",
        "could not be installed",
    )
    assert (second["what"], second["failure"]) == (
        "video model download",
        "could not be downloaded",
    )
    for options in (first, second):
        assert options["timeout"] == eyes.SETUP_SECONDS
        assert options["online"] is True
        assert options["cwd"].name.startswith("pmag-fetch-")
        assert "HF_HUB_OFFLINE" not in options["env"]
        assert options["env"]["HOME"] == str(Path.home())


def test_the_watcher_runs_in_its_scratch_folder_with_time_for_each_part(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(eyes.shutil, "which", lambda name: "/bin/uv")
    seen = {}

    def program(command, **options):
        seen.update(options)
        Path(command[-1]).write_text(json.dumps({"texts": ["a", "b"]}))

    jobs = [Job(tmp_path / "a", 1, "p", 1), Job(tmp_path / "b", 1, "p", 1)]
    assert LocalWatcher(tmp_path, program).watch(jobs, tmp_path) == ["a", "b"]
    assert seen["cwd"] == tmp_path
    assert seen["failure"] == "could not watch"
    assert seen["timeout"] == eyes.LOAD_SECONDS + 2 * eyes.SECONDS_PER_JOB


def test_the_chosen_watcher_is_made_from_the_settings(monkeypatch, tmp_path):
    made = []
    monkeypatch.setitem(
        eyes.WATCHERS, "fake", lambda settings: made.append(settings) or Fake()
    )
    Config(watcher="fake").save(config_path())
    assert isinstance(eyes.chosen_watcher(), Fake)
    assert made == [Config(watcher="fake")]


def test_a_missing_uv_is_looked_for_by_name(monkeypatch):
    asked = []
    monkeypatch.setattr(eyes.shutil, "which", lambda name: asked.append(name))
    with pytest.raises(UserError, match="uv is missing"):
        eyes._uv()
    assert asked == ["uv"]


def test_a_changed_model_file_is_noticed_by_its_hash(tmp_path):
    (tmp_path / "w.safetensors").write_bytes(b"w")
    assert eyes._sha256(tmp_path / "w.safetensors") == hashlib.sha256(b"w").hexdigest()
