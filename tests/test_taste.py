import json

from typer.testing import CliRunner

from pocketmagpie.cli import app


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
        {"id": "t2", "kind": "dislike", "text": "Glitch"}
    ]
    assert pmag("taste").stdout.splitlines()[0] == "t1  like  Slow, warm cuts"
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
