import json

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.outings import Entry, Outing, Outings
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.state import activities, open_folder


@pytest.fixture
def folder(tmp_path):
    """Two outings, of two clips and of one."""
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    facts = {"rotation": 0, "fps": 30, "nominal_fps": 30, "start": 0, "bit_depth": 8}
    colours = dict.fromkeys(("primaries", "transfer", "matrix"))
    video = Video(width=1920, height=1080, duration=7.504, **facts, **colours)
    files = [
        File(id=id, path=f"{id}.mp4", copies=[], kind="video", video=video, clip=clip)
        for id, clip in (("a", "c001"), ("b", "c002"), ("c", "c003"))
    ]
    Library(files=files).save(folder.state / "library.json")
    entries = [Entry(id=file.id, path=file.path) for file in files[:2]]
    outing = Outing(id="day", label="", date="2027-03-04", files=entries)
    later = Outing(
        id="night", label="", date="2027-03-05", files=[Entry(id="c", path="c.mp4")]
    )
    Outings(outings=[outing, later], ungrouped=[]).save(folder.state / "outings.json")
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


def listed(*args):
    result = pmag("notes", *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)["clips"]


def test_notes_are_kept_per_clip_until_the_file_changes(folder):
    assert listed("day") == [
        {"clip": "c001", "length": 7.5, "note": None},
        {"clip": "c002", "length": 7.5, "note": None},
    ]
    assert '"clips_without_notes": 3' in pmag("status", "--json").stdout
    assert pmag("notes", "set", "c002", " Waves.  ").exit_code == 0
    assert [c["note"] for c in listed("day")] == [None, "Waves."]
    assert pmag("notes", "set", "c002", "Waves at dusk.").exit_code == 0
    assert [c["note"] for c in listed("day")] == [None, "Waves at dusk."]
    assert [c["clip"] for c in listed("day", "--missing")] == ["c001"]
    assert '"clips_without_notes": 2' in pmag("status", "--json").stdout
    assert any(a.command == "notes set c002 <text>" for a in activities(folder))

    library = Library.load(folder.state / "library.json")
    library.files[1].id = "b2"  # The clip changed.
    library.save(folder.state / "library.json")
    outings = folder.state / "outings.json"
    outings.write_text(outings.read_text().replace('"b"', '"b2"'))
    assert [c["note"] for c in listed("day")] == [None, None]
    old = json.loads((folder.state / "notes.json").read_text())["notes"]
    assert old["b"]["text"] == "Waves at dusk."  # Kept, and by whom.
    assert old["b"]["actor"] == "you-terminal"
    assert pmag("notes", "set", "c001", "Prices 3.14159 and 2.5.").exit_code == 0
    assert pmag("notes", "set", "c001", "x" * 1500).exit_code == 0
    assert pmag("notes", "set", "c001", "x").exit_code == 0  # The shortest.
    assert (
        pmag("notes", "set", "c001", "At 12.5 fps, 1.2345 s to 2.5000 s").exit_code == 0
    )
    assert pmag("notes", "set", "c001", "Cliffs at 41.40338, 2.17403.").exit_code == 1
    for a in activities(folder):  # The text is never logged, refused or not.
        assert "Cliffs" not in a.command + a.result
        assert "Waves" not in a.command + a.result
    (folder.state / "notes.json").write_text("{")
    assert '"clips_without_notes": null' in pmag("status", "--json").stdout
    (folder.state / "outings.json").unlink()
    assert '"clips_without_notes": 0' in pmag("status", "--json").stdout


@pytest.mark.parametrize(
    ("clip", "text", "problem"),
    [
        ("c099", "Sea.", "c001, c002, c003"),
        ("c001", "   ", "1 to 1,500"),
        ("c001", "x" * 1501, "1 to 1,500"),
        ("c001", "One.\nTwo.", "one paragraph"),
        ("c001", "One. Two.", "one paragraph"),
        ("c001", "Cliffs at 41.40338, 2.17403.", "where a clip was filmed"),
        ("c001", "Cliffs at 41° north.", "where a clip was filmed"),
        ("c001", "Cliffs at 41º north.", "where a clip was filmed"),
        ("c001", "Cliffs at 41˚ north.", "where a clip was filmed"),
        ("c001", "Cliffs at 41,40338 2,17403.", "where a clip was filmed"),
        ("c001", "Cliffs.\u200b", "one paragraph"),
        ("c001", "Cliffs.\u202eabc", "one paragraph"),
    ],
)
def test_a_note_that_breaks_a_rule_is_refused_and_nothing_is_saved(
    folder, clip, text, problem
):
    result = pmag("notes", "set", clip, text)
    assert result.exit_code == 1
    assert problem in result.stderr
    assert not (folder.state / "notes.json").exists()
