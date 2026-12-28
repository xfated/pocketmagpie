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


def keep(name="tile_flip", start=2.0, end=4.0, about="Tiles flip on the beat", more=()):
    return run(
        *("keep", "two_scenes", name, "--start", str(start), "--end", str(end)),
        *("--about", about, "--json", *more),
    )


def step(job="hit", start=2.5, end=3.0, **more):
    return {"on": "the tiles", "from": start, "to": end, "job": job} | more


def keep_steps(steps, *more, lost="the beat has no answer"):
    given = steps if isinstance(steps, str) else json.dumps(steps)
    return keep(more=("--steps", given, "--lost-without", lost, *more))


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
    args += ["--steps", '[{"on": "private"}]', "--shares", "a private shape"]
    args += ["--lost-without", "a private joke"]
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


def test_steps_are_kept_from_the_main_hit_with_why_they_work():
    steps = [
        step("announce", 2.0, 2.5, effect="motion BLUR"),
        step("hit", 2.5, 3.1, effect="Whip"),
        step("rest", 3.1, 4.0),
    ]
    assert keep_steps(steps, "--shares", "a round shape").exit_code == 0
    [part] = listed()
    assert [(each["from"], each["to"]) for each in part["steps"]] == [
        (-0.5, 0),
        (0, 0.6),
        (0.6, 1.5),
    ]
    assert [each["effect"] for each in part["steps"]] == [
        "Speed streaks",
        "Whip",
        None,
    ]
    assert part["shares"] == "a round shape"
    assert part["lost_without"] == "the beat has no answer"
    said = run("parts").output
    assert "announce -0.5 to 0 s: Speed streaks on the tiles" in said
    assert "rest 0.6 to 1.5 s: the tiles" in said
    assert "Shares: a round shape" in said
    assert "Lost without it: the beat has no answer" in said


@pytest.mark.parametrize(
    ("steps", "why"),
    [
        ("[{", "steps: Invalid JSON"),
        ([step("rest")], "job hit"),
        ([step(effect="Motion blurr")], "Closest: Speed streaks"),
        ([step(effect="Qqq")], "steps: 1: the effects skill"),
        ([step(start=3, end=3)], "steps: 1: to must be after"),
        ([step(start=3, end=3.0002)], "steps: 1: to must be after"),
        ([step(), step(on=5)], "steps: 2: on"),
        ([step(), "hit"], "steps: 2: Input"),
        ([step(start=1.5)], "outside"),
        ([step(end=4.5)], "outside"),
        ([step()] * 21, "20"),
        ([step(on=" ")], "steps: 1: on has"),
        ([step(on="a" * 81)], "Fix: say what it acts on"),
        ([step(job="boom")], "announce"),
    ],
)
def test_steps_that_cannot_be_kept_are_refused(steps, why):
    refused = keep_steps(steps)
    assert refused.exit_code != 0 and why in refused.output
    assert "Fix:" in refused.output
    assert listed() == []


@pytest.mark.parametrize(
    ("more", "why"),
    [
        (("--steps", json.dumps([step()])), "--lost-without"),
        (("--lost-without", "a" * 201), "--lost-without has"),
        (("--shares", " "), "--shares has"),
    ],
)
def test_why_a_part_works_is_checked(more, why):
    refused = keep(more=more)
    assert refused.exit_code != 0 and why in refused.output
    assert "Fix:" in refused.output
    assert listed() == []


@pytest.mark.parametrize(
    "steps", [[step(effect="private")], [step(private=1)], [step(on="private" * 20)]]
)
def test_refused_words_are_not_said_again(steps):
    assert "private" not in keep_steps(steps).output


@pytest.mark.parametrize(
    "keep_with",
    [
        lambda place: keep(more=("--shares", place)),
        lambda place: keep_steps([step(on=place)]),
    ],
    ids=["shares", "step_on"],
)
def test_a_location_is_refused_with_one_fix(keep_with):
    refused = keep_with("at 48.8584, 2.2945")
    assert refused.exit_code != 0
    assert refused.output.count("Fix:") == 1


def test_steps_may_reach_both_ends_of_the_part():
    given = json.dumps([step(start=2.0004, end=3.9996)])
    kept = keep(
        start=2.0004, end=3.9996, more=("--steps", given, "--lost-without", "it")
    )
    assert kept.exit_code == 0


def test_a_part_without_steps_is_saved_as_before():
    keep()
    saved = json.loads((reference_parts.folder() / "tile_flip.json").read_text())
    assert sorted(saved) == ["about", "at", "by", "length", "name"]
