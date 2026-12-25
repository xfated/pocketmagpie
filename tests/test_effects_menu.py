from datetime import datetime

import pytest
from helpers import fails, pmag

from pocketmagpie import effects_menu, reference_parts, techniques
from pocketmagpie.chat import KIT
from pocketmagpie.state import open_folder
from pocketmagpie.taste import add_taste


@pytest.fixture
def trip(tmp_path):
    folder = tmp_path / "trip"
    folder.mkdir()
    open_folder(folder)


@pytest.fixture
def planned(trip):
    pmag("plan", "save", "A walk to the lake")


def menu(subjects="water"):
    return pmag("effects-menu", "--in", subjects)


def names(rows):
    return [row["name"] for row in rows]


def note(text, kind="like"):
    add_taste(kind, text, "effects")


def suited(subjects):
    return {
        name
        for name, suits in effects_menu.showpieces().items()
        if suits == "any" or set(suits) & set(subjects)
    }


def test_every_showpiece_is_a_recipe_with_known_subjects():
    showpieces = effects_menu.showpieces()
    assert set(showpieces) <= set(effects_menu.recipes())
    for suits in showpieces.values():
        assert suits == "any" or (suits and set(suits) <= set(effects_menu.SUBJECTS))


@pytest.mark.parametrize("count", [0, 5, 16, 17, 40])
def test_the_menu_holds_19_or_every_loved_recipe_and_3_more(planned, count):
    loved = list(effects_menu.recipes())[:count]
    for name in loved:
        note(name)
    found = menu("person,thing,landmark,wide")
    assert sorted(names(found["loved"])) == sorted(loved)
    assert len(found["others"]) == max(19, count + 3) - count
    assert not set(names(found["others"])) & set(loved)


def test_a_plan_keeps_its_list_and_another_plan_gets_another(planned):
    first = menu()
    assert menu() == first
    pmag("workflow", "new", "second")
    pmag("plan", "save", "A night in the town")
    assert menu() != first
    pmag("plan", "save", "A later plan of the second video")
    second = menu()
    pmag("plan", "save", "And a last one")
    assert menu() == second


def test_a_copied_workflow_gets_another_list(planned):
    first = menu()
    pmag("workflow", "new", "second", "--copy")
    assert menu() != first


def test_others_suit_what_the_shots_show_and_say_where_to_read_more(planned):
    others = menu("water,sky")["others"]
    assert set(names(others)) <= suited(["water", "sky"])
    for row in others:
        assert row["about"] == effects_menu.recipes()[row["name"]]
        assert (KIT / row["recipe"]).read_text().startswith(f"**{row['name']}**")


def test_nothing_unsuited_is_added_to_fill_the_menu(planned, monkeypatch):
    few = {"Tide": ["water"], "Iris open": ["light"], "Block reveal": "any"}
    monkeypatch.setattr(effects_menu, "showpieces", lambda: few)
    assert sorted(names(menu()["others"])) == ["Block reveal", "Tide"]


def test_a_recipe_named_in_a_dislike_is_left_out(planned, monkeypatch):
    few = {"Tide": ["water"], "Clones": "any", "Clones of light": "any"}
    monkeypatch.setattr(effects_menu, "showpieces", lambda: few)
    note("No Clones of light, please", "dislike")
    assert sorted(names(menu()["others"])) == ["Clones", "Tide"]


def test_names_count_as_whole_words_with_their_capital_longest_first(planned):
    note("Clones of light at dusk, and Counters or a tide")
    note("Usually ends on a Landing.", "habit")
    assert sorted(names(menu()["loved"])) == ["Clones of light", "Landing"]


def test_saved_techniques_and_kept_parts_are_loved_with_how_to_see_them(planned):
    now = datetime.now().astimezone()
    techniques.folder().mkdir(parents=True)
    reference_parts.folder().mkdir(parents=True)
    techniques.Technique(
        name="slow_door",
        about="A door opens",
        length=1,
        shots=1,
        holes=[],
        fragment={},
        by="claude",
        at=now,
    ).save(techniques.folder() / "slow_door.json")
    reference_parts.Part(
        name="paper_flip", about="A page turns", length=1, by="claude", at=now
    ).save(reference_parts.folder() / "paper_flip.json")
    note("Likes Tide")
    found = menu()
    assert found["loved"] == [
        {
            "name": "Tide",
            "about": effects_menu.recipes()["Tide"],
            "recipe": ".claude/skills/effects/recipes/tide.md",
        },
        {
            "name": "slow_door",
            "about": "A door opens",
            "show": "pmag technique show slow_door --json",
        },
        {
            "name": "paper_flip",
            "about": "A page turns",
            "show": "pmag reference parts --json",
        },
    ]
    assert len(found["others"]) == 16


def test_the_menu_waits_for_a_saved_plan_and_known_subjects(trip):
    assert "pmag plan save" in fails("effects-menu", "--in", "water")
    pmag("plan", "save", "A walk to the lake")
    for subjects in ("rain", ""):
        assert "person, animal" in fails("effects-menu", "--in", subjects)
    assert menu("water, sky") == menu("sky,water")
    assert menu(",".join(effects_menu.SUBJECTS))["others"]
