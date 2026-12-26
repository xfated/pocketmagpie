import json
from datetime import datetime

import pytest
from helpers import every_page, fails, pmag
from typer.testing import CliRunner

from pocketmagpie import effects_fit, effects_menu, techniques
from pocketmagpie.cli import app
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


@pytest.fixture
def index(monkeypatch):
    def use(**entries):
        made = {
            name.replace("_", " "): effects_fit.Entry.model_validate(
                {"at": ["moment"], "bold": 2, "plain": f"About {name}"} | entry
            )
            for name, entry in entries.items()
        }
        monkeypatch.setattr(effects_fit, "index", lambda: made)

    return use


def moment(shows=(), place="moment", at="1", **more):
    return {"at": at, "place": place, "shows": list(shows)} | more


def fit(*moments):
    return pmag("effects-fit", "--moments", json.dumps(moments or [moment()]))


def refusal(given):
    return fails("effects-fit", "--moments", given)


def names(rows):
    return [row["name"] for row in rows]


def note(name, kind="like"):
    add_taste(kind, name, "effects")


def test_every_recipe_has_an_entry_and_no_entry_is_without_a_recipe():
    assert set(effects_fit.index()) == set(effects_menu.recipes())


def test_the_index_holds_only_known_facts_and_places():
    for entry in effects_fit.index().values():
        assert entry.at and set(entry.at) <= set(effects_fit.PLACES)
        assert set(entry.needs + entry.next + entry.suits) <= set(effects_fit.FACTS)
        assert entry.bold in (1, 2, 3)
        assert entry.plain


def test_a_row_says_what_the_effect_is_why_it_fits_and_where_to_read_more(planned):
    found = fit(moment(["person", "words"], at="2.68"))
    row = found["suggested"][0]
    entry = effects_fit.index()[row["name"]]
    assert row == {
        "at": "2.68",
        "name": row["name"],
        "plain": entry.plain,
        "why": row["why"],
        "bold": entry.bold,
        "recipe": effects_menu.recipe_row(row["name"], "")["recipe"],
    }
    assert row["why"] and set(row["why"]) <= {"person", "words"}


@pytest.mark.parametrize(
    "entry",
    [
        {"at": ["join"]},
        {"needs": ["person", "sky"]},
        {"next": ["water"]},
        {"suits": ["rain", "night"]},
        {"bold": 1},
    ],
    ids=["place", "need", "next", "suits", "helper"],
)
def test_an_effect_that_cannot_work_is_ruled_out(planned, index, entry):
    index(Tide=entry)
    found = fit(moment(["person"]))
    assert found["suggested"] == []
    assert found["nothing_for"] == ["1"]


def test_what_is_needed_next_must_be_in_the_shot_after(planned, index):
    index(Tide={"next": ["water"]}, Clones={"needs": ["water"]})
    assert names(fit(moment(["water"]))["suggested"]) == ["Clones"]
    assert names(fit(moment(next=["water"]))["suggested"]) == ["Tide"]


def test_a_suiting_fact_may_be_in_either_shot(planned, index):
    index(Tide={"suits": ["rain", "water"]})
    for shown in (moment(["water"]), moment(next=["water"])):
        assert names(fit(shown)["suggested"]) == ["Tide"]


def test_a_specific_match_comes_before_a_general_one(planned, index):
    index(
        Tide={},
        Clones={"needs": ["person"]},
        Echo={"needs": ["person"]},
        Mirror={"needs": ["person"], "next": ["rain"]},
        Landing={"needs": ["sky"]},
        Counter={"suits": ["sky"]},
    )
    found = fit(moment(["person", "sky"], next=["rain"]))["suggested"]
    assert names(found)[:2] == ["Mirror", "Landing"]
    assert names(found)[-2:] == ["Counter", "Tide"]
    assert found[0]["why"] == ["person", "rain"]
    assert found[-1]["why"] == []


def test_the_best_of_each_moment_comes_before_any_second_best(planned, index):
    index(
        Tide={"needs": ["water"]},
        Clones={"needs": ["water"]},
        Landing={"needs": ["sky"]},
    )
    found = fit(moment(["water"], at="1"), moment(["sky"], at="2"))["suggested"]
    assert [row["at"] for row in found] == ["1", "2", "1"]


def test_8_are_suggested_and_no_effect_twice(planned):
    moments = [moment(["words", "person"], at=str(number)) for number in range(3)]
    found = fit(*moments)["suggested"]
    assert len(found) == 8
    assert len(set(names(found))) == 8


@pytest.mark.parametrize("liked, others", [(0, 8), (2, 6), (5, 3), (10, 3)])
def test_loved_come_first_and_at_least_3_others(planned, index, liked, others):
    entries = list(effects_menu.recipes())[:20]
    index(**{name: {} for name in entries})
    for name in entries[:liked]:
        note(name)
    found = fit()
    assert sorted(names(found["loved"])) == sorted(entries[:liked])
    assert len(found["suggested"]) == others
    assert not set(names(found["suggested"])) & set(entries[:liked])


def test_a_loved_helper_is_listed_but_only_where_it_fits(planned, index):
    index(Tide={"bold": 1}, Clones={"needs": ["rain"]})
    note("Tide")
    note("Clones")
    found = fit()
    assert names(found["loved"]) == ["Tide"]
    assert found["nothing_for"] == []


def test_a_loved_effect_is_placed_at_its_best_moment(planned, index):
    index(Tide={"suits": ["water", "sky"]}, Clones={})
    note("Tide")
    found = fit(moment(at="1"), moment(["water"], at="2"))
    assert [row["at"] for row in found["loved"]] == ["2"]


def test_saved_techniques_follow_the_loved_recipes(planned, index):
    index(Tide={})
    note("Tide")
    techniques.folder().mkdir(parents=True)
    techniques.Technique(
        name="slow_door",
        about="A door opens",
        length=1,
        shots=1,
        holes=[],
        fragment={},
        by="claude",
        at=datetime.now().astimezone(),
    ).save(techniques.folder() / "slow_door.json")
    found = fit()
    assert names(found["loved"]) == ["Tide", "slow_door"]
    assert found["loved"][1] == effects_menu.saved_rows()[0]


def test_a_disliked_effect_is_left_out_even_if_liked(planned, index):
    index(Tide={}, Clones={})
    note("Tide")
    note("Never Tide again", "dislike")
    found = fit()
    assert found["loved"] == []
    assert names(found["suggested"]) == ["Clones"]


def test_asking_again_gives_the_same_list_and_another_workflow_another(planned):
    shown = moment(["words"])
    first = fit(shown)
    assert fit(shown) == first
    pmag("workflow", "new", "second")
    pmag("plan", "save", "A walk to the lake")
    second = fit(shown)
    assert second != first
    pmag("plan", "save", "A later plan")
    assert fit(shown) == second


def test_moments_without_any_effect_are_named(planned, index):
    index(Tide={"needs": ["water"]})
    found = fit(moment(["water"], at="1"), moment(at="2"), moment(at="3"))
    assert found["nothing_for"] == ["2", "3"]


def test_a_moment_that_a_loved_effect_also_fits_has_something(planned, index):
    index(Tide={"suits": ["water"]})
    note("Tide")
    found = fit(moment(["water"], at="1"), moment(["water"], at="2"), moment(at="3"))
    assert found["nothing_for"] == ["3"]


def test_without_json_the_rows_are_printed(planned, index):
    index(Tide={"needs": ["water"]})
    result = CliRunner().invoke(
        app, ["effects-fit", "--moments", json.dumps([moment(["water"]), moment()])]
    )
    assert "1: Tide: About Tide [water]" in result.stdout
    assert "Nothing fits: 1" in result.stdout


def test_a_long_answer_comes_in_pages(planned):
    recipes = list(effects_menu.recipes())
    for start in range(0, len(recipes), 8):
        add_taste("like", ", ".join(recipes[start : start + 8]), "effects")
    moments = [
        moment(list(effects_fit.FACTS), place, next=list(effects_fit.FACTS))
        for place in effects_fit.PLACES
    ]
    pages = every_page("effects-fit", "--moments", json.dumps(moments))
    assert len(pages) > 1
    assert sum(len(page["loved"]) for page in pages) == len(recipes)


def test_it_waits_for_a_saved_plan(trip):
    assert "pmag plan save" in refusal(json.dumps([moment()]))


@pytest.mark.parametrize(
    "given, said",
    [
        ([moment(["snow"])], "snow"),
        ([moment(next=["snow"])], "snow"),
        ([moment(place="middle")], "middle"),
        ([], "at least 1"),
        ([moment()] * 13, "at most 12"),
        ([{"at": "1", "place": "join"}], "shows"),
        ([moment(extra=1)], "extra"),
    ],
)
def test_wrong_moments_are_refused(planned, given, said):
    refused = refusal(json.dumps(given))
    assert said in refused.lower()
    assert "Fix:" in refused


def test_the_refusal_of_a_fact_or_place_names_the_known_ones(planned):
    for given in (moment(["snow"]), moment(place="middle")):
        refused = refusal(json.dumps([given]))
        assert ", ".join(effects_fit.PLACES) in refused
        for fact, meaning in effects_fit.FACTS.items():
            assert f"{fact} ({meaning})" in refused


def test_text_that_is_not_json_is_refused(planned):
    assert "Fix:" in refusal("[{")
