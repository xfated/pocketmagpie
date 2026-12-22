import json
from pathlib import Path

import numpy as np
import pytest

from pocketmagpie import localmodel, sam
from pocketmagpie.state import HealthSettings, UserError


@pytest.fixture
def uv(monkeypatch):
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: "/bin/uv")


def fake_model():
    folder = sam.model_path()
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")


def test_the_model_needs_apple_silicon_and_names_both_fixes(monkeypatch):
    monkeypatch.setattr(localmodel, "runs_here", lambda: False)
    with pytest.raises(
        UserError, match="Apple silicon.*pmag set-folder cutouts.engine=vision"
    ):
        sam.check_ready()


def never_run(command, **options):
    pytest.fail(f"started {command}")


def test_a_model_that_is_not_fetched_names_both_fixes(mac, uv, installed):
    with pytest.raises(
        UserError,
        match="missing.*pmag models fetch cutouts, or.*pmag set-folder cutouts.engine=vision",
    ):
        sam.check_ready(never_run)
    fake_model()
    installed(sam.ENGINE)
    sam.check_ready(never_run)


def cut(tmp_path, run, count=2, detail="fast"):
    return sam.cut_out(
        tmp_path / "f.npy",
        count,
        ((0.3, 0.4), (0.5, 0.6)),
        (1, 0),
        sam.Guess.largest,
        detail,
        tmp_path,
        HealthSettings(),
        run,
    )


def test_the_program_is_asked_for_the_frames_the_points_and_the_edge(mac, uv, tmp_path):
    seen = {}

    def program(command, **options):
        request, reply = map(Path, command[-2:])
        seen.update(
            command=command, options=options, asked=json.loads(request.read_text())
        )
        np.savez(reply, bits=np.zeros((2, 1), np.uint8), present=np.array([True, True]))

    cut(tmp_path, program, detail="careful")
    assert seen["command"][-3] == "cut"
    assert seen["asked"] == {
        "model": str(sam.model_path()),
        "frames": str(tmp_path / "f.npy"),
        "count": 2,
        "points": [[0.3, 0.4], [0.5, 0.6]],
        "labels": [1, 0],
        "guess": "largest",
        "edge": 1024,
    }
    assert seen["options"]["timeout"] == sam.LOAD_SECONDS + 2 * sam.SECONDS_PER_FRAME
    assert seen["options"]["what"] == sam.MODEL_NAME


def test_a_frame_the_model_found_nothing_in_comes_back_empty(mac, uv, tmp_path):
    bits = np.packbits(np.ones((2, 8), bool), axis=1)

    def program(command, **options):
        np.savez(command[-1], bits=bits, present=np.array([True, False]))

    found = cut(tmp_path, program)
    assert (found[0] == bits[0]).all()
    assert found[1] is None


def test_a_reply_with_the_wrong_number_of_mattes_is_refused(mac, uv, tmp_path):
    def program(command, **options):
        np.savez(command[-1], bits=np.zeros((1, 1), np.uint8), present=np.array([True]))

    with pytest.raises(UserError, match="not one matte per frame"):
        cut(tmp_path, program)


def test_the_model_is_fetched_from_its_pinned_repo_into_its_folder(mac, uv):
    commands = []

    def program(command, **options):
        commands.append(command)
        if "venv" in command:
            Path(command[-1]).mkdir(parents=True)
        if "fetch" in command:
            asked = json.loads(Path(command[-1]).read_text())
            assert asked["folder"] == str(sam.model_path())
            assert asked["repo"] == sam.model_list().repo
            raise UserError("stop here")

    with pytest.raises(UserError, match="stop here"):
        sam.fetch_model(program)
    assert commands[0][1] == "venv"


def test_missing_parts_are_installed_before_the_first_cut_out(mac, uv):
    fake_model()

    def program(command, **options):
        raise UserError("not in the cache")

    with pytest.raises(UserError, match="cut-out model are missing.*fetch cutouts"):
        sam.check_ready(program)


def test_the_pinned_files_are_safe_ones_to_load():
    files = sam.model_list().files
    assert files
    assert all(name.endswith((".safetensors", ".json")) for name in files)
