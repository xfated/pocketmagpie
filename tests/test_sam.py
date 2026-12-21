import json
from pathlib import Path

import numpy as np
import pytest

from pocketmagpie import localmodel, sam
from pocketmagpie.state import HealthSettings, UserError


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(localmodel, "runs_here", lambda: True)
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(localmodel.health, "wait_for_room", lambda kind, settings: None)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def test_the_model_needs_apple_silicon_and_a_fetched_folder_and_names_both_fixes(
    home, monkeypatch
):
    monkeypatch.setattr(localmodel, "runs_here", lambda: False)
    with pytest.raises(
        UserError, match="Apple silicon.*pmag set-folder cutouts.engine=vision"
    ):
        sam.check_ready()
    monkeypatch.setattr(localmodel, "runs_here", lambda: True)
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: "/bin/uv")
    with pytest.raises(
        UserError,
        match="missing.*pmag models fetch cutouts, or.*pmag set-folder cutouts.engine=vision",
    ):
        sam.check_ready()
    folder = sam.model_path()
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")
    sam.check_ready()


def test_the_model_program_gets_the_request_and_its_mattes_come_back_per_frame(
    mac, home
):
    seen = {}
    bits = np.packbits(np.ones((2, 8), bool), axis=1)

    def program(command, **options):
        request, reply = map(Path, command[-2:])
        seen["command"], seen["options"] = command, options
        seen["asked"] = json.loads(request.read_text())
        np.savez(reply, bits=bits, present=np.array([True, False]))

    found = sam.cut_out(
        home / "f.npy",
        2,
        (0.3, 0.4),
        sam.Guess.largest,
        "fast",
        home,
        HealthSettings(),
        program,
    )
    assert seen["command"][-3] == "cut"
    assert seen["asked"] == {
        "model": str(sam.model_path()),
        "frames": str(home / "f.npy"),
        "count": 2,
        "at": [0.3, 0.4],
        "guess": "largest",
        "edge": 512,
    }
    assert seen["options"]["timeout"] == sam.LOAD_SECONDS + 2 * sam.SECONDS_PER_FRAME
    assert seen["options"]["what"] == "cut-out model"
    assert (found[0] == bits[0]).all()
    assert found[1] is None

    def careful(command, **options):
        seen["asked"] = json.loads(Path(command[-2]).read_text())
        np.savez(command[-1], bits=bits[:1], present=np.array([True]))

    with pytest.raises(UserError, match="not one matte per frame"):
        sam.cut_out(
            home / "f.npy",
            2,
            (0, 0),
            sam.Guess.best,
            "careful",
            home,
            HealthSettings(),
            careful,
        )
    assert seen["asked"]["edge"] == 1024


def test_the_model_is_fetched_as_pinned_and_only_safe_files_are_asked_for(
    mac, home, monkeypatch
):
    listed = sam.model_list()
    assert listed.revision == "ee5bba1d82bb8749febdf90f45e84b687142ba03"
    assert listed.files["model.safetensors"].startswith("0a4067b1")
    assert all(name.endswith((".safetensors", ".json")) for name in listed.files)
    commands = []

    def program(command, **options):
        commands.append(command)
        if "fetch" in command:
            asked = json.loads(Path(command[-1]).read_text())
            assert (asked["repo"], asked["revision"]) == (listed.repo, listed.revision)
            assert asked["folder"] == str(sam.model_path())
            raise UserError("stop here")

    with pytest.raises(UserError, match="stop here"):
        sam.fetch_model(program)
    assert commands[0][1:4] == ["sync", "--locked", "--script"]
    monkeypatch.setattr(localmodel, "runs_here", lambda: False)
    with pytest.raises(UserError, match="only on a Mac with Apple silicon"):
        sam.fetch_model(program)
