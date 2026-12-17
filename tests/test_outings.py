import json
from datetime import date, datetime, timedelta

import pytest
from typer.testing import CliRunner

from pocketmagpie import pipeline
from pocketmagpie.cli import app
from pocketmagpie.outings import Outing, load_outings, outing_folder, update_outings
from pocketmagpie.scan import File, Library
from pocketmagpie.scan import scan as scan_files
from pocketmagpie.state import FolderSettings, UserError, active_folder, open_folder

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
            clip=f"c{number:03}",
            camera="gopro" if name.startswith("g") else "phone",
            taken=None if hour is None else START + timedelta(hours=hour),
        )
        for number, (name, hour) in enumerate(hours.items(), 1)
    ]
    Library(files=files).save(folder.state / "library.json")


def groups(outings):
    found = {o.id: " ".join(e.path[:-4] for e in o.files) for o in outings.outings}
    return found | {"-": " ".join(entry.path[:-4] for entry in outings.ungrouped)}


def pmag(*args):
    result = CliRunner().invoke(app, ["outings", *args])
    assert result.exit_code == 0, result.stderr
    return groups(load_outings(active_folder()))


def test_a_gap_starts_an_outing_and_midnight_does_not(folder):
    FolderSettings(clock_offsets={"gopro": 5}).save(folder.state / "folder.json")
    shoot(folder, b=3, a=0, c=6.1, d=10, g=-3.5, x=None)
    outings = update_outings(folder)
    assert groups(outings) == {
        "2027-03-04": "a g b",
        "2027-03-05": "c",
        "2027-03-05-2": "d",
        "-": "x",
    }
    assert str(outings.outings[0].date) == "2027-03-04"
    with pytest.raises(UserError, match="--regroup"):
        update_outings(folder, gap_hours=4)


def test_grouping_an_empty_folder_does_not_stop_the_first_grouping(folder):
    assert groups(update_outings(folder)) == {"-": ""}
    shoot(folder, a=0, b=1)
    assert groups(update_outings(folder)) == {"2027-03-04": "a b", "-": ""}


def test_hand_edits_survive_and_new_files_join_the_nearest_outing(folder):
    shoot(folder, a=0, b=10, x=None)
    update_outings(folder)
    outings = load_outings(folder)
    outings.outings[0].id = "beach"
    outings.outings[0].label = "Beach"
    outings.outings[0].date = date(2027, 1, 1)
    outings.outings.append(
        Outing(id="plan", label="Plan", date=date(2027, 5, 1), files=[])
    )
    outings.save(folder.state / "outings.json")
    shoot(folder, a=0, b=10, x=None, c=-2, g=-6.5, h=-4, d=3, e=7.5, f=20, y=None)
    library = Library.load(folder.state / "library.json")
    library.files[0].path = "sub/a.mp4"
    library.save(folder.state / "library.json")
    after = update_outings(folder)
    assert groups(after) == {
        "beach": "g h c sub/a d",
        "2027-03-05": "e b",
        "plan": "",
        "-": "x f y",
    }
    assert (after.outings[0].label, after.outings[0].date.month) == ("Beach", 1)
    assert load_outings(folder) == after


def test_regroup_saves_only_on_request_and_keeps_names(folder):
    shoot(folder, a=0, b=2, c=10)
    pmag()
    (folder.state / "outings/2027-03-04").mkdir(parents=True)
    pmag("rename", "2027-03-04", "Ocean Beach")
    before = {"ocean-beach": "a b", "2027-03-05": "c", "-": ""}
    result = CliRunner().invoke(app, ["outings", "--regroup", "--gap", "1", "--json"])
    assert [row["id"] for row in json.loads(result.stdout)["outings"]] == [
        "ocean-beach",
        "2027-03-05-2",
        "2027-03-05",
    ]
    assert groups(load_outings(folder)) == before
    assert pmag("--regroup", "--gap", "1", "--yes") == {
        "ocean-beach": "a",
        "2027-03-05-2": "b",
        "2027-03-05": "c",
        "-": "",
    }
    pmag("--regroup", "--yes")
    again = load_outings(folder)
    assert (again.gap_hours, len(again.outings)) == (1, 3)
    assert again.outings[0].label == "Ocean Beach"


def test_rename_moves_the_saved_edits_and_never_mixes_two_outings(folder):
    shoot(folder, a=0, b=10)
    pmag()
    for outing in load_outings(folder).outings:
        outing_folder(folder, outing).mkdir(parents=True)
        (outing_folder(folder, outing) / outing.id).touch()
    pmag("rename", "2027-03-04", "Café — Día 1")
    found = pmag("rename", "2027-03-05", "Cafe dia 1!")
    assert found == {"cafe-dia-1": "a", "cafe-dia-1-2": "b", "-": ""}
    assert (folder.state / "outings/cafe-dia-1/2027-03-04").exists()
    assert (folder.state / "outings/cafe-dia-1-2/2027-03-05").exists()
    assert load_outings(folder).outings[0].label == "Café — Día 1"
    assert "cafe-dia-1-2" in pmag("rename", "cafe-dia-1-2", "Cafe dia 1?")
    assert "ungrouped-2" in pmag("rename", "cafe-dia-1-2", "Ungrouped")


def test_rename_never_follows_a_link_to_the_users_folders(folder):
    shoot(folder, a=0)
    pmag()
    (folder.root / "Photos/2027-03-04").mkdir(parents=True)
    (folder.state / "outings").symlink_to(folder.root / "Photos")
    result = CliRunner().invoke(app, ["outings", "rename", "2027", "Beach"])
    assert "is a link" in result.stderr
    assert (folder.root / "Photos/2027-03-04").exists()


@pytest.mark.parametrize("gap", ["-1", "0", "nan", "inf"])
def test_an_impossible_gap_is_explained(folder, gap):
    shoot(folder, a=0)
    result = CliRunner().invoke(app, ["outings", "--gap", gap])
    assert "more than 0" in result.stderr


def test_merge_split_and_move(folder):
    shoot(folder, a=0, b=10, c=20, d=21)
    assert pmag() == {
        "2027-03-04": "a",
        "2027-03-05": "b",
        "2027-03-05-2": "c d",
        "-": "",
    }
    assert pmag("merge", "2027-03-05-2", "2027-03-04", "2027-03-05") == {
        "2027-03-05-2": "a b c d",
        "-": "",
    }
    assert str(load_outings(folder).outings[0].date) == "2027-03-04"
    assert pmag("split", "2027", "c003") == {
        "2027-03-05": "c d",
        "2027-03-05-2": "a b",
        "-": "",
    }
    assert pmag("move", "d.mp4", "ungrouped")["-"] == "d"
    assert pmag("move", "c003", "2027-03-05-2") == {"2027-03-05-2": "a b c", "-": "d"}
    assert pmag("move", "c004", "2027") == {"2027-03-05-2": "a b c d", "-": ""}
    shoot(folder, b=10, c=20, d=21)
    assert pmag("move", "f_a", "ungrouped") == {"2027-03-05-2": "b c d", "-": "a"}


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (["rename", "2027", "x"], "Choose from: 2027-03-04, 2027-03-05"),
        (["merge", "2027-03-04", "2027-03-04"], "named twice"),
        (["merge", "2027-03-04", "2027-03-05", "2027-03-05"], "named twice"),
        (["split", "2027-03-04", "c001"], "first file"),
        (["split", "2027-03-04", "c002"], "c002 is not there"),
    ],
)
def test_mistakes_are_explained_and_change_nothing(folder, args, problem):
    shoot(folder, a=0, b=10)
    before = update_outings(folder)
    assert problem in CliRunner().invoke(app, ["outings", *args]).stderr
    assert load_outings(folder) == before


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ('"2027-03-04"', '"../../x"', "pattern"),
        ('"f_b"', '"f_a"', "f_a is listed twice"),
    ],
)
def test_a_wrong_hand_edit_is_refused(folder, old, new, problem):
    shoot(folder, a=0, b=1)
    update_outings(folder)
    path = folder.state / "outings.json"
    path.write_text(path.read_text().replace(f'"id": {old}', f'"id": {new}'))
    with pytest.raises(UserError, match=problem):
        load_outings(folder)


def test_scan_keeps_the_outings_up_to_date(folder):
    (folder.root / "a.mp3").touch()
    assert pipeline.status(folder).steps["outings"].status == "blocked"
    pipeline.scan(folder)
    assert pipeline.status(folder).next == "pmag outings"
    update_outings(folder)
    assert pipeline.status(folder).next is None
    (folder.root / "b.jpg").write_bytes(b"photo")
    scan_files(folder)
    assert pipeline.status(folder).next == "pmag outings"
    pipeline.scan(folder)
    assert groups(load_outings(folder)) == {"-": "b"}
    assert pipeline.status(folder).steps["outings"].status == "ready"


def test_a_long_label_gives_a_short_id_that_is_still_unique(folder):
    shoot(folder, a=0, b=10)
    pmag()
    for outing in load_outings(folder).outings:
        outing_folder(folder, outing).mkdir(parents=True)
    first = pmag("rename", "2027-03-04", "Beach " * 50)
    second = pmag("rename", "2027-03-05", "Beach " * 50)
    ids = [name for name in second if name != "-"]
    assert len(ids) == 2
    assert len(set(ids)) == 2
    assert all(len(name) <= 64 for name in ids)
    assert all((folder.state / "outings" / name).is_dir() for name in ids)
    assert first.keys() != second.keys()
