import json

import pytest
from helpers import add_question_of
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.notes import checked_text, set_brief
from pocketmagpie.questions import answer_question
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.state import (
    ColourChoice,
    Director,
    Follow,
    UserError,
    activities,
    open_folder,
)


@pytest.fixture
def folder(tmp_path):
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


def pmag(*args):
    return CliRunner().invoke(app, args)


def listed(*args):
    result = pmag("notes", *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)["clips"]


def test_notes_are_kept_per_clip_until_the_file_changes(folder):
    assert listed() == [
        {"clip": "c001", "length": 7.5},
        {"clip": "c002", "length": 7.5},
        {"clip": "c003", "length": 7.5},
    ]
    assert '"clips_without_a_written_note": 3' in pmag("status", "--json").stdout
    assert pmag("notes", "set", "c002", " Waves.  ").exit_code == 0
    assert pmag("notes", "set", "c002", " Waves at dusk.  ").exit_code == 0
    assert [c.get("note") for c in listed()] == [None, "Waves at dusk.", None]
    assert [c["clip"] for c in listed("--missing")] == ["c001", "c003"]
    assert '"clips_without_a_written_note": 2' in pmag("status", "--json").stdout
    assert any(a.command == "notes set c002 <text>" for a in activities(folder))
    assert any(a.command == "status --json" for a in activities(folder))

    library = Library.load(folder.analysis / "library.json")
    library.files[1].id = "b2"
    library.save(folder.analysis / "library.json")
    assert [c.get("note") for c in listed()] == [None, None, None]
    old = json.loads((folder.state / "notes.json").read_text())["notes"]
    assert old["b"]["text"] == "Waves at dusk."
    assert old["b"]["actor"] == "you-terminal"
    assert pmag("notes", "set", "c001", "Prices 3.14159 and 2.5.").exit_code == 0
    assert pmag("notes", "set", "c001", "x" * 1500).exit_code == 0
    assert pmag("notes", "set", "--json", "c001", "c").exit_code == 0
    assert activities(folder)[-1].command == "notes set --json c001 <text>"
    assert (
        pmag(
            "notes", "set", "c001", "At 12.5 fps, 1.2345 s to 2.5000 s on flat 1.2345 m"
        ).exit_code
        == 0
    )
    assert pmag("notes", "set", "c001", "Cliffs at 41.40338, 2.17403.").exit_code == 1
    nothing = pmag("notes", "Cliffs")
    assert nothing.exit_code == 1
    assert "Cliffs" not in nothing.stderr
    assert "That isn't `notes [list]`" in nothing.stderr
    for a in activities(folder):  # The text is never logged, refused or not.
        assert "Cliffs" not in a.command + a.result
        assert "Waves" not in a.command + a.result
    (folder.state / "notes.json").write_text("{")
    assert '"clips_without_a_written_note": null' in pmag("status", "--json").stdout


@pytest.mark.parametrize(
    ("clip", "text", "problem"),
    [
        ("c099", "Sea.", "c099 isn't a clip. Fix: pick one of c001, c002, c003"),
        ("c001", "   ", "1 to 1,500"),
        ("c001", "x" * 1501, "1 to 1,500"),
        ("c001", "One.\nTwo.", "one paragraph"),
        ("c001", "One. Two.", "one paragraph"),
        ("c001", "Cliffs at 41° north.", "a degree sign"),
        ("Cliffs", "Sea.", "That isn't a clip"),
        ("c001", "At -33.86880, 151.20930.", "two long decimal numbers"),
        ("c001", "At 41.403 \u2013 2.174.", "two long decimal numbers"),
        ("c001", "At 41.403, / 2.174.", "two long decimal numbers"),
        ("c001", "At 41.403_2.174.", "two long decimal numbers"),
        ("c001", "At 41.403 \u2212 2.174 & 2.5.", "two long decimal numbers"),
        ("c001", "At 41.403&2.174.", "two long decimal numbers"),
        ("c001", "At Longitude 41.403.", "lat or lon"),
        ("c001", "At lng. 41.403.", "lat or lon"),
        ("c001", "At 41.403 \uff0c 2.174.", "two long decimal numbers"),
        ("c001", "At 41.403 \u2014 2.174.", "two long decimal numbers"),
        ("c001", "Cliffs at 41˚ north.", "where a clip was filmed"),
        ("c001", "Cliffs at 41,40338 2,17403.", "where a clip was filmed"),
        ("c001", "Cliffs at 41.403 and 2.174.", "where a clip was filmed"),
        ("c001", "Cliffs at N 41 24.2.", "a compass letter next to a number"),
        ("c001", "Cliffs at 41 24.2 E.", "where a clip was filmed"),
        ("c001", "At 41.40338 north 2.17403 east.", "where a clip was filmed"),
        ("c001", "At 41\u066b40338 2\u066b17403.", "where a clip was filmed"),
        ("c001", "At 41\uff0e40338\uff0c2\uff0e17403.", "where a clip was filmed"),
        ("c001", "At lat41.40338.", "lat or lon"),
        ("c001", "At 41d24m12sN 2d10m26sE.", "where a clip was filmed"),
        ("c001", "Cliffs.\u200b", "a hidden character"),
        ("c001", "One.\tTwo.\nThree.", "a hidden character"),
    ],
)
def test_a_note_that_breaks_a_rule_is_refused_and_nothing_is_saved(
    folder, clip, text, problem
):
    result = pmag("notes", "set", clip, text)
    assert result.exit_code == 1
    assert problem in result.stderr
    assert not (folder.state / "notes.json").exists()


def test_text_that_cannot_be_parsed_is_not_logged(folder):
    place = "Cliffs at 41.40338, 2.17403"
    for args in (
        ("--", "notes", "set", "c001", place),
        ("note", "set", "c001", place),
        ("notes", "c001", place),
        ("notes", "--json", "set", "c001", place),
        ("notes", "Set", "c001", place),
        ("notes", "set", place, "c001"),
        ("notes", "set", "c001", "-33.8688, 151.2093"),
        ("notes", "set", "c001", "Cliffs at", "41.40338,", "2.17403"),
    ):
        result = pmag(*args)
        assert result.exit_code == 1
        assert "Fix:" in result.stderr or "Did you mean" in result.stderr
        assert "Cliffs" not in result.stderr
        assert "33.8" not in result.stderr
    logged = activities(folder)
    assert [a.command for a in logged] == [
        "-- notes set c001 <text>",
        "<text> set c001",
        "notes c001 <text>",
        "notes --json set c001 <text>",
        "notes <text> c001",
        "notes set <text> c001",
        "notes set c001 <text>",
        "notes set c001 <text>",
    ]
    assert not any("Cliffs" in a.result or "33.8" in a.result for a in logged)
    pmag("--", "--", "status", place)
    assert not any("Cliffs" in a.command + a.result for a in activities(folder))


def brief_json(*args):
    result = pmag("brief", *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def test_the_brief_is_empty_until_set_and_set_changes_only_the_fields_given(folder):
    empty = brief_json()
    assert empty == {
        "occasion": "",
        "audience": "",
        "people": [],
        "good_moments": "",
        "mood": "",
        "length": "",
        "formats": "",
        "song": "",
        "avoid": "",
        "reference": "",
        "from_reference": "",
        "follow": None,
        "director": "story_first",
        "story": "",
        "paths": 0,
        "one_pass": False,
        "at": None,
    }
    assert "No brief yet" in pmag("brief").stdout
    first = pmag(
        "brief",
        "set",
        "--occasion",
        "Mia's birthday",
        "--person",
        "Mia",
        "--person",
        " Jun ",
        "--person",
        "Mia",
    )
    assert first.stdout.splitlines()[-1] == "Saved the brief."
    warm = brief_json("set", "--mood", "warm")
    assert warm["occasion"] == "Mia's birthday"
    assert warm["people"] == ["Mia", "Jun"]
    assert warm["mood"] == "warm"
    assert warm["at"]
    shown = pmag("brief").stdout
    assert "occasion  Mia's birthday" in shown
    assert "audience  (empty)" in shown
    pmag("brief", "set", "--audience=-")
    assert "audience  -\n" in pmag("brief").stdout
    assert brief_json("set", "--person", "")["people"] == []
    emptied = brief_json("set", "--occasion", "")
    assert emptied["occasion"] == ""
    assert emptied["mood"] == "warm"
    assert brief_json() == emptied
    saved = json.loads((folder.artifacts / "brief.json").read_text())
    assert saved["actor"] == "you-terminal"
    commands = [a.command for a in activities(folder)]
    assert "brief set --occasion <text> --person --person --person" in commands
    for a in activities(folder):
        assert "Mia" not in a.command + a.result
        assert "Jun" not in a.command + a.result


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (("set", "--avoid", "Cliffs at 41.40338, 2.17403"), "two long decimal numbers"),
        (("set", "--person", "Mia at 41° N"), "a degree sign"),
        (("set", "--avoid", "One.\nTwo."), "one paragraph"),
        (("set", "--avoid", "x" * 501), "The avoid has at most 500 characters."),
        (("set", "--mood", "x" * 1001), "The mood has at most 1,000 characters."),
        (("--json", "set", "--mood", "x"), "Put --json after set."),
        (("set", "--person", "x" * 81), "A name has at most 80 characters."),
        (("set", *["--person", "x"] * 21), "20"),
        (("set",), "Say what to change"),
        (("set", "Cliffs"), "That isn't `brief`"),
        (("Cliffs",), "That isn't `brief`"),
    ],
)
def test_a_brief_that_breaks_a_rule_is_refused_and_nothing_is_saved(
    folder, args, problem
):
    result = pmag("brief", *args)
    assert result.exit_code == 1
    assert problem in result.stderr
    assert "Cliffs" not in result.stderr
    for a in activities(folder):
        assert "Cliffs" not in a.command + a.result
    assert not (folder.artifacts / "brief.json").exists()


def test_the_permission_for_one_pass_is_kept_until_it_is_taken_back(folder):
    assert brief_json("set", "--one-pass")["one_pass"] is True
    assert brief_json("set", "--mood", "warm")["one_pass"] is True
    assert "one pass  yes" in pmag("brief").stdout
    assert brief_json("set", "--no-one-pass")["one_pass"] is False
    assert "one pass  no" in pmag("brief").stdout
    commands = [a.command for a in activities(folder)]
    assert "brief set --one-pass --json" in commands
    assert "brief set --no-one-pass --json" in commands


def test_the_brief_keeps_how_many_paths_to_explore(folder):
    assert brief_json("set", "--paths", "3")["paths"] == 3
    assert "paths  3" in pmag("brief").stdout
    assert brief_json("set", "--paths", "0")["paths"] == 0
    assert pmag("brief", "set", "--paths", "7").exit_code == 1


def test_the_brief_keeps_the_director_that_was_chosen(folder):
    assert brief_json("set", "--director", "calm_film")["director"] == "calm_film"
    assert brief_json("set", "--mood", "calm")["director"] == "calm_film"


@pytest.mark.parametrize("field, length", [("story", 2000), ("goal", 1000)])
def test_the_brief_keeps_long_words_up_to_their_limit(folder, field, length):
    longest = "The long way home. ".ljust(length, "a")
    assert brief_json().get(field, "") == ""
    assert brief_json("set", f"--{field}", longest)[field] == longest
    assert pmag("brief", "set", f"--{field}", longest + "a").exit_code == 1
    assert brief_json("set", "--mood", "warm")[field] == longest
    assert brief_json("set", f"--{field}", "").get(field, "") == ""


def test_a_change_of_director_asks_for_a_story_anew_but_not_on_the_page(
    folder, monkeypatch
):
    agreed = "The road home. Two friends find the sea."
    both = brief_json("set", "--director", "movie", "--story", agreed)
    assert both["story"] == agreed
    assert brief_json("set", "--director", "movie")["story"] == agreed
    on_the_page(folder, monkeypatch, director=Director.ad)
    assert on_the_page(folder, monkeypatch, director=Director.movie).story == agreed
    assert brief_json("set", "--director", "story_first", "--asked")["story"] == ""


def test_a_brief_without_the_new_choices_is_saved_as_before(folder):
    set_brief(folder, {"mood": "warm"})
    path = folder.artifacts / "brief.json"
    new = {"colours", "guiding_light", "from_page", "waiting", "goal"}
    assert not new & json.loads(path.read_text()).keys()
    brief_json("set", "--colours", "soft_and_pale", "--no-guiding-light")
    saved = json.loads(path.read_text())
    assert (saved["colours"], saved["guiding_light"]) == ("soft_and_pale", False)
    assert "colours" not in brief_json("set", "--colours", "claude_picks")


def test_the_words_for_the_feel_can_be_long_and_have_lines(folder):
    words = "Sea.\nSunset at the end.".ljust(1000, "a")
    assert brief_json("set", "--mood", words)["mood"] == words
    assert "mood  Sea. Sunset at the end." in pmag("brief").stdout


def on_the_page(folder, monkeypatch, **changes):
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    made = set_brief(folder, changes)
    monkeypatch.delenv("PMAG_ACTOR")
    return made


def test_claude_changes_a_choice_made_on_the_page_only_when_asked(folder, monkeypatch):
    brief_json("set", "--one-pass")
    on_the_page(folder, monkeypatch, mood="calm", guiding_light=True)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    refused = pmag("brief", "set", "--mood", "wild", "--audience", "Gran")
    assert refused.exit_code == 1
    assert "chose the mood on the page" in refused.stderr
    assert brief_json()["audience"] == ""
    assert brief_json("set", "--mood", "calm", "--guiding-light")["mood"] == "calm"
    asked = brief_json("set", "--mood", "wild", "--asked")
    assert (asked["mood"], asked["from_page"]) == ("wild", ["guiding_light"])
    assert "waiting" not in asked
    assert brief_json("set", "--mood", "slow")["mood"] == "slow"


def test_a_change_on_the_page_waits_for_the_edit_once_work_began(folder, monkeypatch):
    assert "waiting" not in on_the_page(folder, monkeypatch, mood="calm").model_dump()
    brief_json("set", "--one-pass")
    assert "waiting" not in brief_json("set", "--length", "20 seconds")
    on_the_page(folder, monkeypatch, mood="wild", guiding_light=True)
    on_the_page(folder, monkeypatch, mood="slow")
    assert brief_json()["waiting"] == {"mood": "calm"}
    assert json.loads(pmag("status", "--json").stdout)["brief_waiting"] == ["mood"]
    assert "waiting  mood" in pmag("brief").stdout
    on_the_page(folder, monkeypatch, mood="calm", guiding_light=False)
    assert brief_json()["waiting"] == {"guiding_light": True}
    on_the_page(folder, monkeypatch, guiding_light=True)
    assert "waiting" not in brief_json()
    assert "brief_waiting" not in json.loads(pmag("status", "--json").stdout)


def test_the_edit_follows_a_change_only_if_the_brief_is_as_it_was_read(
    folder, monkeypatch
):
    brief_json("set", "--one-pass")
    on_the_page(folder, monkeypatch, mood="wild", colours=ColourChoice.soft_and_pale)
    read = brief_json()["at"]
    on_the_page(folder, monkeypatch, length="30 seconds")
    stale = pmag("brief", "done", "mood", "--read", read)
    assert stale.exit_code == 1
    assert "read pmag brief --json again" in stale.stderr
    read = brief_json()["at"]
    assert pmag("brief", "done", "Cliffs", "--read", read).exit_code == 1
    assert pmag("brief", "done", "mood", "colours", "--read", read).exit_code == 0
    assert brief_json()["waiting"] == {"length": ""}
    assert brief_json()["at"] == read
    commands = [a.command for a in activities(folder)]
    assert "brief done mood colours --read <text>" in commands
    assert not any("Cliffs" in command for command in commands)


def test_how_closely_to_follow_belongs_to_one_reference(folder):
    set_brief(folder, {"reference": "reel"})
    assert brief_json("set", "--follow", "scenes")["follow"] == "scenes"
    set_brief(folder, {"reference": "reel"})
    set_brief(folder, {"mood": "warm"})
    assert brief_json()["follow"] == "scenes"
    set_brief(folder, {"reference": "other"})
    assert brief_json()["follow"] is None
    set_brief(folder, {"reference": "reel", "follow": Follow.exactly})
    assert brief_json()["follow"] == "exactly"


def test_pitch_ids_are_logged_and_free_text_is_not(folder):
    pmag("pitch", "show", "3", "--json")
    pmag("pitch", "back", "3", "--why", "41 24")
    pmag("pitch", "revise", "3", '{"title": "41"}', "--changes", "Slower 24")
    pmag("notes", "set", "c001", "--", "7")
    assert [a.command for a in activities(folder)] == [
        "pitch show 3 --json",
        "pitch back 3 --why <text>",
        "pitch revise 3 <text> --changes <text>",
        "notes set c001 -- <text>",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "N95 mask",
        "shot on S23",
        "Use E3 lens",
        "rated 5 W",
        "Take 2 S",
        "Section 2 N",
        "the long 2.000 s shot",
    ],
)
def test_ordinary_text_with_letters_and_numbers_is_not_taken_for_a_place(text):
    assert checked_text(text, 100, "A note") == text


def test_missing_says_every_clip_has_a_note_only_when_it_is_so(folder):
    for clip in ("c001", "c002", "c003"):
        pmag("notes", "set", clip, "Waves.")
    assert "Every clip has a note." in pmag("notes", "--missing").stdout
    assert listed("--missing") == []


@pytest.mark.parametrize("family", ["👨\u200d👩\u200d👧", "👩🏽\u200d💻", "🏳️\u200d🌈"])
def test_a_joined_emoji_is_visible_text(family):
    assert checked_text(family, 100, "A note") == family


@pytest.mark.parametrize(
    "hidden", ["a\u200db", "51.50\u200d722, -0.12\u200d758", "a\u200bb", "👨\u200d"]
)
def test_a_joiner_that_could_hide_something_is_refused(hidden):
    with pytest.raises(UserError):
        checked_text(hidden, 100, "A note")


STORIES = {
    "story": True,
    "options": [
        {"label": "Road", "detail": "They lose it."},
        {"label": "Sea", "detail": "They find it."},
    ],
}


def cut(folder):
    (folder.artifacts / "edits").mkdir(parents=True)
    (folder.artifacts / "edits/head.json").write_text("{}")


@pytest.mark.parametrize(
    ("one_pass", "has_cut", "picks", "waiting"),
    [
        (False, False, [1, 2], None),
        (True, False, [1], None),
        (True, False, [1, 2], {"story": "Road. They lose it."}),
        (False, True, [1], {"story": ""}),
    ],
)
def test_a_picked_story_waits_only_when_the_edit_lacks_it(
    folder, one_pass, has_cut, picks, waiting
):
    set_brief(folder, {"director": Director.movie, "one_pass": one_pass})
    if has_cut:
        cut(folder)
    add_question_of(folder, STORIES)
    for pick in picks:
        answer_question(folder, 1, [pick], None)
    assert brief_json().get("waiting") == waiting


def test_a_story_picked_on_the_page_is_theirs_until_they_say_otherwise(
    folder, monkeypatch
):
    def on_their_page(*answer):
        monkeypatch.setenv("PMAG_ACTOR", "you-ui")
        answer_question(folder, *answer)
        monkeypatch.setenv("PMAG_ACTOR", "claude")
        pmag("questions")

    brief_json("set", "--director", "movie", "--one-pass")
    add_question_of(folder, STORIES)
    on_their_page(1, [1], None)
    assert brief_json()["from_page"] == ["story"]
    refused = pmag("brief", "set", "--story", "Mine. All of it.")
    assert "chose the story on the page" in refused.stderr
    on_their_page(1, [], "about the food")
    words = brief_json()
    assert words["waiting"] == {"story": "Road. They lose it."}
    assert "from_page" not in words
    on_their_page(1, [2], None)
    add_question_of(folder, STORIES)
    answer_question(folder, 2, [1], None)
    back = brief_json()
    assert "waiting" not in back and "from_page" not in back
    on_their_page(2, [2], None)
    refused = pmag("brief", "set", "--director", "ad")
    assert "chose the story on the page" in refused.stderr
    assert "from_page" not in brief_json("set", "--director", "ad", "--asked")
