import json
from datetime import datetime

import pytest
from helpers import fails, pmag
from typer.testing import CliRunner

from pocketmagpie import effect_choices, effects_fit, techniques
from pocketmagpie.cli import app, logged
from pocketmagpie.state import open_folder

TRIED = [
    "Match cut",
    "Freeze and introduce",
    "Speed ramp",
    "Slide over",
    "Whip",
    "Negative whip",
    "Zoom-through",
    "Snap zoom",
]
NEVER_ON_PEOPLE = "On places, vehicles and things, never on people"
MOMENT = {"at": "1", "place": "moment", "shot": {"subject": "view", "cut_out": "no"}}


def choose(answer, *names, video_types=(), about="", own=False):
    more = [part for each in video_types for part in ("--video-type", each)]
    more += ["--about", about] if about else []
    more += ["--own-name"] if own else []
    return pmag("effect-choice", answer, *names, *more)["choices"]


def kept():
    return pmag("effect-choice", "list")["choices"]


def file():
    return json.loads(effect_choices._path().read_text())


@pytest.fixture
def planned(tmp_path):
    folder = tmp_path / "trip"
    folder.mkdir()
    open_folder(folder)
    pmag("plan", "save", "A walk to the lake")


@pytest.fixture
def index(monkeypatch):
    def use(*names):
        made = {
            name: effects_fit.Entry(places=["moment"], bold=2, plain=f"About {name}")
            for name in names
        }
        monkeypatch.setattr(effects_fit, "index", lambda: made)

    return use


def fit(*video_types):
    more = [part for each in video_types for part in ("--video-type", each)]
    return pmag("effects-fit", "--moments", json.dumps([MOMENT]), *more)


def offered(found):
    return {
        row["name"] for rows in found.values() for row in rows if isinstance(row, dict)
    }


def keep_technique(name, about="A door opens"):
    techniques.folder().mkdir(parents=True, exist_ok=True)
    techniques.Technique(
        name=name,
        about=about,
        length=1,
        shots=1,
        holes=[],
        fragment={},
        by="claude",
        at=datetime.now().astimezone(),
    ).save(techniques.folder() / f"{name}.json")


def choose_the_tried_ones():
    choose("like", "Match cut", "Freeze and introduce")
    choose("like", "Speed ramp", about=NEVER_ON_PEOPLE)
    choose("dislike", "Slide over", "Whip", "Negative whip")
    choose("dislike", "Zoom-through", "Snap zoom", video_types=["cinematic"])


def test_the_file_holds_each_answer_and_leaves_out_what_is_empty():
    choose_the_tried_ones()

    assert effect_choices._path().name == "effect-choices.json"
    assert file() == {
        "choices": [
            {"effect": "Match cut", "is_liked": True},
            {"effect": "Freeze and introduce", "is_liked": True},
            {"effect": "Speed ramp", "is_liked": True, "about": NEVER_ON_PEOPLE},
            {"effect": "Slide over", "is_liked": False},
            {"effect": "Whip", "is_liked": False},
            {"effect": "Negative whip", "is_liked": False},
            {
                "effect": "Zoom-through",
                "is_liked": False,
                "video_types": ["cinematic"],
            },
            {"effect": "Snap zoom", "is_liked": False, "video_types": ["cinematic"]},
        ]
    }
    assert kept() == file()["choices"]


@pytest.mark.parametrize(
    "video_types, never_offered",
    [
        ((), {"Slide over", "Whip", "Negative whip"}),
        (("Fast and fun",), {"Slide over", "Whip", "Negative whip"}),
        (
            ("Cinematic",),
            {"Slide over", "Whip", "Negative whip", "Zoom-through", "Snap zoom"},
        ),
    ],
)
def test_effects_fit_offers_the_tried_effects_by_the_kind_of_video(
    planned, index, video_types, never_offered
):
    index(*TRIED)
    choose_the_tried_ones()

    found = fit(*video_types)

    assert offered(found) == set(TRIED) - never_offered
    loved = {row["name"]: row.get("about") for row in found["loved"]}
    assert loved == {
        "Match cut": None,
        "Freeze and introduce": None,
        "Speed ramp": NEVER_ON_PEOPLE,
    }


def test_the_tried_effects_are_ones_that_pmag_has():
    assert set(TRIED) <= set(effects_fit.index())


def test_a_name_is_kept_with_the_capitals_of_the_list_and_once():
    assert choose("like", "slide OVER", "Slide over") == [
        {"effect": "Slide over", "is_liked": True}
    ]


def test_a_new_answer_replaces_the_whole_old_one():
    choose("like", "Whip", video_types=["cinematic"], about="On hard hits")

    choose("dislike", "whip")

    assert kept() == [{"effect": "Whip", "is_liked": False}]


def test_an_unknown_name_is_refused_with_the_closest_and_nothing_is_kept():
    said = fails("effect-choice", "dislike", "Whip", "Speed ramps")

    assert "no effect called Speed ramps. Closest: Speed ramp" in said
    assert "--own-name" in said
    assert kept() == []


def test_an_own_name_is_kept_as_written_and_can_be_answered_again():
    choose("like", "Gold frame wall", own=True)
    choose("dislike", "gold frame WALL", own=True)

    assert kept() == [{"effect": "gold frame WALL", "is_liked": False}]


@pytest.mark.parametrize(
    "args, said",
    [
        (["x" * 61, "--own-name"], "An effect name has 1 to 60 characters"),
        (["Whip", "--about", "x" * 201], "About has"),
        (["Whip", "--video-type", " "], "A video type has 1 to 40 characters"),
    ],
)
def test_what_is_too_long_or_empty_is_refused(args, said):
    assert said in fails("effect-choice", "like", *args)


def test_at_most_300_are_kept_and_one_of_them_can_still_change():
    effect_choices.choose([f"own {n}" for n in range(300)], True, is_own_name=True)

    assert "At most 300" in fails("effect-choice", "like", "Whip")
    choose("dislike", "own 7", own=True)
    assert len(kept()) == 300


def test_forgetting_takes_one_answer_out_whatever_its_capitals():
    choose("dislike", "Whip", "Snap zoom")

    assert pmag("effect-choice", "forget", "whip") == {"forgot": "Whip"}

    assert [each["effect"] for each in kept()] == ["Snap zoom"]
    assert "No like or dislike" in fails("effect-choice", "forget", "Whip")


def test_a_disliked_name_takes_the_saved_technique_of_that_name_out(planned, index):
    index("Tide")
    keep_technique("slow_door")
    keep_technique("match_cut")
    choose("dislike", "slow_door", "Match cut")

    assert fit()["loved"] == []


def test_a_saved_technique_and_an_own_name_say_their_about(planned, index):
    index("Tide")
    keep_technique("slow_door")
    choose("like", "slow_door", about="Only indoors")
    choose("like", "Gold frame wall", about="For the ending", own=True)
    choose("like", "Plain zoom", own=True)
    choose("dislike", "Glitter", own=True)

    assert fit()["loved"] == [
        {
            "name": "slow_door",
            "about": "A door opens Only indoors",
            "show": "pmag technique show slow_door --json",
        },
        {"name": "Gold frame wall", "about": "For the ending"},
        {"name": "Plain zoom", "about": ""},
    ]


def test_a_liked_recipe_that_fits_nowhere_is_not_listed(planned, index):
    index("Tide")
    choose("like", "Whip")

    assert fit()["loved"] == [{"name": "Whip", "about": ""}]

    index("Tide", "Whip")
    moment = MOMENT | {"place": "ending"}
    found = pmag("effects-fit", "--moments", json.dumps([moment]))
    assert found["loved"] == []


def test_without_json_the_answers_and_the_own_names_are_printed(planned, index):
    index("Tide")
    said = CliRunner().invoke(app, ["effect-choice"]).stdout
    assert "None yet" in said
    CliRunner().invoke(
        app,
        ["effect-choice", "like", "Gold wall", "--own-name", "--about", "At the end"],
    )
    CliRunner().invoke(
        app, ["effect-choice", "dislike", "Whip", "--video-type", "cinematic"]
    )

    listed = CliRunner().invoke(app, ["effect-choice", "list"]).stdout
    printed = CliRunner().invoke(
        app, ["effects-fit", "--moments", json.dumps([MOMENT])]
    )

    assert "like  Gold wall: At the end" in listed
    assert "dislike  [only cinematic]  Whip" in listed
    assert "  Gold wall: At the end\n" in printed.stdout


def test_the_log_keeps_no_name_or_about():
    said = logged(
        ["effect-choice", "like", "Gold wall", "--about", "At the end", "--own-name"]
    )

    assert said == "effect-choice like <text> --about --own-name"
