import json
import sys
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import analyse, cli, framing, sam, subjects
from pocketmagpie.engines import sam_torch
from pocketmagpie.framing import Subject, can_find_subjects, find_subjects_in
from pocketmagpie.scan import File
from pocketmagpie.state import HealthSettings, UserError, open_folder

PICTURE = np.zeros((100, 200, 3), np.uint8)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def install():
    for folder in (subjects.model_path(), sam.model_path()):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.json").write_text("{}")


def test_off_a_mac_subjects_can_be_found_once_both_models_are_there(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert not can_find_subjects()
    assert find_subjects_in([PICTURE], HealthSettings()) == [[]]
    install()
    assert can_find_subjects()


def test_off_a_mac_one_run_finds_every_picture_and_drops_small_people(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    install()
    runs = []

    def find_in(pictures, limits):
        runs.append(len(pictures))
        small = subjects.Found(True, (0, 0, 20, 5))
        person = subjects.Found(True, (20, 10, 60, 90))
        dog = subjects.Found(False, (100, 50, 120, 52))
        return [[small, person], [dog]]

    monkeypatch.setattr(subjects, "find_in", find_in)

    found = find_subjects_in(iter([PICTURE, PICTURE]), HealthSettings())

    assert runs == [2]
    assert found == [
        [Subject(kind="person", box=(0.1, 0.1, 0.2, 0.8))],
        [Subject(kind="object", box=(0.5, 0.5, 0.1, 0.02))],
    ]


def test_a_mac_finds_picture_by_picture_and_never_runs_the_finder(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    install()
    monkeypatch.setattr(framing, "find_subjects", lambda picture: ["Vision"])
    monkeypatch.setattr(subjects, "find_in", lambda *_: pytest.fail("ran the finder"))
    assert find_subjects_in([PICTURE, PICTURE], HealthSettings()) == [["Vision"]] * 2


def features_name(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(analyse, "proxy_path", lambda folder, file: Path("clip.mp4"))
    folder = open_folder(tmp_path)
    return analyse._features_path(folder, File.model_construct()).name


def test_what_the_finder_saw_is_saved_where_a_mac_does_not_look(tmp_path, monkeypatch):
    version = analyse.MEASURING_VERSION
    mac = features_name(tmp_path, monkeypatch, "darwin")
    assert mac == f"clip-{version}.json"
    assert features_name(tmp_path, monkeypatch, "linux") == (
        f"clip-{version}-no-subjects.json"
    )
    install()
    own = features_name(tmp_path, monkeypatch, "linux")
    assert own == f"clip-{version}-dfine-{subjects.model_list().revision}.json"
    assert features_name(tmp_path, monkeypatch, "darwin") == mac
    cache = open_folder(tmp_path).state / "cache/features"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / mac).touch()
    assert features_name(tmp_path, monkeypatch, "linux") == mac


def test_a_missing_finder_names_the_command_that_gets_it():
    with pytest.raises(UserError, match="pmag models fetch subjects"):
        subjects.check_ready(lambda *_, **__: pytest.fail("ran"))


def test_the_boxes_reply_is_split_by_frame(mac, uv, tmp_path):
    seen = {}

    def program(command, **options):
        request, reply = map(Path, command[-2:])
        seen.update(mode=command[-3], asked=json.loads(request.read_text()))
        bits = np.array([[1], [2], [3]], np.uint8)
        np.savez(
            reply,
            bits=bits,
            per_frame=np.array([2, 0, 1]),
            people=np.array([True, False, True]),
        )

    found = subjects.mattes(tmp_path / "f.npy", 3, 512, HealthSettings(), program)

    assert [[(int(b[0]), p) for b, p in each] for each in found] == [
        [(1, True), (2, False)],
        [],
        [(3, True)],
    ]
    assert seen["mode"] == "boxes"
    assert seen["asked"]["edge"] == 512
    assert seen["asked"]["detector"] == str(subjects.model_path())
    assert seen["asked"]["model"] == str(sam.model_path())


def test_only_a_person_keeps_the_detectors_name():
    assert sam_torch.kind_of("person") == "person"
    assert sam_torch.kind_of("teddy bear") == "object"
    assert sam_torch.inside([-3, 5, 210, 99], 200, 100) == [0.0, 5, 200, 99]


def test_fetching_the_finder_also_fetches_the_cut_out_model(monkeypatch):
    fetched = []
    monkeypatch.setattr(
        subjects.localmodel, "fetch_pinned", lambda *_: fetched.append("finder")
    )
    monkeypatch.setattr(sam, "fetch_model", lambda run: fetched.append("cut-out"))
    subjects.fetch_model()
    assert fetched == ["finder", "cut-out"]


def test_a_mac_fetches_no_finder_and_says_so_when_asked(monkeypatch):
    monkeypatch.setattr(subjects, "fetch_model", lambda: pytest.fail("fetched"))
    monkeypatch.setattr(sys, "platform", "darwin")
    result = CliRunner().invoke(cli.app, ["models", "fetch", "subjects"])
    assert "a Mac uses Apple's own" in result.stdout
