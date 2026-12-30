import fcntl
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from typer.testing import CliRunner

from pocketmagpie import (
    captions,
    eyes,
    health,
    localmodel,
    sam,
    song_stems,
    subjects,
    text_engine,
)
from pocketmagpie.cli import app
from pocketmagpie.eyes import Job, LocalWatcher
from pocketmagpie.localmodel import ModelList
from pocketmagpie.sound import yamnet
from pocketmagpie.state import Busy, Config, HealthSettings, UserError


@pytest.fixture(autouse=True)
def no_other_downloads(monkeypatch):
    monkeypatch.setattr(captions, "fetch_model", lambda settings: None)
    monkeypatch.setattr(sam, "fetch_model", lambda: None)
    monkeypatch.setattr(song_stems, "fetch_deepfilter", lambda: None)
    monkeypatch.setattr(yamnet, "fetch_model", lambda: None)
    monkeypatch.setattr(subjects, "fetch_model", lambda: None)
    monkeypatch.setattr(eyes, "fetch_llama_model", lambda settings: None)
    monkeypatch.setattr(text_engine, "fetch", lambda: None)


def listing(**files):
    return {name: hashlib.sha256(body).hexdigest() for name, body in files.items()}


def pinned(monkeypatch, files, revision="abc"):
    found = ModelList(repo="owner/model", revision=revision, files=files)
    monkeypatch.setattr(eyes, "model_list", lambda: found)


def test_the_model_cannot_be_fetched_before_it_is_pinned(mac, tmp_path, monkeypatch):
    pinned(monkeypatch, {}, revision=None)
    calls = []
    with pytest.raises(UserError, match="isn't pinned yet"):
        eyes.fetch_model(
            Config(watch_model=tmp_path / "m"), lambda *a, **k: calls.append(a)
        )
    assert calls == []
    assert eyes.pinned() is False


def test_a_fetched_model_is_checked_against_the_pinned_hashes(
    mac, tmp_path, monkeypatch
):
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: "/bin/uv")
    model = tmp_path / "model"
    pinned(monkeypatch, listing(**{"config.json": b"{}", "w.safetensors": b"w"}))
    commands = []
    body = {"config.json": b"{}", "w.safetensors": b"w"}

    def engine(command, **options):
        commands.append((command, options))
        if "venv" in command:
            (Path(command[-1]) / "bin").mkdir(parents=True, exist_ok=True)
            (Path(command[-1]) / "bin/python").touch()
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
    assert eyes.fetch_model(Config(watch_model=model), engine) is None
    [(venv, first), (sync, second), (fetch, third)] = commands
    folder = localmodel.packages_folder(eyes.ENGINE)
    assert venv == [
        "/bin/uv",
        "venv",
        "--python",
        "3.12",
        Path(second["env"]["VIRTUAL_ENV"]),
    ]
    assert sync == ["/bin/uv", "sync", "--locked", "--active", "--script", eyes.ENGINE]
    assert fetch[:3] == [folder / "bin/python", eyes.ENGINE, "fetch"]
    assert localmodel.packages_ready(eyes.ENGINE)
    for options in (first, second, third):
        assert options["online"] is True
        assert options["timeout"] == localmodel.SETUP_SECONDS
        assert "HF_HUB_OFFLINE" not in options["env"]
    assert [first["what"], second["what"], third["what"]] == [
        "video model setup",
        "video model setup",
        "video model download",
    ]

    body["w.safetensors"] = b"changed"
    with pytest.raises(UserError, match="w.safetensors is missing or is not the one"):
        eyes.fetch_model(Config(watch_model=model), engine)
    body["w.safetensors"] = b"w"
    body["extra.json"] = b"{}"
    with pytest.raises(UserError, match="not pinned: extra.json"):
        eyes.fetch_model(Config(watch_model=model), engine)


def test_fetch_without_an_argument_skips_a_model_that_is_not_pinned(mac, monkeypatch):
    from pocketmagpie import models

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(models, "beat_model", lambda: Path("/x"))
    pinned(monkeypatch, {}, revision=None)
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 0
    assert "Skipped the video model: it isn't pinned yet." in result.stdout
    named = CliRunner().invoke(app, ["models", "fetch", "watch"])
    assert named.exit_code == 1
    assert "isn't pinned yet" in named.stderr
    assert CliRunner().invoke(app, ["models", "fetch", "other"]).exit_code != 0


def test_an_intel_mac_skips_only_the_video_model_unless_it_is_named(
    monkeypatch,
):
    from pocketmagpie import models

    monkeypatch.setattr(models, "beat_model", lambda: Path("/x"))
    monkeypatch.setattr(localmodel, "on_apple_silicon", lambda: False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(eyes, "pinned", lambda: True)
    monkeypatch.setattr(sam, "fetch_model", lambda: None)
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 0
    assert (
        "Skipped the video model: it needs a Mac with Apple silicon." in result.stdout
    )
    assert "The cut-out model is ready." in result.stdout
    named = CliRunner().invoke(app, ["models", "fetch", "watch"])
    assert named.exit_code == 1
    assert "only on a Mac with Apple silicon" in named.stderr


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [("darwin", "arm64", True), ("darwin", "x86_64", False), ("linux", "arm64", False)],
)
def test_the_video_model_runs_only_on_apple_silicon(
    monkeypatch, system, machine, expected
):
    monkeypatch.setattr(localmodel.sys, "platform", system)
    monkeypatch.setattr(localmodel.platform, "machine", lambda: machine)
    assert localmodel.on_apple_silicon() is expected


def test_fetch_without_an_argument_fetches_a_pinned_model_too(mac, monkeypatch):
    from pocketmagpie import models

    monkeypatch.setattr(models, "beat_model", lambda: Path("/x"))
    monkeypatch.setattr(eyes, "pinned", lambda: True)
    monkeypatch.setattr(eyes, "fetch_model", lambda settings: None)
    monkeypatch.setattr(sys, "platform", "darwin")
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.stdout.splitlines() == [
        "The model weights are ready.",
        "The captions model is ready.",
        "The parts that draw text are ready.",
        "The video model is ready.",
        "The cut-out model is ready.",
        "The sound models are ready.",
        (
            "Skipped the voice model, to save memory and disk. For voiceovers from "
            "text: pmag models fetch voice"
        ),
    ]


def test_fetch_whisper_fetches_only_the_captions_model(mac, monkeypatch):
    from pocketmagpie import models

    monkeypatch.setattr(models, "beat_model", lambda: pytest.fail("fetched beat"))
    monkeypatch.setattr(eyes, "fetch_model", lambda settings: pytest.fail("fetched"))
    result = CliRunner().invoke(app, ["models", "fetch", "whisper"])
    assert result.stdout.splitlines() == ["The captions model is ready."]


def test_the_watcher_refuses_off_apple_silicon_before_it_looks_for_files(
    tmp_path, monkeypatch, never_run
):
    monkeypatch.setattr(localmodel, "on_apple_silicon", lambda: False)
    with pytest.raises(UserError, match="video model runs only on a Mac"):
        LocalWatcher(tmp_path / "model", never_run).check_ready()


def test_the_watcher_needs_the_model_and_uv_only_to_install_its_parts(
    mac, tmp_path, monkeypatch, installed, never_run
):
    model = tmp_path / "model"
    with pytest.raises(UserError, match="model is missing.*pmag models fetch watch"):
        LocalWatcher(model, never_run).check_ready()
    model.mkdir()
    (model / "config.json").write_text("{}")
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: None)
    with pytest.raises(UserError, match="uv is missing"):
        LocalWatcher(model, never_run).check_ready()
    installed(eyes.ENGINE)
    LocalWatcher(model, never_run).check_ready()


def test_parts_that_cannot_be_installed_stop_the_watcher_before_any_clip(
    mac, tmp_path, uv
):
    (tmp_path / "config.json").write_text("{}")

    def program(command, **options):
        assert command[0] == "/bin/uv"
        raise UserError("not in the cache")

    with pytest.raises(UserError, match="video model are missing.*models fetch watch"):
        LocalWatcher(tmp_path, program).check_ready()


def test_the_local_watcher_runs_the_program_offline_with_a_request_and_reads_the_reply(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        localmodel.shutil, "which", lambda name: pytest.fail("looked for uv")
    )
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

    jobs = [
        Job(tmp_path / "a.mp4", 2, "p1", 100),
        Job(tmp_path / "b.mp4", 3, "p2", 50, 0.3, {"type": "object"}),
    ]
    texts = LocalWatcher(tmp_path / "m", program).watch(jobs, tmp_path)
    assert texts == ["0", "1"]
    assert seen["command"][:3] == [
        localmodel.packages_python(eyes.ENGINE),
        eyes.ENGINE,
        "watch",
    ]
    assert seen["asked"] == {
        "model": str(tmp_path / "m"),
        "at_once": HealthSettings().parts_at_once,
        "jobs": [
            {
                "video": str(tmp_path / "a.mp4"),
                "fps": 2,
                "prompt": "p1",
                "max_tokens": 100,
                "temperature": 0,
                "schema": None,
            },
            {
                "video": str(tmp_path / "b.mp4"),
                "fps": 3,
                "prompt": "p2",
                "max_tokens": 50,
                "temperature": 0.3,
                "schema": {"type": "object"},
            },
        ],
    }
    options = seen["options"]
    assert options["what"] == "video model"
    assert options["failure"] == "could not watch"
    assert options["cwd"] == tmp_path
    assert options["timeout"] == eyes.LOAD_SECONDS + 2 * eyes.SECONDS_PER_JOB
    assert not options.get("online")
    assert options["env"] == {
        "HOME": str(Path.home()),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        **localmodel.SHORT_WAITING_LOOP,
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "UV_CACHE_DIR": "/cache",
    }


def test_a_reply_with_the_wrong_number_of_texts_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: "/bin/uv")

    def program(command, **options):
        Path(command[-1]).write_text(json.dumps({"texts": []}))

    with pytest.raises(UserError, match="one text per part"):
        LocalWatcher(tmp_path, program).watch(
            [Job(tmp_path / "a", 1, "p", 1)], tmp_path
        )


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


def files(folder):
    wanted = listing(**{"w.safetensors": b"w"})
    localmodel.check_files(folder, wanted, "video model", eyes.FETCH_COMMAND)


def test_files_the_downloader_keeps_for_itself_are_not_counted_as_the_model(tmp_path):
    (tmp_path / ".cache/huggingface").mkdir(parents=True)
    (tmp_path / ".cache/huggingface/x.json").write_text("{}")
    (tmp_path / "sub").mkdir()
    (tmp_path / "w.safetensors").write_bytes(b"w")
    files(tmp_path)
    (tmp_path / "sub/more.json").write_text("{}")
    with pytest.raises(UserError, match="not pinned: sub/more.json"):
        files(tmp_path)


def test_the_model_setting_is_a_path_with_a_default():
    assert eyes.model_path(Config()).name == "qwen3-vl-4b-instruct-4bit"
    assert eyes.model_path(Config(watch_model=Path("/a/b"))) == Path("/a/b")


def test_the_video_model_runs_one_clip_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(localmodel, "WAIT_SECONDS", 0.2)
    ran = []
    jobs = [Job(tmp_path / "a.mp4", 2, "p", 10)]

    def program(command, **options):
        ran.append(command)
        Path(command[-1]).write_text(json.dumps({"texts": ["seen"]}))

    lock = localmodel.model_lock()
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("w") as other_run:
        fcntl.flock(other_run, fcntl.LOCK_EX)
        with pytest.raises(Busy, match="Another local model is running"):
            LocalWatcher(tmp_path / "m", program).watch(jobs, tmp_path)
    assert ran == []
    assert LocalWatcher(tmp_path / "m", program).watch(jobs, tmp_path) == ["seen"]


def test_the_video_model_waits_for_room_before_the_lock_and_is_watched_for_critical(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: "/bin/uv")
    order = []

    def waits(kind, settings, refuse_if_ending):
        localmodel.model_lock().parent.mkdir(parents=True, exist_ok=True)
        with localmodel.model_lock().open("w") as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        order.append(("wait", kind, settings.wait_at))

    def program(command, **options):
        order.append(("run", callable(options["guard"])))
        Path(command[-1]).write_text(json.dumps({"texts": ["a"]}))

    monkeypatch.setattr(health, "wait_for_room", waits)
    limits = HealthSettings(wait_at="warn")
    LocalWatcher(tmp_path / "m", program, limits).watch(
        [Job(tmp_path / "a", 1, "p", 1)], tmp_path
    )
    assert order == [("wait", "the video model", "warn"), ("run", True)]


def run_engine_file(tmp_path, monkeypatch, request):
    calls = []

    def batch_generate(model, processor, *, prompts, videos, **options):
        calls.append({"prompts": prompts, "videos": videos} | options)
        return SimpleNamespace(texts=[f"reply to {prompt}" for prompt in prompts])

    generator = type("BatchGenerator", (), {})
    modules = {
        "mlx_vlm": {
            "load": lambda folder: ("model", SimpleNamespace(tokenizer="words"))
        },
        "mlx_vlm.generate": {
            "batch_generate": batch_generate,
            "BatchGenerator": generator,
        },
        "mlx_vlm.sample_utils": {"make_sampler": lambda temp: f"sampler at {temp}"},
        "mlx_vlm.structured": {
            "build_json_schema_logits_processor": lambda tokenizer, schema: (
                tokenizer,
                schema["title"],
            )
        },
    }
    for name, contents in modules.items():
        module = ModuleType(name)
        vars(module).update(contents)
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("watch_mlx", eyes.ENGINE)
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    asked, reply = tmp_path / "request.json", tmp_path / "reply.json"
    asked.write_text(json.dumps({"model": str(tmp_path)} | request))
    engine.watch(asked, reply)
    assert generator()._admit_prefill(["short", "long"]) == (["short", "long"], None)
    return calls, json.loads(reply.read_text())["texts"]


def engine_job(name, fps=2, temperature=0, **more):
    job = {"video": f"{name}.mp4", "fps": fps, "prompt": name, "max_tokens": 9}
    return job | {"temperature": temperature} | more


def test_the_engine_watches_jobs_that_share_settings_at_once_and_keeps_their_order(
    tmp_path, monkeypatch
):
    jobs = [
        engine_job("a", schema={"title": "A"}),
        engine_job("b", fps=4, schema={"title": "B"}),
        engine_job("c", schema={"title": "C"}),
        engine_job("d", temperature=0.3, schema={"title": "D"}),
        engine_job("e", schema={"title": "E"}),
    ]
    calls, texts = run_engine_file(tmp_path, monkeypatch, {"jobs": jobs, "at_once": 2})
    assert texts == [f"reply to {name}" for name in "abcde"]
    assert [call["prompts"] for call in calls] == [["a", "c"], ["e"], ["b"], ["d"]]
    assert calls[0]["videos"] == ["a.mp4", "c.mp4"]
    assert calls[0]["logits_processors"] == [[("words", "A")], [("words", "C")]]
    assert (calls[0]["fps"], calls[0]["max_tokens"]) == (2, 9)
    assert calls[0]["greedy_sampling"] is True
    assert "sampler" not in calls[0]
    assert calls[3]["sampler"] == "sampler at 0.3"
    assert "greedy_sampling" not in calls[3]


def test_a_request_from_an_older_pmag_is_watched_one_by_one_without_a_schema(
    tmp_path, monkeypatch
):
    jobs = [engine_job("a"), engine_job("b")]
    calls, texts = run_engine_file(tmp_path, monkeypatch, {"jobs": jobs})
    assert texts == ["reply to a", "reply to b"]
    assert [call["prompts"] for call in calls] == [["a"], ["b"]]
    assert [call["logits_processors"] for call in calls] == [[[]], [[]]]
