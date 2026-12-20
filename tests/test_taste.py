import json

from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.taste import MAX_TASTES, add_taste


def pmag(*args):
    return CliRunner().invoke(app, args)


def listed(*args):
    result = pmag("taste", *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)["taste"]


def test_taste_is_kept_without_a_folder_listed_filtered_and_removed():
    assert listed() == []
    first = pmag("taste", "add", "--kind", "like", "Slow, warm cuts", "--json")
    assert json.loads(first.stdout) == {"id": "t1", "kind": "like"}
    assert pmag("taste", "add", "--kind", "dislike", "Glitch", "--json").exit_code == 0
    again = pmag("taste", "add", "--kind", "like", "slow, warm CUTS", "--json")
    assert json.loads(again.stdout)["id"] == "t1"
    assert pmag("taste", "add", "--kind", "habit", "--", "-x").exit_code == 0
    assert [row["id"] for row in listed()] == ["t1", "t2", "t3"]
    assert listed("--kind", "dislike") == [
        {"id": "t2", "kind": "dislike", "by": "you-terminal", "text": "Glitch"}
    ]
    assert (
        pmag("taste").stdout.splitlines()[0]
        == "t1  like  by you-terminal  Slow, warm cuts"
    )
    assert json.loads(pmag("taste", "remove", "t2", "--json").stdout) == {
        "removed": ["t2"]
    }
    assert [row["id"] for row in listed()] == ["t1", "t3"]
    assert (
        pmag("taste", "add", "--kind", "like", "More").stdout.strip()
        == "Kept t4 (like)."
    )


def test_taste_refuses_a_bad_kind_a_place_a_long_note_and_an_unknown_id():
    assert pmag("taste", "add", "--kind", "love", "x").exit_code == 1
    assert pmag("taste", "add", "--kind", "like", "x" * 301).exit_code == 1
    assert (
        pmag("taste", "add", "--kind", "like", "Shot at 35.6762, 139.6503").exit_code
        == 1
    )
    assert pmag("taste", "remove", "t9").exit_code == 1
    assert listed() == []


def test_taste_list_refuses_a_bad_kind():
    assert pmag("taste", "list", "--kind", "bogus").exit_code == 1


def test_taste_never_reuses_an_id_when_the_counter_is_behind():
    from pocketmagpie.state import config_path

    assert pmag("taste", "add", "--kind", "like", "One").exit_code == 0
    assert pmag("taste", "add", "--kind", "like", "Two").exit_code == 0
    path = config_path().with_name("taste.json")
    saved = json.loads(path.read_text())
    saved["next_number"] = 1
    path.write_text(json.dumps(saved))
    made = pmag("taste", "add", "--kind", "like", "Three", "--json")
    assert json.loads(made.stdout)["id"] == "t3"


def test_taste_keeps_at_most_one_hundred_notes():
    for number in range(MAX_TASTES - 1):
        add_taste("like", f"Note {number}")
    assert pmag("taste", "add", "--kind", "like", "The last one").exit_code == 0
    assert pmag("taste", "add", "--kind", "like", "One too many").exit_code == 1
    assert len(listed()) == MAX_TASTES == 100


def test_the_log_keeps_taste_ids_and_hides_the_text(tmp_path):
    from pocketmagpie.state import activities, open_folder

    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    pmag("open", str(folder.root))
    for text in ("Secretword", "Other"):
        pmag("taste", "add", "--kind", "like", text)
    pmag("taste", "remove", "t1", "t2")
    commands = [a.command for a in activities(folder) if "taste" in a.command]
    assert "taste remove t1 t2" in commands
    assert not any("Secretword" in command for command in commands)


def test_a_kind_without_notes_is_not_an_empty_list():
    assert "No taste notes yet" in pmag("taste").stdout
    pmag("taste", "add", "--kind", "like", "Slow, warm cuts")
    result = pmag("taste", "list", "--kind", "dislike")
    assert result.exit_code == 0
    assert "No taste note is of that kind. Fix: pmag taste" in result.stdout
    assert "yet" not in result.stdout
    assert result.stdout.count("\n") == 1
    assert json.loads(pmag("taste", "--kind", "dislike", "--json").stdout) == {
        "taste": []
    }


def test_a_note_says_who_wrote_it(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("taste", "add", "--kind", "habit", "Cuts on the beat")
    assert [row["by"] for row in listed()] == ["claude"]
