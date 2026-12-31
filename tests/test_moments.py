import json
import re

import pytest
from helpers import every_page
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.looks import Look, record_looks
from pocketmagpie.moments import add_moment
from pocketmagpie.notes import set_note
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.state import activities, open_folder


def make_folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    facts = {"rotation": 0, "fps": 30, "nominal_fps": 30, "start": 0, "bit_depth": 8}
    colours = dict.fromkeys(("primaries", "transfer", "matrix"))
    video = Video(width=1920, height=1080, duration=7.504, **facts, **colours)
    files = [
        File(id=id, path=f"{id}.mp4", copies=[], kind="video", video=video, clip=clip)
        for id, clip in (("a", "c001"), ("b", "c002"), ("c", "c003"))
    ]
    Library(files=files).save(folder.analysis / "library.json")
    return folder


@pytest.fixture
def folder(tmp_path):
    folder = make_folder(tmp_path)
    assert pmag("brief", "set", "--person", "Mia", "--person", "Jun").exit_code == 0
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


def listed(*args):
    result = pmag("moments", *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)["moments"]


def add(clip, start, end, tags, text, *more):
    return pmag(
        "moments",
        "add",
        clip,
        "--start",
        str(start),
        "--end",
        str(end),
        "--tags",
        tags,
        *more,
        "--json",
        "--",
        text,
    )


def test_moments_are_saved_listed_by_tag_clip_and_person_and_removed(folder):
    assert listed() == []
    first = add(
        "c002", 3, 5.5, "Laughing, cake", "Secretword blows out", "--people", "mia"
    )
    assert json.loads(first.stdout) == {
        "id": "m1",
        "clip": "c002",
        "start": 3.0,
        "end": 5.5,
    }
    assert add("c001", 1, 2, "toast", "Glasses clink").exit_code == 0
    assert (
        add("c002", 0.5, 1.25, "laughing", "Jun giggles", "--people", "JUN").exit_code
        == 0
    )
    rows = listed()
    assert [r["id"] for r in rows] == ["m2", "m3", "m1"]
    assert rows[2] == {
        "id": "m1",
        "clip": "c002",
        "start": 3.0,
        "end": 5.5,
        "tags": ["laughing", "cake"],
        "people": ["Mia"],
        "text": "Secretword blows out",
        "checked": False,
    }
    assert [r["id"] for r in listed("--tag", "LAUGHING")] == ["m3", "m1"]
    assert [r["id"] for r in listed("--tag", "toast", "--tag", "cake")] == ["m2", "m1"]
    assert [r["id"] for r in listed("--clip", "c002")] == ["m3", "m1"]
    assert [r["id"] for r in listed("--person", "mia")] == ["m1"]
    assert [r["id"] for r in listed("--tag", "laughing", "--person", "Jun")] == ["m3"]
    assert listed("--tag", "toast", "--clip", "c002") == []
    assert [
        r["id"] for r in json.loads(pmag("moments", "--json").stdout)["moments"]
    ] == [
        "m2",
        "m3",
        "m1",
    ]
    plain = pmag("moments", "--clip", "c002").stdout.splitlines()
    assert (
        plain[2]
        == "m1  c002  3-5.5 s (not checked)  [laughing, cake]  (Mia)  Secretword blows out"
    )
    assert (
        pmag(
            "moments", "add", "c003", "--start", "1", "--end", "2", "--tags", "x", "Hi"
        ).stdout.splitlines()[-1]
        == "Saved m4 (c003, 1-2 s)."
    )

    removed = pmag("moments", "remove", "m2", "m4", "--json")
    assert json.loads(removed.stdout) == {"removed": ["m2", "m4"]}
    assert pmag("moments", "remove", "m3").stdout.splitlines()[-1] == "Removed m3."
    assert add("c001", 1, 2, "again", "Again").stdout.count('"m5"') == 1

    library = Library.load(folder.analysis / "library.json")
    library.files[1].id = "b2"
    library.save(folder.analysis / "library.json")
    assert [r["id"] for r in listed()] == ["m5"]
    saved = json.loads((folder.state / "moments.json").read_text())
    assert [m["id"] for m in saved["moments"]] == ["m1", "m5"]
    assert saved["moments"][0]["file"] == "b"

    commands = [a.command for a in activities(folder) if "moments" in a.command]
    assert (
        "moments add c002 --start <text> --end --tags --people --json -- <text>"
        in commands
    )
    assert "moments remove m2 m4 --json" in commands
    assert "moments remove m3" in commands
    assert "moments --clip c002" in commands
    for a in activities(folder):
        for secret in (
            "Secretword",
            "laughing",
            "cake",
            "Mia",
            "Jun",
            "Glasses",
            "5.5",
        ):
            assert secret not in a.command + a.result
    assert not any(re.search(r"\d", re.sub(r"\b[cm]\d+\b", "", c)) for c in commands)


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (("c099", 1, 2, "a", "Sea."), "c099 isn't a clip"),
        (("Cliffs", 1, 2, "a", "Sea."), "That isn't a clip"),
        (("c001", 2, 2, "a", "Sea."), "starts before it ends"),
        (("c001", 1, 8.0, "a", "Sea."), "between 0 and 7.50 s"),
        (("c001", -1, 2, "a", "Sea."), "between 0 and 7.50 s"),
        (("c001", 1, 2, "a", "   "), "1 to 500"),
        (("c001", 1, 2, "a", "x" * 501), "1 to 500"),
        (("c001", 1, 2, "a", "One.\nTwo."), "one paragraph"),
        (("c001", 1, 2, "a", "At 41.40338, 2.17403."), "where a clip was filmed"),
        (("c001", 1, 2, "41.40338 2.17403", "Sea."), "where a clip was filmed"),
        (("c001", 1, 2, "41.40338,2.17403", "Sea."), "where a clip was filmed"),
        (("c001", 1, 2, "N 41.40338,E 2.17403", "Sea."), "where a clip was filmed"),
        (("c001", 1.0001, 1.0004, "a", "Sea."), "starts before it ends"),
        (("c001", 1, 2, " , ", "Sea."), "at least one tag"),
        (("c001", 1, 2, "x" * 41, "Sea."), "1 to 40"),
        (
            ("c001", 1, 2, "a", "Sea.", "--people", "Secretname"),
            "isn't one of the people",
        ),
    ],
)
def test_a_moment_that_breaks_a_rule_is_refused_and_nothing_is_saved(
    folder, args, problem
):
    clip, start, end, tags, text, *more = args
    result = add(clip, start, end, tags, text, *more)
    assert result.exit_code == 1
    assert problem in result.stderr
    for given in ("Secretname", "41.40338", "Cliffs", "Sea."):
        assert given not in result.stderr
    assert not (folder.state / "moments.json").exists()


def test_a_person_needs_a_saved_brief(tmp_path):
    folder = make_folder(tmp_path)
    result = add("c001", 1, 2, "a", "Sea.", "--people", "Mia")
    assert result.exit_code == 1
    assert "Name people only once the brief names them" in result.stderr
    assert not (folder.state / "moments.json").exists()


def test_remove_refuses_an_unknown_id_and_removes_nothing(folder):
    assert add("c001", 1, 2, "a", "Sea.").exit_code == 0
    before = (folder.state / "moments.json").read_text()
    for args in (("m1", "m9"), ("Secretword",)):
        result = pmag("moments", "remove", *args)
        assert result.exit_code == 1
        assert "Secretword" not in result.stderr
        assert "Fix: pmag moments list" in result.stderr
    assert "There is no moment m9" in pmag("moments", "remove", "m9").stderr
    assert (folder.state / "moments.json").read_text() == before


def test_moment_text_that_cannot_be_parsed_is_not_logged(folder):
    place = "Secretword 41.40338, 2.17403"
    for args in (
        ("moments", "add", "c001", "--start", "1", "--end", "2", place),
        ("moments", "add", "c001", "--start", "x", "--end", "2", "--tags", "t", place),
        ("moments", "Secretword"),
        ("moments", "remove", "Secretword"),
        ("moments", "add", "c001", "--tags", "Secretword", "--tags", "brief"),
    ):
        result = pmag(*args)
        assert result.exit_code == 1
        assert "Secretword" not in result.stderr
    logged = [a.command for a in activities(folder) if a.command.startswith("moments")]
    assert all("Secretword" not in c and "41" not in c for c in logged)


def test_a_known_word_given_as_a_tag_is_not_logged_as_one(folder):
    assert add("c001", 1, 2, "list", "Sea.").exit_code == 0
    logged = [a.command for a in activities(folder) if a.command.startswith("moments")]
    assert logged == ["moments add c001 --start <text> --end --tags --json -- <text>"]


def test_a_filter_without_a_match_is_not_an_empty_list(folder):
    assert "No moments yet. Fix: pmag moments add" in pmag("moments").stdout
    assert add("c001", 1, 2, "cake", "Cake").exit_code == 0
    for flag, value in (("--tag", "x"), ("--clip", "c002"), ("--person", "Jun")):
        result = pmag("moments", "list", flag, value)
        assert "No moment matches those filters. Fix: pmag moments" in result.stdout
        assert "yet" not in result.stdout
        assert listed(flag, value) == []


def test_a_moment_is_listed_as_checked_once_close_stills_cover_it(folder):
    add("c001", 1, 2, "toast", "Glasses clink")
    record_looks(folder, [Look(file="a", first=0.5, last=2.5, spacing=0.5)])
    assert listed()[0]["checked"] is True
    text = pmag("moments", "list").stdout
    assert "(not checked)" not in text
    add("c002", 1, 2, "toast", "Again")
    assert "c002  1-2 s (not checked)" in pmag("moments", "list").stdout


def test_long_lists_of_moments_and_notes_come_whole_in_pages(folder):
    for n in range(150):
        add_moment(folder, "c001", 1, 2, "laughing", "", f"{n} " + "laughs " * 30)
    for clip in ("c001", "c002"):
        set_note(folder, clip, "boat " * 290)
    pages = every_page("moments", "list")
    assert len(pages) == pages[0]["pages"] > 1
    ids = [row["id"] for page in pages for row in page["moments"]]
    assert ids == [f"m{n}" for n in range(1, 151)]
    assert "people" not in pages[0]["moments"][0]
    [notes] = every_page("notes", "list")
    assert [sorted(row) for row in notes["clips"]] == [
        ["by", "clip", "length", "note"],
        ["by", "clip", "length", "note"],
        ["clip", "length"],
    ]
    refused = pmag("moments", "list", "--page", "9", "--json")
    assert "Fix: --page 2" in refused.stderr


def test_many_moments_are_kept_at_once_and_a_refused_one_is_named(folder, tmp_path):
    add("c003", 1, 2, "sea", "The first")
    many = tmp_path / "moments.json"
    wave = {"clip": "c001", "start": 1, "end": 2, "tags": "Sea,sun", "text": "A wave"}
    too_long = wave | {"end": 9}
    cake = wave | {"clip": "c002", "text": "Cake", "people": "mia"}
    many.write_text(json.dumps({"moments": [wave, too_long, cake]}))

    result = pmag("moments", "add-many", str(many), "--json")

    made = json.loads(result.stdout)
    assert made["added"] == ["m2", "m3"]
    [refused] = made["refused"]
    assert refused["clip"] == "c001" and "between 0 and 7.50 s" in refused["why"]
    kept = {each["id"]: each for each in listed()}
    assert kept["m2"]["tags"] == ["sea", "sun"]
    assert (kept["m3"]["clip"], kept["m3"]["people"]) == ("c002", ["Mia"])
    assert add("c003", 2, 3, "sea", "The last").exit_code == 0
    assert listed("--clip", "c003")[-1]["id"] == "m4"


def test_a_file_of_moments_that_is_broken_keeps_none(folder, tmp_path):
    many = tmp_path / "moments.json"
    many.write_text('{"moments": [{"clip": "c001", "text": "secretword"}]}')
    result = pmag("moments", "add-many", str(many))
    assert result.exit_code == 1
    assert "secretword" not in result.stderr
    assert listed() == []
