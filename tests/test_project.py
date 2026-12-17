import json
import shutil
from datetime import datetime, timedelta

import pytest
from typer.testing import CliRunner

from pocketmagpie import pipeline
from pocketmagpie.assemble import Head, Revision, load_revision
from pocketmagpie.cli import app
from pocketmagpie.legacy import carry_over_old_outing
from pocketmagpie.machines import approvals, use_approval
from pocketmagpie.project import (
    ProjectSettings,
    project_folder,
    project_name,
    project_settings,
)
from pocketmagpie.proxies import clips
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.state import Stamp, UserError, open_folder

FACTS = {"rotation": 0, "fps": 30, "nominal_fps": 30, "start": 0, "bit_depth": 8}
NONE = dict.fromkeys(("primaries", "transfer", "matrix"))
VIDEO = Video(width=1920, height=1080, duration=7.5, **FACTS, **NONE)
START = datetime.fromisoformat("2027-03-04T22:00:00-08:00")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def shoot(folder, **hours):
    files = [
        File(
            id=f"f_{name}",
            path=f"{name}.mp4",
            copies=[],
            kind="video",
            video=VIDEO,
            clip=f"c{number:03}",
            camera="phone",
            taken=None if hour is None else START + timedelta(hours=hour),
        )
        for number, (name, hour) in enumerate(hours.items(), 1)
    ]
    Library(files=files).save(folder.state / "library.json")


def old_outing(folder, id, files, length):
    place = folder.state / "outings" / id
    settings = ProjectSettings(length=length)
    settings.save(place / "outing.json")
    head = Head(alternative="a", revision=1)
    head.save(place / "edits/head.json")
    facts = {"parent": None, "command": "assemble", "settings": settings, "clips": []}
    Revision(**head.model_dump(), **facts).save(place / "edits/a/r0001.json")
    stamp = Stamp(
        step="proxies",
        ran_at=START,
        actor="you-terminal",
        inputs={},
        outputs=["../../proxies/x.mp4"],
        result="ok",
    )
    stamp.save(place / "stamps/proxies.json")
    job = {"id": "j", "state": "done", "outing": id, "step": "draft"}
    (place / "jobs.jsonl").write_text(json.dumps(job) + "\n")
    return {"id": id, "label": "", "date": "2027-03-04", "files": files}


def write_outings(folder, *outings):
    listed = {"gap_hours": 3, "outings": list(outings), "ungrouped": []}
    (folder.state / "outings.json").write_text(json.dumps(listed))


def carried(folder):
    carry_over_old_outing(folder)
    return project_settings(folder)


def tree(path):
    return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}


def entries(*names):
    return [{"id": f"f_{name}", "path": f"{name}.mp4"} for name in names]


def test_every_file_of_the_folder_is_a_clip_whatever_the_time(folder):
    shoot(folder, a=0, b=500, c=None, d=24 * 365)
    assert [file.clip for file in clips(folder)] == ["c001", "c002", "c003", "c004"]


def test_the_outings_command_is_gone(folder):
    for command in ("outings", "move"):
        result = CliRunner().invoke(app, [command])
        assert (result.exit_code, "Fix:" in result.stderr) == (1, True)


def test_the_newest_outing_becomes_the_project_and_the_others_stay_where_they_are(
    folder,
):
    shoot(folder, a=0, b=1, c=100, d=101, e=50)
    write_outings(
        folder,
        old_outing(folder, "first", entries("a", "b"), 11),
        old_outing(folder, "last", entries("c", "d"), 22),
        old_outing(folder, "middle", entries("e"), 33),
    )
    before = tree(folder.state / "outings") | {
        "outings.json": (folder.state / "outings.json").read_bytes()
    }
    assert carried(folder).length == 22
    assert not (folder.state / "project/outing.json").exists()
    cut = load_revision(folder)
    assert (cut.revision, cut.settings.length) == (1, 22)
    stamp = Stamp.load(folder.state / "project/stamps/proxies.json")
    assert stamp.outputs == ["../proxies/x.mp4"]
    assert (
        tree(folder.state / "outings")
        | {"outings.json": (folder.state / "outings.json").read_bytes()}
        == before
    )
    warning = " ".join(pipeline.status(folder).warnings)
    assert "2 older outings were not carried over" in warning
    assert ".pocketmagpie/outings" in warning
    assert "/home" not in warning


def test_the_outing_that_is_listed_last_wins_a_tie(folder):
    shoot(folder, a=0, b=0)
    write_outings(
        folder,
        old_outing(folder, "one", entries("a"), 11),
        old_outing(folder, "two", entries("b"), 22),
    )
    assert carried(folder).length == 22


def test_files_without_a_time_make_an_outing_the_oldest(folder):
    shoot(folder, a=None, b=0)
    write_outings(
        folder,
        old_outing(folder, "one", entries("b"), 11),
        old_outing(folder, "two", entries("a"), 22),
    )
    assert carried(folder).length == 11


def test_a_project_is_carried_over_once(folder):
    shoot(folder, a=0, b=100)
    write_outings(
        folder,
        old_outing(folder, "one", entries("a"), 11),
        old_outing(folder, "two", entries("b"), 22),
    )
    assert carried(folder).length == 22
    ProjectSettings(length=44).save(folder.state / "project/project.json")
    write_outings(folder, old_outing(folder, "three", entries("a"), 33))
    assert carried(folder).length == 44


def test_one_old_outing_leaves_nothing_behind_to_warn_about(folder):
    shoot(folder, a=0)
    write_outings(folder, old_outing(folder, "only", entries("a"), 12))
    assert carried(folder).length == 12
    assert pipeline.status(folder).warnings == []


def test_old_approvals_and_jobs_still_load(folder):
    shoot(folder, a=0)
    write_outings(folder, old_outing(folder, "only", entries("a"), 12))
    asked = datetime.now().astimezone().isoformat()
    request = {
        "id": "r",
        "state": "pending",
        "at": asked,
        "actor": "claude",
        "outing": "only",
        "asked": asked,
        "command": "render --final",
        "revision": 1,
        "inputs": "x",
    }
    (folder.state / "approvals.jsonl").write_text(json.dumps(request) + "\n")
    carry_over_old_outing(folder)
    assert [each.id for each in approvals(folder)] == ["r"]
    assert [job.step for job in pipeline.status(folder).jobs] == ["draft"]
    assert project_folder(folder).name == "project"


def test_an_old_approval_of_a_final_matches_the_command_without_the_outing(folder):
    folder.state.mkdir(exist_ok=True)
    asked = datetime.now().astimezone().isoformat()
    request = {
        "id": "r",
        "state": "approved",
        "at": asked,
        "actor": "you-terminal",
        "outing": "only",
        "asked": asked,
        "command": "render only --final",
        "revision": 1,
        "inputs": "x",
    }
    (folder.state / "approvals.jsonl").write_text(json.dumps(request) + "\n")
    assert [each.command for each in approvals(folder)] == ["render --final"]
    use_approval(folder, command="render --final", revision=1, inputs="x")
    assert approvals(folder)[0].state == "used"


def test_a_linked_outings_folder_is_refused(folder, tmp_path):
    shoot(folder, a=0)
    write_outings(folder, old_outing(folder, "only", entries("a"), 12))
    (tmp_path / "elsewhere").mkdir()
    (folder.state / "outings").rename(tmp_path / "elsewhere/outings")
    (folder.state / "outings").symlink_to(tmp_path / "elsewhere/outings")
    with pytest.raises(UserError, match="is a link"):
        carry_over_old_outing(folder)
    assert not (folder.state / "project").exists()


def test_a_linked_outing_is_refused(folder, tmp_path):
    shoot(folder, a=0)
    write_outings(folder, old_outing(folder, "only", entries("a"), 12))
    (folder.state / "outings/only").rename(tmp_path / "real")
    (folder.state / "outings/only").symlink_to(tmp_path / "real")
    with pytest.raises(UserError, match="is a link"):
        carry_over_old_outing(folder)
    assert not (folder.state / "project").exists()


def test_a_failed_copy_names_the_outing_and_leaves_no_staging_folder(
    folder, monkeypatch
):
    shoot(folder, a=0)
    write_outings(folder, old_outing(folder, "only", entries("a"), 12))

    def fail(source, staged, **_):
        staged.mkdir()
        raise shutil.Error([(source, staged, "no space")])

    monkeypatch.setattr(shutil, "copytree", fail)
    with pytest.raises(UserError, match=r"outings/only can't be copied"):
        carry_over_old_outing(folder)
    assert (
        sorted(path.name for path in folder.state.iterdir() if "project" in path.name)
        == []
    )


def test_a_stamp_that_does_not_load_is_skipped_so_the_step_shows_missing(folder):
    shoot(folder, a=0)
    write_outings(folder, old_outing(folder, "only", entries("a"), 12))
    (folder.state / "outings/only/stamps/proxies.json").write_text("{")
    carry_over_old_outing(folder)
    assert not (folder.state / "project/stamps/proxies.json").exists()
    assert pipeline.status(folder).project["proxies"].status != "ready"


def test_the_newest_outing_that_still_has_a_folder_is_carried_over(folder):
    shoot(folder, a=0, b=100)
    write_outings(
        folder,
        old_outing(folder, "one", entries("a"), 11),
        {"id": "gone", "label": "", "date": "2027-03-04", "files": entries("b")},
    )
    assert carried(folder).length == 11
    assert pipeline.status(folder).warnings == []


def test_with_no_outing_folder_left_the_project_starts_empty_once(folder):
    folder.state.mkdir(exist_ok=True)
    write_outings(folder, {"id": "gone", "label": "", "date": "", "files": []})
    assert carried(folder) == ProjectSettings()
    assert (folder.state / "project").is_dir()


def test_an_outing_without_files_is_explained(folder):
    folder.state.mkdir(exist_ok=True)
    write_outings(folder, {"id": "odd", "label": "", "date": ""})
    with pytest.raises(UserError, match="can't be read"):
        carry_over_old_outing(folder)


def test_an_outings_file_that_cannot_be_read_is_explained(folder):
    folder.state.mkdir(exist_ok=True)
    (folder.state / "outings.json").write_text("{")
    with pytest.raises(UserError, match="can't be read. Fix: move it away"):
        carry_over_old_outing(folder)
    assert not (folder.state / "project").exists()


def test_a_folder_without_outings_has_no_project_until_something_is_saved(folder):
    assert project_settings(folder) == ProjectSettings()
    assert not (folder.state / "project").exists()
    assert pipeline.status(folder).warnings == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Ocean Beach", "ocean-beach"),
        ("Café — Día 1", "cafe-dia-1"),
        ("日本", "project"),
        ("x" * 80, "x" * 40),
    ],
)
def test_the_project_is_named_after_its_folder(tmp_path, name, expected):
    (tmp_path / name).mkdir()
    assert project_name(open_folder(tmp_path / name)) == expected
