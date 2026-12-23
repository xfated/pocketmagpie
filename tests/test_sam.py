import json
import sys
from pathlib import Path

import numpy as np
import pytest

from pocketmagpie import localmodel, sam
from pocketmagpie.state import HealthSettings, UserError


def fake_model(model="small"):
    folder = sam.model_path(model)
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")


def test_off_a_mac_a_missing_model_does_not_offer_apple_vision(monkeypatch, never_run):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(UserError, match="missing.*pmag models fetch cutouts$"):
        sam.check_ready(never_run)


def test_a_fetched_model_is_ready_on_linux(monkeypatch, installed, never_run):
    monkeypatch.setattr(sys, "platform", "linux")
    fake_model()
    installed(sam.ENGINE)
    sam.check_ready(never_run)


def test_a_model_that_is_not_fetched_names_both_fixes(
    monkeypatch, installed, never_run
):
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(
        UserError,
        match="missing.*pmag models fetch cutouts, or.*pmag set-folder cutouts.engine=vision",
    ):
        sam.check_ready(never_run)
    fake_model()
    installed(sam.ENGINE)
    sam.check_ready(never_run)


def cut(tmp_path, run, count=2, detail="fast", model="small"):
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
        model,
    )


@pytest.mark.parametrize("model", ["small", "large"])
def test_the_program_is_asked_for_the_frames_the_points_and_the_edge(
    mac, uv, tmp_path, model
):
    seen = {}

    def program(command, **options):
        request, reply = map(Path, command[-2:])
        seen.update(
            command=command, options=options, asked=json.loads(request.read_text())
        )
        np.savez(reply, bits=np.zeros((2, 1), np.uint8), present=np.array([True, True]))

    cut(tmp_path, program, detail="careful", model=model)
    assert seen["command"][-3] == "cut"
    assert seen["asked"] == {
        "model": str(sam.model_path(model)),
        "frames": str(tmp_path / "f.npy"),
        "count": 2,
        "points": [[0.3, 0.4], [0.5, 0.6]],
        "labels": [1, 0],
        "guess": "largest",
        "edge": 1024,
    }
    a_frame = sam.SECONDS_PER_FRAME[model]
    assert seen["options"]["timeout"] == sam.LOAD_SECONDS + 2 * a_frame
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


def test_the_large_model_is_missing_while_only_the_small_one_is_fetched(mac, never_run):
    fake_model()
    with pytest.raises(UserError, match="missing.*pmag models fetch cutouts-large"):
        sam.check_ready(never_run, "large")


@pytest.mark.parametrize("model", ["small", "large"])
def test_the_model_is_fetched_from_its_pinned_repo_into_its_folder(
    monkeypatch, uv, model
):
    monkeypatch.setattr(localmodel, "on_apple_silicon", lambda: False)
    commands = []

    def program(command, **options):
        commands.append(command)
        if "venv" in command:
            Path(command[-1]).mkdir(parents=True)
        if "fetch" in command:
            asked = json.loads(Path(command[-1]).read_text())
            assert asked["folder"] == str(sam.model_path(model))
            assert asked["repo"] == sam.model_list(model).repo
            raise UserError("stop here")

    with pytest.raises(UserError, match="stop here"):
        sam.fetch_model(program, model)
    assert commands[0][1] == "venv"


def test_parts_that_cannot_be_installed_stop_the_cut_out(mac, uv):
    fake_model()

    def program(command, **options):
        raise UserError("not in the cache")

    with pytest.raises(UserError, match="cut-out model are missing.*fetch cutouts"):
        sam.check_ready(program)


@pytest.mark.parametrize("model", ["small", "large"])
def test_the_pinned_files_are_safe_ones_to_load(model):
    files = sam.model_list(model).files
    assert files
    assert all(name.endswith((".safetensors", ".json")) for name in files)
