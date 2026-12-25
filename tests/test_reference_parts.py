import json
from pathlib import Path

import cv2
import pytest
from typer.testing import CliRunner

from pocketmagpie import reference_parts
from pocketmagpie.cli import app
from pocketmagpie.state import open_folder

FIXTURES = Path(__file__).parent / "synthetic"


def run(*args, actor="claude"):
    return CliRunner(env={"PMAG_ACTOR": actor}).invoke(app, ["reference", *args])


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "Trip").mkdir()
    found = open_folder(tmp_path / "Trip")
    run("add", str(FIXTURES / "two_scenes.mp4"), actor="you-terminal")
    return found


def keep(name="tile_flip", start=2.0, end=4.0, about="Tiles flip on the beat"):
    return run(
        *("keep", "two_scenes", name, "--start", str(start), "--end", str(end)),
        *("--about", about, "--json"),
    )


def listed():
    return json.loads(run("parts", "--json").output)["parts"]


def test_a_kept_part_is_a_sheet_and_words_and_nothing_of_its_source():
    assert keep().exit_code == 0
    stored = reference_parts.folder()
    assert sorted(path.name for path in stored.iterdir()) == [
        "tile_flip.jpg",
        "tile_flip.json",
    ]
    assert "two_scenes" not in (stored / "tile_flip.json").read_text()
    assert cv2.imread(str(stored / "tile_flip.jpg")).shape[1] <= 2000
    [part] = listed()
    assert part["name"] == "tile_flip" and part["length"] == 2
    assert part["about"] == "Tiles flip on the beat" and part["by"] == "claude"
    assert Path(part["sheet"]).is_file() and part["at"]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"start": 3, "end": 3}, "after"),
        ({"start": 5, "end": 7}, "video"),
        ({"start": -1, "end": 1}, "video"),
        ({"about": "a" * 401}, "400"),
        ({"about": "  "}, "400"),
        ({"name": "Bad-Name"}, "not allowed"),
    ],
)
def test_a_part_that_cannot_be_kept_is_refused(change, why):
    refused = keep(**change)
    assert refused.exit_code != 0 and why in refused.output
    assert listed() == []


def test_a_part_is_at_most_8_seconds(monkeypatch):
    monkeypatch.setattr(reference_parts, "LONGEST_PART_SECONDS", 1)
    assert "at most 1 s" in keep().output
    assert keep(start=2.01, end=3.01).exit_code == 0


def test_a_used_name_is_refused_and_the_part_stays():
    keep()
    assert "already used" in keep(about="Other").output
    assert listed()[0]["about"] == "Tiles flip on the beat"


def test_a_part_without_its_sheet_is_listed_with_none():
    keep()
    (reference_parts.folder() / "tile_flip.jpg").unlink()
    assert listed()[0]["sheet"] is None


def test_forgetting_a_part_removes_its_files():
    keep()
    assert run("forget", "tile_flip").exit_code == 0
    assert list(reference_parts.folder().iterdir()) == []
    assert "no part called tile_flip" in run("forget", "tile_flip").output


def test_a_linked_folder_of_parts_is_refused(tmp_path):
    reference_parts.folder().parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "elsewhere").mkdir()
    reference_parts.folder().symlink_to(tmp_path / "elsewhere")
    assert "is a link" in keep().output
    assert "is a link" in run("parts").output
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_what_is_said_about_a_part_stays_out_of_the_activity_log():
    from pocketmagpie.cli import logged

    args = ["reference", "keep", "reel", "flip", "--about", "a private view"]
    assert "private" not in logged(args)


def test_a_part_may_end_at_the_rounded_length_of_the_video():
    assert keep(start=5, end=6.01).exit_code == 0


def test_a_part_inside_the_last_frame_shows_that_frame():
    assert keep(start=5.99, end=6).exit_code == 0


def test_every_part_can_be_reached_page_by_page(monkeypatch):
    monkeypatch.setattr("pocketmagpie.cli.PAGE_LIMIT", 1000)
    for name in ("first", "second", "third"):
        keep(name=name, about="a" * 400)
    pages = json.loads(run("parts", "--json").output)["pages"]
    answers = [
        json.loads(run("parts", "--page", str(page), "--json").output)
        for page in range(1, pages + 1)
    ]
    names = [part["name"] for answer in answers for part in answer["parts"]]
    assert pages > 1 and names == ["first", "second", "third"]


def test_forgetting_a_part_removes_the_editors_copy_of_only_its_sheet():
    keep(name="flip")
    keep(name="tile_flip")
    copies = [Path(part["sheet"]) for part in listed()]
    run("forget", "flip")
    assert [copy.exists() for copy in copies] == [False, True]


def test_a_mistyped_reference_command_names_the_right_help():
    refused = run("keep", "two_scenes", "flip", "--start", "1")
    assert "pmag reference --help" in refused.output
