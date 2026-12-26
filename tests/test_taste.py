import json

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.taste import MAX_TASTES, add_taste, taste_rows


def pmag(*args):
    return CliRunner().invoke(app, args)


def listed(*args):
    result = pmag("taste", *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)["taste"]


def test_taste_is_kept_without_a_folder_listed_filtered_and_removed():
    assert listed() == []
    first = pmag(
        "taste",
        "add",
        "--new",
        "--topic",
        "other",
        "--kind",
        "like",
        "Slow, warm cuts",
        "--json",
    )
    assert json.loads(first.stdout) == {
        "id": "t1",
        "kind": "like",
        "topic": "other",
        "replaced": [],
    }
    assert (
        pmag(
            "taste",
            "add",
            "--new",
            "--topic",
            "other",
            "--kind",
            "dislike",
            "Glitch",
            "--json",
        ).exit_code
        == 0
    )
    again = pmag(
        "taste",
        "add",
        "--new",
        "--topic",
        "other",
        "--kind",
        "like",
        "slow, warm CUTS",
        "--json",
    )
    assert json.loads(again.stdout)["id"] == "t1"
    assert json.loads(again.stdout)["replaced"] == []
    assert (
        pmag(
            "taste", "add", "--new", "--topic", "other", "--kind", "habit", "--", "-x"
        ).exit_code
        == 0
    )
    assert [row["id"] for row in listed()] == ["t3", "t2", "t1"]
    [glitch] = listed("--kind", "dislike")
    assert (glitch["id"], glitch["by"], glitch["text"]) == (
        "t2",
        "you-terminal",
        "Glitch",
    )
    assert pmag("taste").stdout.splitlines()[:2] == [
        "other",
        "  t3  habit  by you-terminal  -x",
    ]
    assert json.loads(pmag("taste", "remove", "t2", "--json").stdout) == {
        "removed": ["t2"]
    }
    assert [row["id"] for row in listed()] == ["t3", "t1"]
    assert (
        pmag(
            "taste", "add", "--new", "--topic", "other", "--kind", "like", "More"
        ).stdout.splitlines()[0]
        == "Kept t4 (like, other)."
    )


def test_taste_refuses_a_bad_kind_a_place_a_long_note_and_an_unknown_id():
    assert (
        pmag(
            "taste", "add", "--new", "--topic", "other", "--kind", "love", "x"
        ).exit_code
        == 1
    )
    assert (
        pmag(
            "taste", "add", "--new", "--topic", "other", "--kind", "like", "x" * 301
        ).exit_code
        == 1
    )
    assert (
        pmag(
            "taste",
            "add",
            "--new",
            "--topic",
            "other",
            "--kind",
            "like",
            "Shot at 35.6762, 139.6503",
        ).exit_code
        == 1
    )
    assert pmag("taste", "remove", "t9").exit_code == 1
    assert listed() == []


def test_taste_list_refuses_a_bad_kind():
    assert pmag("taste", "list", "--kind", "bogus").exit_code == 1


def test_taste_never_reuses_an_id_when_the_counter_is_behind():
    from pocketmagpie.state import config_path

    assert (
        pmag(
            "taste", "add", "--new", "--topic", "other", "--kind", "like", "One"
        ).exit_code
        == 0
    )
    assert (
        pmag(
            "taste", "add", "--new", "--topic", "other", "--kind", "like", "Two"
        ).exit_code
        == 0
    )
    path = config_path().with_name("taste.json")
    saved = json.loads(path.read_text())
    saved["next_number"] = 1
    path.write_text(json.dumps(saved))
    made = pmag(
        "taste", "add", "--new", "--topic", "other", "--kind", "like", "Three", "--json"
    )
    assert json.loads(made.stdout)["id"] == "t3"


def test_taste_keeps_at_most_one_hundred_notes():
    for number in range(MAX_TASTES - 1):
        add_taste("like", f"Note {number}", "other")
    assert (
        pmag(
            "taste",
            "add",
            "--new",
            "--topic",
            "other",
            "--kind",
            "like",
            "The last one",
        ).exit_code
        == 0
    )
    assert (
        pmag(
            "taste",
            "add",
            "--new",
            "--topic",
            "other",
            "--kind",
            "like",
            "One too many",
        ).exit_code
        == 1
    )
    assert len(taste_rows([])) == MAX_TASTES == 100


def test_the_log_keeps_taste_ids_and_hides_the_text(tmp_path):
    from pocketmagpie.state import activities, open_folder

    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    pmag("open", str(folder.root))
    for text in ("Secretword", "Other"):
        pmag("taste", "add", "--new", "--topic", "other", "--kind", "like", text)
    pmag("taste", "remove", "t1", "t2")
    commands = [a.command for a in activities(folder) if a.command.startswith("taste")]
    assert "taste remove t1 t2" in commands
    assert not any("Secretword" in command for command in commands)


def test_a_kind_without_notes_is_not_an_empty_list():
    assert "No taste notes yet" in pmag("taste").stdout
    pmag(
        "taste", "add", "--new", "--topic", "other", "--kind", "like", "Slow, warm cuts"
    )
    result = pmag("taste", "list", "--kind", "dislike")
    assert result.exit_code == 0
    assert "No taste note is of that kind or topic. Fix: pmag taste" in result.stdout
    assert "yet" not in result.stdout
    assert result.stdout.count("\n") == 1
    assert json.loads(pmag("taste", "--kind", "dislike", "--json").stdout) == {
        "taste": []
    }


def test_a_note_says_who_wrote_it(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag(
        "taste",
        "add",
        "--new",
        "--topic",
        "other",
        "--kind",
        "habit",
        "Cuts on the beat",
    )
    assert [row["by"] for row in listed()] == ["claude"]


def add(text, kind="like", topic="pacing", *more):
    result = pmag(
        "taste", "add", "--new", text, "--kind", kind, "--topic", topic, *more, "--json"
    )
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_a_note_has_a_topic_and_a_source_and_old_notes_load_as_other():
    from pocketmagpie.state import config_path

    path = config_path().with_name("taste.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "next_number": 2,
                "tastes": [
                    {
                        "id": "t1",
                        "kind": "like",
                        "text": "Old",
                        "actor": "claude",
                        "at": "2026-01-01T00:00:00+00:00",
                    }
                ],
            }
        )
    )
    add("Slow cuts", "like", "pacing", "--source", "comment 4")
    add("Big titles", "dislike", "text")
    assert [row["topic"] for row in listed()] == ["text", "pacing", "other"]
    assert [row["id"] for row in listed("--topic", "text")] == ["t3"]
    assert pmag("taste").stdout.splitlines()[:2] == [
        "pacing",
        "  t2  like  by you-terminal  from comment 4  Slow cuts",
    ]
    refused = pmag("taste", "add", "--new", "x", "--kind", "like", "--topic", "moods")
    assert refused.exit_code == 1 and "Fix: pick one with --topic" in refused.output
    assert (
        pmag(
            "taste",
            "add",
            "--new",
            "x",
            "--kind",
            "like",
            "--topic",
            "story",
            "--source",
            "At 35.6762, 139.6503",
        ).exit_code
        == 1
    )


def test_the_same_text_and_kind_is_returned_not_added_again():
    add("Fast cuts", "like", "pacing")
    assert add("fast CUTS", "like", "pacing")["id"] == "t1"
    assert len(listed()) == 1


def test_the_same_text_as_the_other_kind_is_refused_with_the_kind_being_added():
    add("Fast cuts", "habit", "pacing")
    refused = pmag(
        "taste", "add", "--new", "fast cuts", "--kind", "dislike", "--topic", "pacing"
    )
    assert refused.exit_code == 1
    assert "t1 already says the opposite (habit)" in refused.output
    assert "pmag taste edit t1 --kind dislike, or add with --replaces t1" in (
        refused.output
    )
    assert len(listed()) == 1


def test_replacing_two_notes_with_the_text_of_a_third_merges_them_into_it():
    from pocketmagpie.taste import current_taste

    add("Cuts every second", "like", "pacing")
    add("Cuts on the beat", "like", "pacing")
    add("Hold long", "like", "pacing")
    merged = add("hold LONG", "like", "pacing", "--replaces", "t1", "--replaces", "t2")
    assert merged["id"] == "t3" and merged["replaced"] == ["t1", "t2"]
    assert [row["id"] for row in listed()] == ["t3"]
    assert current_taste("t1") == "t3" and current_taste("t2") == "t3"


def test_a_replacing_note_takes_the_place_of_the_old_ones(tmp_path):
    from pocketmagpie.taste import current_taste

    add("Cuts every second", "like", "pacing")
    add("Cuts on the beat", "like", "pacing")
    add("Long holds", "like", "pacing")
    made = add(
        "Cut on the beat, hold long",
        "like",
        "pacing",
        "--replaces",
        "t1",
        "--replaces",
        "t2",
    )
    assert made["id"] == "t4" and made["replaced"] == ["t1", "t2"]
    assert [row["id"] for row in listed()] == ["t4", "t3"]
    assert current_taste("t1") == "t4" and current_taste("t3") == "t3"
    plain = pmag(
        "taste",
        "add",
        "--new",
        "More",
        "--kind",
        "like",
        "--topic",
        "pacing",
        "--replaces",
        "t3",
    )
    assert "Replaced t3." in plain.stdout
    assert (
        pmag(
            "taste",
            "add",
            "--new",
            "Z",
            "--kind",
            "like",
            "--topic",
            "pacing",
            "--replaces",
            "t9",
        ).exit_code
        == 1
    )
    pmag("taste", "remove", "t4")
    assert current_taste("t1") is None


def test_a_note_is_edited_in_place(monkeypatch):
    add("Slow cuts", "like", "pacing")
    add("Other", "like", "look")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    changed = json.loads(
        pmag(
            "taste",
            "edit",
            "t1",
            "Slower cuts",
            "--kind",
            "habit",
            "--topic",
            "story",
            "--source",
            "said in the chat",
            "--json",
        ).stdout
    )
    assert (changed["id"], changed["text"], changed["kind"], changed["topic"]) == (
        "t1",
        "Slower cuts",
        "habit",
        "story",
    )
    assert (changed["source"], changed["changed_by"], changed["by"]) == (
        "said in the chat",
        "claude",
        "you-terminal",
    )
    assert changed["changed_at"]
    assert pmag("taste", "edit", "t1", "--source", "later").exit_code == 0
    assert "from later  Slower cuts" in pmag("taste").stdout
    assert pmag("taste", "edit", "t1").exit_code == 1
    assert "Nothing to change" in pmag("taste", "edit", "t1").output
    assert pmag("taste", "edit", "t9", "x").exit_code == 1
    clash = pmag("taste", "edit", "t1", "other", "--kind", "like")
    assert (
        clash.exit_code == 1 and "t2" in clash.output and "--replaces" in clash.output
    )
    assert pmag("taste", "edit", "t1", "Changed").stdout.strip() == "Changed t1."


def test_a_topic_changes_on_notes_whose_text_differs_only_by_case():
    from pocketmagpie.state import config_path

    path = config_path().with_name("taste.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    note = {"actor": "claude", "at": "2026-01-01T00:00:00+00:00"}
    path.write_text(
        json.dumps(
            {
                "next_number": 3,
                "tastes": [
                    {"id": "t1", "kind": "like", "text": "Music", **note},
                    {"id": "t2", "kind": "habit", "text": "music", **note},
                ],
            }
        )
    )
    assert pmag("taste", "edit", "t1", "--topic", "sound").exit_code == 0
    assert pmag("taste", "edit", "t2", "music", "--topic", "sound").exit_code == 0
    assert pmag("taste", "edit", "t2", "MUSIC!").exit_code == 0
    assert pmag("taste", "edit", "t2", "MUSIC").exit_code == 1


def test_the_log_says_kind_and_topic_but_never_text_or_source(tmp_path):
    from pocketmagpie.state import activities, open_folder

    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    pmag("open", str(folder.root))
    add("Secretword", "like", "pacing", "--source", "Hiddensource")
    pmag(
        "taste",
        "edit",
        "t1",
        "Newsecret",
        "--topic",
        "story",
        "--source",
        "Othersource",
    )
    commands = [a.command for a in activities(folder) if a.command.startswith("taste")]
    assert commands == [
        "taste add --new <text> --kind like --topic pacing --source --json",
        "taste edit t1 <text> --topic story --source",
    ]


def test_an_ended_chain_of_replacements_points_at_the_newest_note():
    from pocketmagpie.taste import current_taste

    add("One", "like", "pacing")
    add("Two", "like", "pacing", "--replaces", "t1")
    add("Three", "like", "pacing", "--replaces", "t2")
    assert current_taste("t1") == "t3"


def test_an_id_is_not_given_again_after_its_note_is_removed():
    add("One", "like", "pacing")
    add("Two", "like", "pacing")
    pmag("taste", "remove", "t2")
    assert add("Three", "like", "pacing")["id"] == "t3"


def test_a_bad_kind_topic_text_or_source_says_what_is_wrong():
    refused = {
        "kind": pmag(
            "taste", "add", "--new", "x", "--kind", "love", "--topic", "story"
        ),
        "topic": pmag(
            "taste", "add", "--new", "x", "--kind", "like", "--topic", "moods"
        ),
        "text": pmag(
            "taste", "add", "--new", " ", "--kind", "like", "--topic", "story"
        ),
        "source": pmag(
            "taste",
            "add",
            "--new",
            "x",
            "--kind",
            "like",
            "--topic",
            "story",
            "--source",
            " ",
        ),
    }
    assert "Taste is one of like, dislike, habit" in refused["kind"].output
    assert "Taste topic is one of story" in refused["topic"].output
    assert "A taste note has 1 to 300 characters" in refused["text"].output
    assert "A source has 1 to 120 characters" in refused["source"].output
    add("One", "like", "pacing")
    assert "A taste note has 1 to 300" in pmag("taste", "edit", "t1", " ").output


def test_the_json_list_holds_every_note_however_long_the_list_is():
    for number in range(MAX_TASTES - 1):
        add_taste("like", f"Note {number} " + "é" * 120, "other", "comment 4")
    add_taste("like", "Cuts\u00a0on the beat", "other")
    result = pmag("taste", "--json")
    answer = json.loads(result.stdout)
    assert list(answer) == ["taste"] and len(answer["taste"]) == MAX_TASTES
    assert answer["taste"][0]["text"] == "Cuts\u00a0on the beat"
    assert "é" * 120 in result.stdout
    assert listed("list") == answer["taste"]


def test_the_json_list_puts_the_latest_change_first_with_its_day_and_no_more():
    from pocketmagpie.state import config_path

    note = {"kind": "like", "actor": "claude"}
    path = config_path().with_name("taste.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "next_number": 3,
                "tastes": [
                    {
                        "id": "t1",
                        "text": "Changed later",
                        "at": "2026-01-01T12:00:00+00:00",
                        "changed_at": "2026-03-01T12:00:00+00:00",
                        "changed_by": "claude",
                        "source": "comment 4",
                        **note,
                    },
                    {
                        "id": "t2",
                        "text": "Said between",
                        "at": "2026-02-01T12:00:00+00:00",
                        **note,
                    },
                ],
            }
        )
    )
    first, second = listed()
    assert first == {
        "id": "t1",
        "kind": "like",
        "topic": "other",
        "by": "claude",
        "day": "2026-03-01",
        "text": "Changed later",
    }
    assert second["id"] == "t2"
    assert pmag("taste").stdout.splitlines()[1].startswith("  t1 ")


def test_a_note_becomes_newer_when_it_says_something_else_not_when_it_is_refiled():
    for text in ("said first", "said second"):
        add(text)
    pmag("taste", "edit", "t1", "--topic", "look")
    assert [each["id"] for each in listed()] == ["t2", "t1"]
    pmag("taste", "edit", "t1", "said again")
    assert [each["id"] for each in listed()] == ["t1", "t2"]


def undone(id):
    result = pmag("taste", "undo", id, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def removed():
    return json.loads(pmag("taste", "removed", "--json").stdout)["removed"]


def test_undoing_a_merge_brings_back_what_it_replaced_and_takes_it_away():
    from pocketmagpie.taste import current_taste

    add("Cuts every second", "like", "pacing")
    add("Cuts on the beat", "like", "pacing")
    add(
        "Quick cuts on the beat",
        "like",
        "pacing",
        "--replaces",
        "t1",
        "--replaces",
        "t2",
    )
    assert {row["id"]: row["replaced_by"] for row in removed()} == {
        "t1": "t3",
        "t2": "t3",
    }
    done = undone("t3")
    assert [row["text"] for row in done["back"]] == [
        "Cuts every second",
        "Cuts on the beat",
    ]
    assert done["gone"] == "t3"
    assert {row["id"] for row in listed()} == {"t1", "t2"}
    assert current_taste("t1") == "t1" and current_taste("t3") is None
    assert [row["id"] for row in removed()] == ["t3"]


def test_undoing_the_last_of_two_merges_keeps_the_first():
    from pocketmagpie.taste import current_taste

    add("Cuts every second", "like", "pacing")
    add("Quick cuts", "like", "pacing", "--replaces", "t1")
    add("Slow cuts", "like", "pacing", "--replaces", "t2")
    assert undone("t3")["gone"] == "t3"
    assert [row["id"] for row in listed()] == ["t2"]
    assert current_taste("t1") == "t2"


def test_undoing_a_merge_into_an_older_note_keeps_that_note():
    add("Quick cuts", "like", "pacing")
    add("Cuts every second", "like", "pacing")
    add("quick cuts", "like", "pacing", "--replaces", "t2")
    assert undone("t1") == {"back": [listed()[0]], "gone": None}
    assert {row["id"] for row in listed()} == {"t1", "t2"}


def test_a_removed_note_comes_back_as_it_was():
    add("Loud songs", "dislike", "sound", "--source", "comment 4")
    before = listed()
    pmag("taste", "remove", "t1")
    assert "Loud songs" in pmag("taste", "removed").stdout
    assert undone("t1")["back"] == before
    assert listed() == before and taste_rows([])[0]["source"] == "comment 4"
    assert removed() == []
    pmag("taste", "remove", "t1")
    assert "Brought back t1." in pmag("taste", "undo", "t1").stdout


def test_undo_says_why_it_cannot():
    assert "No taste note was removed" in pmag("taste", "removed").stdout
    add("Loud songs", "dislike", "sound")
    assert "t1 was not removed" in pmag("taste", "undo", "t1").stderr
    pmag("taste", "remove", "t1")
    add("loud songs", "like", "sound")
    refused = pmag("taste", "undo", "t1")
    assert refused.exit_code == 1
    assert "t2 already says what t1 said (like)" in refused.stderr
    assert [row["id"] for row in listed()] == ["t2"]


def test_undo_never_goes_past_the_most_notes():
    add("The first", "like", "story")
    pmag("taste", "remove", "t1")
    for number in range(MAX_TASTES):
        add_taste("like", f"Note {number}", "story")
    assert f"keeps {MAX_TASTES} notes" in pmag("taste", "undo", "t1").stderr
    assert len(listed()) == MAX_TASTES


def test_a_note_removed_long_ago_is_forgotten():
    from datetime import datetime, timedelta

    from pocketmagpie import taste

    add("Loud songs", "dislike", "sound")
    add("Slow cuts", "like", "pacing")
    pmag("taste", "remove", "t1")
    saved = taste._saved()
    saved.removed_notes[0].at = datetime.now().astimezone() - timedelta(days=31)
    saved.save(taste._path())
    assert removed() == []
    assert pmag("taste", "undo", "t1").exit_code == 1
    pmag("taste", "remove", "t2")
    assert "Loud songs" not in taste._path().read_text()


def test_pitches_see_a_note_that_came_back():
    from datetime import datetime

    from pocketmagpie.taste import changed_since

    add("Loud songs", "dislike", "sound")
    pmag("taste", "remove", "t1")
    before = datetime.now().astimezone()
    undone("t1")
    assert changed_since(before) == ["t1"]


def test_undo_takes_back_only_the_last_replacement():
    add("Fast cuts", "like", "pacing")
    add("Slow cuts", "like", "pacing", "--replaces", "t1")
    add("Unhurried cuts", "like", "pacing")
    add("slow cuts", "like", "pacing", "--replaces", "t3")
    assert [row["id"] for row in undone("t2")["back"]] == ["t3"]
    assert {row["id"] for row in listed()} == {"t2", "t3"}
    assert [row["id"] for row in undone("t2")["back"]] == ["t1"]


def test_a_merged_note_that_comes_back_still_stands_for_the_ones_before_it():
    from pocketmagpie.taste import current_taste

    add("Fast cuts", "like", "pacing")
    add("Quick cuts", "like", "pacing")
    merged("t1", "t2")
    pmag("taste", "remove", "t3")
    assert current_taste("t1") is None
    undone("t3")
    assert current_taste("t1") == "t3"


def merged(*args):
    result = pmag("taste", "merge", *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def _said_on(id, day, by="you-ui"):
    from datetime import datetime

    from pocketmagpie import taste

    saved = taste._saved()
    note = taste._found(saved, id)
    note.at = datetime.fromisoformat(f"{day}T12:00:00+00:00")
    note.actor = by
    saved.save(taste._path())


def test_a_merged_note_keeps_the_day_words_and_writer_of_the_newest():
    add("Quick cuts", "like", "pacing", "--source", "comment 4")
    add("Fast cuts", "like", "effects", "--source", "comment 1")
    _said_on("t1", "2025-03-01")
    _said_on("t2", "2025-01-01", by="claude")
    made = merged("t1", "t2")
    assert made == {
        "id": "t3",
        "kind": "like",
        "topic": "pacing",
        "by": "you-ui",
        "day": "2025-03-01",
        "text": "Quick cuts",
    }
    assert [row["id"] for row in listed()] == ["t3"]
    [row] = taste_rows([])
    assert (row["source"], row["at"][:10]) == ("comment 4", "2025-03-01")
    assert row["changed_at"] > row["at"]
    assert undone("t3")["gone"] == "t3"
    assert {row["id"] for row in listed()} == {"t1", "t2"}


def test_a_merge_in_new_words_says_who_wrote_them(monkeypatch):
    add("Quick cuts", "like", "pacing")
    add("On the beat", "like", "pacing")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    made = merged("t1", "t2", "--text", "Quick cuts on the beat")
    assert (made["text"], made["by"]) == ("Quick cuts on the beat", "claude")


def test_a_merge_that_would_guess_is_refused():
    add("Slow cuts", "like", "pacing")
    add("Fast cuts", "dislike", "pacing")
    add("Calm", "like", "pacing")
    for args, why in [
        (["t1"], "name two or more"),
        (["t1", "t1"], "name two or more"),
        (["t1", "t9"], "There is no taste note t9"),
        (["t1", "t2"], "different kinds"),
        (["t1", "t2", "--kind", "like"], "different kinds"),
        (["t1", "t2", "--kind", "like", "--text", "calm"], "merge t3 too"),
    ]:
        refused = pmag("taste", "merge", *args)
        assert refused.exit_code == 1 and why in refused.stderr
    assert len(listed()) == 3
    assert merged("t1", "t2", "--kind", "like", "--text", "Slow cuts")["kind"] == "like"


def test_a_note_replaced_long_ago_still_leads_to_the_newest_after_an_undo():
    from datetime import datetime, timedelta

    from pocketmagpie import taste

    add("Fast cuts", "like", "pacing")
    add("Quick cuts", "like", "pacing", "--replaces", "t1")
    saved = taste._saved()
    saved.removed_notes[0].at = datetime.now().astimezone() - timedelta(days=31)
    saved.save(taste._path())
    add("Slow cuts", "like", "pacing", "--replaces", "t2")
    undone("t3")
    assert taste.current_taste("t1") == "t2"


def test_the_log_names_merge_and_undo_and_hides_the_words():
    from pocketmagpie.cli import logged

    line = logged(["taste", "merge", "t1", "t2", "--kind", "like", "--text", "Slow"])
    assert "taste merge t1 t2" in line and "Slow" not in line
    assert logged(["taste", "undo", "t3"]).endswith("taste undo t3")


def _add(pmag, text, *more):
    return pmag("taste", "add", text, "--kind", "like", "--topic", "pacing", *more)


def test_a_note_is_compared_with_those_there_before_it_is_kept(pmag):
    assert _add(pmag, "Slow cuts").exit_code == 0
    pmag("taste", "add", "--new", "Warm", "--kind", "like", "--topic", "look")

    asked = _add(pmag, "Cuts that take their time")

    assert asked.exit_code == 1
    assert 't1 like "Slow cuts"' in asked.output
    assert 't2 like "Warm"' in asked.output
    assert "--replaces" in asked.output
    assert "--new" in asked.output
    assert [each["text"] for each in taste_rows([])] == ["Slow cuts", "Warm"]


def test_a_note_can_be_put_into_another_or_kept_as_new(pmag):
    _add(pmag, "Slow cuts")

    assert _add(pmag, "Slow cuts on faces", "--replaces", "t1").exit_code == 0
    assert _add(pmag, "Slow cuts on faces").exit_code == 0
    assert _add(pmag, "Calm music", "--new").exit_code == 0

    texts = {each["text"] for each in taste_rows([])}
    assert texts == {"Slow cuts on faces", "Calm music"}


def test_the_log_says_that_a_note_was_not_kept_but_no_words_of_the_others(
    pmag, tmp_path
):
    from pocketmagpie.state import open_folder

    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    pmag("open", str(folder.root))
    _add(pmag, "Secretword cuts")

    assert _add(pmag, "Another").exit_code == 1

    log = (folder.state / "activity.jsonl").read_text()
    assert "Not kept yet" in log
    assert "Secretword" not in log


def typed(text, *types, more=()):
    options = [part for each in types for part in ("--video-type", each)]
    return add(text, "like", "pacing", *options, *more)


def types_of():
    return {row["id"]: row.get("video_types") for row in listed()}


def test_a_note_can_hold_only_for_some_kinds_of_video():
    assert typed("Long holds", "cinematic", "travel")["video_types"] == [
        "cinematic",
        "travel",
    ]
    assert "video_types" not in typed("Warm colours")
    assert types_of() == {"t1": ["cinematic", "travel"], "t2": None}
    assert "[only cinematic, travel]  Long holds" in pmag("taste").stdout
    assert taste_rows([])[0]["video_types"] == ["cinematic", "travel"]


def test_the_file_holds_video_types_only_for_notes_that_have_them():
    from pocketmagpie import taste

    typed("Warm colours")
    assert "video_types" not in taste._path().read_text()
    typed("Long holds", "cinematic")
    saved = json.loads(taste._path().read_text())
    assert [each.get("video_types") for each in saved["tastes"]] == [
        None,
        ["cinematic"],
    ]


@pytest.mark.parametrize(
    "types, why",
    [
        ([" "], "A video type has 1 to 40 characters"),
        (["x" * 41], "A video type has 1 to 40 characters"),
        (["slow\nfast"], "without line breaks"),
        (["Vlog", "vlog"], "named twice"),
        ([f"kind {number}" for number in range(11)], "at most 10 video types"),
    ],
)
def test_bad_video_types_are_refused(types, why):
    typed("Long holds")
    options = [part for each in types for part in ("--video-type", each)]
    for args in (
        ["add", "--new", "x", "--kind", "like", "--topic", "look"],
        ["edit", "t1"],
    ):
        refused = pmag("taste", *args, *options)
        assert refused.exit_code == 1 and why in refused.stderr
    assert types_of() == {"t1": None}


def test_ten_video_types_of_forty_characters_are_kept():
    kinds = [f"{number}".ljust(40, "x") for number in range(10)]
    assert typed("Long holds", *kinds)["video_types"] == kinds


def test_the_same_words_for_other_kinds_change_the_note():
    typed("Long holds", "cinematic")
    assert typed("long HOLDS", "vlog")["id"] == "t1"
    assert types_of() == {"t1": ["vlog"]}
    assert taste_rows([])[0]["changed_at"]
    assert typed("Long holds")["id"] == "t1"
    assert types_of() == {"t1": None}


def test_the_same_words_for_the_same_kinds_change_nothing():
    typed("Long holds", "Cinematic", "vlog")
    typed("Long holds", "VLOG", "cinematic")
    [row] = taste_rows([])
    assert row["video_types"] == ["Cinematic", "vlog"] and "changed_at" not in row


def test_video_types_are_changed_kept_and_taken_off_in_place():
    typed("Long holds", "cinematic")
    pmag("taste", "edit", "t1", "Longer holds", "--topic", "look")
    assert types_of() == {"t1": ["cinematic"]}
    assert pmag("taste", "edit", "t1", "--video-type", "vlog").exit_code == 0
    assert types_of() == {"t1": ["vlog"]}
    both = pmag("taste", "edit", "t1", "--video-type", "vlog", "--every-video")
    assert both.exit_code == 1 and "leave out" in both.stderr
    assert pmag("taste", "edit", "t1", "--every-video").exit_code == 0
    assert types_of() == {"t1": None}


def test_replacing_notes_without_video_types_keeps_theirs():
    typed("Long holds", "cinematic")
    typed("Very long holds", more=("--replaces", "t1"))
    assert types_of() == {"t2": ["cinematic"]}
    typed("Holds of any length", "vlog", more=("--replaces", "t2"))
    assert types_of() == {"t3": ["vlog"]}


def test_replacing_into_a_note_for_every_video_keeps_it_for_every_video():
    typed("Long holds")
    typed("Slow holds", "cinematic")
    typed("long holds", more=("--replaces", "t2"))
    assert types_of() == {"t1": None}


@pytest.mark.parametrize(
    "first, second, options, kept",
    [
        (["cinematic"], ["Cinematic", "vlog"], [], ["cinematic", "vlog"]),
        (["cinematic"], [], [], None),
        ([], [], [], None),
        (["cinematic"], [], ["--video-type", "travel"], ["travel"]),
    ],
)
def test_a_merged_note_holds_for_every_kind_of_its_notes(first, second, options, kept):
    typed("Long holds", *first)
    typed("Slow holds", *second)
    merged("t1", "t2", *options)
    assert types_of() == {"t3": kept}


def test_a_merge_past_ten_video_types_asks_for_them():
    typed("Long holds", *[f"a{number}" for number in range(6)])
    typed("Slow holds", *[f"b{number}" for number in range(6)])
    refused = pmag("taste", "merge", "t1", "t2")
    assert refused.exit_code == 1 and "at most 10" in refused.stderr
    assert merged("t1", "t2", "--video-type", "vlog")["video_types"] == ["vlog"]


def test_undo_brings_back_the_video_types():
    typed("Long holds", "cinematic")
    typed("Slow holds", "vlog")
    merged("t1", "t2")
    assert [row["video_types"] for row in removed()] == [["cinematic"], ["vlog"]]
    assert "[only vlog]  Slow holds" in pmag("taste", "removed").stdout
    undone("t3")
    assert types_of() == {"t1": ["cinematic"], "t2": ["vlog"]}


def test_the_notes_to_compare_say_their_video_types(pmag):
    _add(pmag, "Slow cuts", "--video-type", "cinematic")

    asked = _add(pmag, "Cuts that take their time")

    assert 't1 like [only cinematic]  "Slow cuts"' in asked.output


def test_the_log_hides_video_types():
    from pocketmagpie.cli import logged

    line = logged(["taste", "edit", "t1", "--video-type", "Secretword"])
    assert line == "taste edit t1 --video-type <text>"
    assert logged(["taste", "edit", "t1", "--every-video"]).endswith("--every-video")
