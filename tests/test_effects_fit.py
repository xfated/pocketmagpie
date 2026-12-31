import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from typing import get_args

import pytest
from helpers import disc_clip, every_page, fails, ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie import (
    analyse,
    effect_choices,
    effect_examples,
    effect_recipes,
    effects_fit,
    reference_parts,
    techniques,
)
from pocketmagpie.chat import KIT
from pocketmagpie.cli import app
from pocketmagpie.motion import STEP_SECONDS, MotionStep
from pocketmagpie.scan import library, scan
from pocketmagpie.sound import kit, make, recordings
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
                {
                    "places": ["moment"],
                    "moves": ["stays_still"],
                    "bold": 2,
                    "plain": f"About {name}",
                }
                | entry
            )
            for name, entry in entries.items()
        }
        monkeypatch.setattr(effects_fit, "index", lambda: made)

    return use


def shot(**shown):
    return {"subject": "view", "cut_out": "no"} | shown


def moment(at="1", place="moment", has=(), **shown):
    return {"at": at, "place": place, "shot": shot(**shown), "has": list(has)}


def join(at="1", first=None, then=None, has=()):
    return {
        "at": at,
        "place": "join",
        "shot": shot(**(first or {})),
        "next": shot(**(then or {})),
        "has": list(has),
    }


def fit(*moments, **looks):
    given = [part for name, look in looks.items() for part in (f"--{name}", look)]
    return pmag("effects-fit", "--moments", json.dumps(moments or [moment()]), *given)


def refusal(given, *more):
    return fails("effects-fit", "--moments", given, *more)


def names(rows):
    return [row["name"] for row in rows]


def like(name):
    effect_choices.choose([name], "liked")


def dislike(name):
    effect_choices.choose([name], "disliked")


def test_every_recipe_has_an_entry_and_no_entry_is_without_a_recipe():
    assert set(effects_fit.index()) == set(effect_recipes.recipes())


def test_every_sound_of_an_entry_is_one_that_there_is_and_says_why():
    known = (
        set(make.KINDS)
        | {sound.identifier for sound in kit.index().sounds}
        | {each.identifier for each in recordings.RECORDINGS}
    )
    paired = {
        name: entry.sounds
        for name, entry in effects_fit.index().items()
        if entry.sounds
    }
    assert paired
    for name, pairs in paired.items():
        assert set(pairs) <= known, name
        assert all(1 <= len(why.split()) <= 18 for why in pairs.values()), name


def test_every_word_for_how_an_effect_moves_covers_several_effects():
    used = Counter(
        word for entry in effects_fit.index().values() for word in set(entry.moves)
    )
    assert set(used) == set(get_args(effects_fit.Movement))
    assert min(used.values()) >= 2


def test_every_word_for_how_an_effect_moves_is_told_in_a_few_plain_words():
    assert set(effects_fit.MOVES) == set(get_args(effects_fit.Movement))
    assert max(len(meaning.split()) for meaning in effects_fit.MOVES.values()) <= 8


@pytest.mark.parametrize(
    "word, expected",
    [
        (
            "swipes",
            [
                "Whip",
                "Over the top",
                "Slide over",
                "Soft lift",
                "Something lifts the scene",
                "Next scene drapes over something",
                "Burst of cuts",
                "Film strip",
            ],
        ),
        (
            "spins",
            [
                "Zoom through",
                "Turn over",
                "Tiny planet",
                "Reflection dive",
            ],
        ),
        (
            "freezes",
            [
                "Open along lines",
                "Paper opening",
                "Freeze and introduce",
                "Held picture",
                "Viewfinder and click",
                "Instant photo",
            ],
        ),
    ],
)
def test_a_change_to_what_swipes_spins_or_freezes_is_noticed(word, expected):
    index = effects_fit.index()
    assert [name for name in index if word in index[name].moves] == expected


@pytest.mark.parametrize(
    "word, expected",
    [
        ("moves_across", ["Something passes and wipes", "Title reveal", "Light sweep"]),
        ("zooms", ["Zoom through", "Snap zoom", "Push in", "Punch on a hit"]),
        ("flashes", ["Flash", "Bloom to white", "Neon title"]),
        ("shakes", ["Super 8", "VHS camcorder", "Glitch hit", "Drawn mark"]),
        ("tears", ["Paper tear", "Paper opening"]),
    ],
)
def test_an_effect_says_the_movement_that_one_would_rule_it_out_by(word, expected):
    index = effects_fit.index()
    assert [name for name in expected if word not in index[name].moves] == []


def test_the_index_asks_only_for_what_a_shot_can_have():
    known = {
        name: {
            value
            for part in (field.annotation, *get_args(field.annotation))
            for value in get_args(part)
        }
        for name, field in effects_fit.Shown.model_fields.items()
    } | {
        "camera": set(get_args(effects_fit.Camera)),
        "behind": set(effects_fit.BEHIND),
    }
    for name, entry in effects_fit.index().items():
        assert set(entry.looks) <= effects_fit.LOOKS.keys(), name
        for way in entry.needs:
            assert not way.next or (way.places or entry.places) == ["join"], name
            assert set(way.places) <= set(entry.places), name
        for conditions in (*(way.conditions for way in entry.needs), entry.asks):
            assert not conditions.get("next") or "join" in entry.places, name
            for wanted in conditions.values():
                for word, values in wanted.items():
                    assert set(values) <= known[word], name


def test_a_transition_has_a_type_and_nothing_else_has():
    for name, entry in effects_fit.index().items():
        assert bool(entry.transition) == ("join" in entry.places), name


def test_a_combination_names_effects_that_there_are():
    index = effects_fit.index()
    combined = {name: entry for name, entry in index.items() if entry.form}
    assert combined
    assert set(combined) == {name for name, entry in index.items() if entry.parts}
    for name, entry in combined.items():
        assert set(entry.parts) <= index.keys() - {name}, name


HEADINGS_OF_TRANSITIONS = {
    "a cut": "cut",
    "a move of the camera": "camera_move",
    "light": "light",
    "a blend": "blend",
    "an opening": "opening",
    "pieces": "pieces",
    "a thing in the shot": "thing_in_the_shot",
    "a material": "material",
    "a collage": "collage",
}


def test_the_guide_lists_each_transition_under_its_type():
    guide = (KIT / effect_recipes.EFFECTS_SKILL / "SKILL.md").read_text()
    listed = {
        name: HEADINGS_OF_TRANSITIONS[section.split("\n")[0]]
        for section in guide.split("\n### Transitions: ")[1:]
        for name in re.findall(
            r"^- \*\*(.+?)\*\*: ", section.split("\n### ")[0], re.MULTILINE
        )
    }
    assert listed == {
        name: entry.transition
        for name, entry in effects_fit.index().items()
        if entry.transition
    }


def test_a_row_says_its_type_and_the_parts_of_a_combination(planned, index):
    index(
        Whip={"places": ["join"], "transition": "camera_move"},
        Raindrops={"form": "stacked", "parts": ["Whip"]},
    )
    found = fit(join("1"), moment("2"))
    assert found["transitions"][0]["transition"] == "camera_move"
    assert "form" not in found["transitions"][0]
    assert found["effects"][0]["form"] == "stacked"
    assert found["effects"][0]["parts"] == ["Whip"]
    assert "transition" not in found["effects"][0]
    [listed] = pmag("effects-menu")["effects"]
    assert (listed["form"], listed["parts"]) == ("stacked", ["Whip"])


def test_a_row_says_what_the_effect_is_why_it_fits_and_where_to_read_more(
    planned, index
):
    index(
        Raindrops={
            "places": ["join"],
            "needs": [{"next": {"water": ["calm", "wild"]}}],
            "asks": {"shot": {"light": ["sun"]}},
            "has": ["words"],
        }
    )
    found = fit(join("2.68", {"light": "sun"}, {"water": "wild"}, ["words"]))
    assert found["transitions"] == [
        {
            "at": "2.68",
            "name": "Raindrops",
            "plain": "About Raindrops",
            "why": ["next: water wild", "shot: light sun", "has words"],
            "bold": 2,
            "suits": ["anything"],
            "recipe": effect_recipes.recipe_row("Raindrops", "")["recipe"],
            "also_at": [],
        }
    ]
    assert found["effects"] == []


@pytest.mark.parametrize(
    "entry",
    [
        {"places": ["ending"]},
        {"needs": [{"shot": {"water": ["calm"], "subject": ["view"]}}]},
        {"has": ["words"]},
        {"bold": 1},
    ],
    ids=["place", "need", "has", "helper"],
)
def test_an_effect_that_cannot_work_is_ruled_out(planned, index, entry):
    index(Raindrops=entry)
    found = fit()
    assert found["effects"] == []
    assert found["nothing_for"] == ["1"]


def test_a_need_of_one_shot_is_not_met_by_the_other(planned, index):
    index(
        Raindrops={"places": ["join"], "needs": [{"next": {"water": ["calm"]}}]},
        Clones={"places": ["join"], "needs": [{"shot": {"water": ["calm"]}}]},
    )
    calm = {"water": "calm"}
    assert names(fit(join(first=calm))["transitions"]) == ["Clones"]
    assert names(fit(join(then=calm))["transitions"]) == ["Raindrops"]


def test_an_effect_with_several_ways_to_work_needs_only_one_of_them(planned, index):
    index(
        Raindrops={
            "needs": [{"shot": {"water": ["calm"]}}, {"shot": {"subject": ["food"]}}]
        }
    )
    assert names(fit(moment(water="calm"))["effects"]) == ["Raindrops"]
    [row] = fit(moment(subject="food"))["effects"]
    assert row["why"] == ["shot: subject food"]
    assert fit(moment())["effects"] == []


def test_a_disliked_variant_does_not_make_an_effect_loved(planned):
    effect_choices.choose(["Tile flash"], "disliked")
    found = fit(moment(place="moment", subject="building"), dislikes="glow,punchy")
    assert found["loved"] == []
    assert "Flash" not in names(found["effects"])


def test_an_effect_offered_in_spite_of_a_disliked_variant_says_which(planned, index):
    index(Flash={})
    effect_choices.choose(["Tile flash"], "disliked")
    [row] = fit()["effects"]
    assert (row["choice"], row["condition"]) == ("sometimes", "Not: tile by tile")


CLOSE_FACE = {"subject": "person", "cut_out": "whole", "face": "close"}


@pytest.mark.parametrize(
    ("name", "at", "is_offered"),
    [
        ("Rising liquid", join(), False),
        ("Rising liquid", join(first={"subject": "food"}), True),
        ("Rising liquid", join(then={"water": "calm"}), True),
        ("Something lifts the scene", join(), False),
        ("Trace", moment(horizon="shaped"), True),
        ("Trace", moment(horizon="none"), False),
        ("Lights one by one", moment(place="ending", light="lamps"), True),
        ("Lights one by one", join(first={"cut_out": "several"}), False),
        ("Drawn, then real", join(), False),
        ("Drawn, then real", moment(place="opening"), True),
        ("Fly through something", join(first=CLOSE_FACE), False),
        ("Lens flare", moment(), False),
        ("Lens flare", join(), True),
        ("Color pop", moment(subject="object", cut_out="whole", colours="no"), True),
        ("Call-out", moment(has=["words"], cut_out="whole"), True),
    ],
)
def test_a_merged_effect_is_offered_where_one_of_its_variants_works(
    planned, name, at, is_offered
):
    entry = effects_fit.index()[name]
    [given] = effects_fit.MOMENTS.validate_python([at])
    seen = effects_fit._seen(planned, given)
    assert bool(effects_fit._match(entry, given, seen, set())) == is_offered


def test_what_a_shot_asks_for_counts_more_than_a_need_that_is_met(planned, index):
    view, flat = {"subject": ["view"]}, {"horizon": ["flat"]}
    index(
        Raindrops={},
        Clones={"needs": [{"shot": view}]},
        Echo={"asks": {"shot": flat}},
        Mirror={"needs": [{"shot": view}], "asks": {"shot": flat}},
        Halation={"asks": {"shot": {"water": ["wild"]}}},
    )
    found = names(fit(moment(horizon="flat"))["effects"])
    assert found[:3] == ["Mirror", "Echo", "Clones"]
    assert set(found[3:]) == {"Raindrops", "Halation"}


@pytest.fixture
def measured(planned, tmp_path):
    disc_clip(tmp_path / "trip")
    folder = open_folder(tmp_path / "trip")
    [file] = library(folder).files
    features = analyse.clip_features(folder, file)

    def move(*steps):
        features.steps = [
            MotionStep(
                start=number * STEP_SECONDS,
                **({"dx": 0, "dy": 0, "zoom": 0, "jitter": 0} | step),
            )
            for number, step in enumerate(steps)
        ]
        features.save(analyse._features_path(folder, file))

    return move


STILL, PUSH = {}, {"zoom": 1}


@pytest.mark.parametrize(
    "step, camera",
    [
        (STILL, "still"),
        ({"dx": 1}, "sideways"),
        ({"dx": -1}, "sideways"),
        ({"dy": 1}, "up_down"),
        ({"dy": -1}, "up_down"),
        (PUSH, "forward"),
        ({"zoom": -1}, "back"),
        ({"jitter": 1}, "shaky"),
    ],
)
def test_the_camera_is_what_was_measured(measured, index, step, camera):
    measured(step, step, step, step)
    index(
        **{
            each: {"needs": [{"shot": {"camera": [each]}}]}
            for each in get_args(effects_fit.Camera)
        }
    )
    [row] = fit(moment(clip="c001", time=1))["effects"]
    assert row["name"].replace(" ", "_") == camera
    assert row["why"] == [f"shot: camera {camera}"]


ANY_CAMERA = {"camera": list(get_args(effects_fit.Camera))}


@pytest.mark.parametrize("time", [0.8, 1, 1.2])
def test_a_join_looks_back_from_the_end_and_ahead_from_the_start(measured, index, time):
    measured(STILL, STILL, PUSH, PUSH)
    index(
        Raindrops={"places": ["join"], "asks": {"shot": ANY_CAMERA, "next": ANY_CAMERA}}
    )
    at = {"clip": "c001", "time": time}
    [row] = fit(join(first=at, then=at))["transitions"]
    assert row["why"] == ["shot: camera still", "next: camera forward"]


def test_the_first_and_the_last_moment_of_a_clip_are_measured_too(measured, index):
    measured(STILL, PUSH, PUSH)
    index(
        Raindrops={"places": ["join"], "asks": {"shot": ANY_CAMERA}},
        Clones={"asks": {"shot": ANY_CAMERA}},
    )
    start, end = ({"clip": "c001", "time": time} for time in (0, 2))
    found = fit(join("1", first=start), moment("2", **end))
    assert found["transitions"][0]["why"] == ["shot: camera still"]
    assert found["effects"][0]["why"] == ["shot: camera forward"]


def test_a_photo_holds_still_at_any_time(planned, tmp_path, index):
    index(Raindrops={"asks": {"shot": ANY_CAMERA}})
    folder = tmp_path / "trip"
    ffmpeg("-f", "lavfi", "-i", "color=s=320x240", "-frames:v", 1, folder / "p.jpg")
    scan(open_folder(folder))
    [row] = fit(moment(clip="c001", time=9))["effects"]
    assert row["why"] == ["shot: camera still"]


def test_a_camera_that_was_not_measured_is_to_check(planned, index):
    still = {"camera": ["still"]}
    index(Raindrops={"places": ["join"], "needs": [{"shot": still, "next": still}]})
    [row] = fit(join())["transitions"]
    assert row["why"] == [
        "check that shot has camera still",
        "check that next has camera still",
    ]


def test_a_shot_must_name_a_known_clip_and_a_time_in_it(measured):
    for wrong, said in (
        ({"clip": "c009", "time": 1}, "c009 isn't a clip"),
        ({"clip": "c001", "time": 9}, "2 seconds long"),
        ({"clip": "c001"}, "clip and time go together"),
        ({"time": 1}, "clip and time go together"),
    ):
        assert said in refusal(json.dumps([moment(**wrong)]))


def test_every_moment_gets_its_best_before_any_gets_a_second(planned, index):
    calm = {"needs": [{"shot": {"water": ["calm"]}}]}
    index(
        Raindrops=calm,
        Clones=calm,
        Halation={"needs": [{"shot": {"horizon": ["flat"]}}]},
    )
    found = fit(moment("1", water="calm"), moment("2", horizon="flat"))["effects"]
    assert [row["at"] for row in found] == ["1", "1", "2"]


def test_a_moment_with_one_fitting_effect_gets_it_before_others_do(planned, index):
    calm, flat = {"water": ["calm"]}, {"horizon": ["flat"]}
    index(
        Raindrops={"places": ["moment", "ending"], "asks": {"shot": calm}},
        Clones={"needs": [{"shot": calm}]},
        Echo={"needs": [{"shot": flat}]},
    )
    found = fit(moment("1", water="calm"), moment("2", place="ending"))
    assert [(row["at"], row["name"]) for row in found["effects"]] == [
        ("1", "Clones"),
        ("2", "Raindrops"),
    ]


def test_joins_and_other_moments_have_a_list_each_and_no_effect_comes_twice(planned):
    found = fit(join("1"), moment("2"), join("3"), moment("4", has=["words"]))
    for kind, at in (("transitions", {"1", "3"}), ("effects", {"2", "4"})):
        assert len(found[kind]) == effects_fit.SHOWN_OF_A_KIND
        assert len(set(names(found[kind]))) == effects_fit.SHOWN_OF_A_KIND
        assert {row["at"] for row in found[kind]} == at


def test_no_moment_goes_without_when_there_are_many(planned):
    found = fit(*[join(str(number)) for number in range(12)])
    assert {row["at"] for row in found["transitions"]} == set(map(str, range(12)))
    assert found["nothing_for"] == []


def test_a_look_that_was_used_makes_room_for_another(planned, index):
    papers = ["Clones", "Mirror", "Halation", "Snap-in", "Counter", "Route"]
    index(
        Raindrops={"places": ["opening"], "looks": ["paper"]},
        Echo={"looks": ["glow"]},
        **{name: {"looks": ["paper"]} for name in papers},
    )
    found = fit(moment("1", place="opening"), moment("2"))["effects"]
    assert names(found)[:2] == ["Raindrops", "Echo"]


def test_a_liked_look_comes_first_only_where_it_can_work(planned, index):
    index(
        Raindrops={"asks": {"shot": {"subject": ["view"]}}},
        Clones={"looks": ["glow"]},
        Echo={"looks": ["glow"], "needs": [{"shot": {"water": ["wild"]}}]},
        Whip={"looks": ["glow"], "bold": 1},
        Mirror={"looks": ["paper"]},
    )
    assert names(fit()["effects"])[0] == "Raindrops"
    found = fit(likes="glow,film", dislikes="paper")["effects"]
    assert set(names(found)) == {"Clones", "Whip", "Raindrops"}
    assert names(found)[0] in {"Clones", "Whip"}
    assert found[0]["why"] == ["they like glow"]


def test_a_liked_effect_stays_even_with_a_disliked_look(planned, index):
    index(Raindrops={"looks": ["paper"]})
    like("Raindrops")
    assert names(fit(dislikes="paper")["loved"]) == ["Raindrops"]


@pytest.mark.parametrize("liked, others", [(0, 6), (2, 4), (5, 3), (10, 3)])
def test_loved_come_first_and_at_least_3_others(planned, index, liked, others):
    entries = list(effect_recipes.recipes())[:20]
    index(**{name: {} for name in entries})
    for name in entries[:liked]:
        like(name)
    found = fit()
    assert sorted(names(found["loved"])) == sorted(entries[:liked])
    assert len(found["effects"]) == others
    assert not set(names(found["effects"])) & set(entries[:liked])


def test_loved_effects_leave_the_transitions_their_places(planned, index):
    recipes = list(effect_recipes.recipes())
    index(
        **{name: {} for name in recipes[:4]},
        **{name: {"places": ["join"]} for name in recipes[4:14]},
    )
    for name in recipes[:4]:
        like(name)
    assert len(fit(moment("1"), join("2"))["transitions"]) == 6


def test_a_loved_helper_is_listed_but_only_where_it_fits(planned, index):
    index(Raindrops={"bold": 1}, Clones={"needs": [{"shot": {"water": ["wild"]}}]})
    like("Raindrops")
    like("Clones")
    found = fit()
    assert names(found["loved"]) == ["Raindrops"]
    assert found["nothing_for"] == []


def test_loved_effects_stand_at_their_best_moment_the_best_match_first(planned, index):
    index(Raindrops={}, Clones={"asks": {"shot": {"water": ["calm"]}}})
    like("Raindrops")
    like("Clones")
    found = fit(moment("1"), moment("2", water="calm"))["loved"]
    assert [(row["name"], row["at"]) for row in found] == [
        ("Clones", "2"),
        ("Raindrops", "1"),
    ]


def test_saved_techniques_follow_the_loved_recipes_and_take_no_place(planned, index):
    recipes = list(effect_recipes.recipes())[:12]
    index(**{name: {} for name in recipes})
    like(recipes[0])
    keep_technique("slow_door")
    reference_parts.folder().mkdir(parents=True)
    reference_parts.Part(
        name="paper_flip",
        about="A page turns",
        length=1,
        by="claude",
        at=datetime.now().astimezone(),
    ).save(reference_parts.folder() / "paper_flip.json")
    found = fit()
    assert names(found["loved"]) == [recipes[0], "slow_door", "paper_flip"]
    assert [row["show"] for row in found["loved"][1:]] == [
        "pmag technique show slow_door --json",
        "pmag reference parts --json",
    ]
    assert len(found["effects"]) == effects_fit.SHOWN_OF_A_KIND - 1


def keep_technique(name):
    techniques.folder().mkdir(parents=True)
    techniques.Technique(
        name=name,
        about="A door opens",
        length=1,
        shots=1,
        holes=[],
        fragment={},
        by="claude",
        at=datetime.now().astimezone(),
    ).save(techniques.folder() / f"{name}.json")


def test_a_disliked_effect_is_left_out_even_if_liked_before(planned, index):
    index(Raindrops={}, Clones={})
    like("Raindrops")
    dislike("Raindrops")
    found = fit()
    assert found["loved"] == []
    assert names(found["effects"]) == ["Clones"]


def test_asking_again_gives_the_same_list_and_another_workflow_another(planned):
    first = fit()
    assert fit() == first
    pmag("workflow", "new", "second")
    pmag("plan", "save", "A walk to the lake")
    second = fit()
    assert second != first
    pmag("plan", "save", "A later plan")
    assert fit() == second


def test_the_list_is_the_same_in_every_process(planned):
    asked = ["effects-fit", "--moments", json.dumps([join("1"), moment("2")]), "--json"]
    answers = {
        subprocess.run(
            [sys.executable, "-m", "pocketmagpie", *asked],
            env=os.environ | {"PYTHONHASHSEED": seed},
            capture_output=True,
            check=True,
        ).stdout
        for seed in ("1", "2")
    }
    assert len(answers) == 1


def test_what_a_moment_has_counts_as_much_as_a_need(planned, index):
    index(Raindrops={}, Clones={"has": ["words"]}, Mirror={}, Echo={})
    assert names(fit(moment(has=["words"]))["effects"])[0] == "Clones"


def test_a_moment_that_a_loved_effect_also_fits_has_something(planned, index):
    index(Raindrops={})
    like("Raindrops")
    found = fit(moment("1"), moment("2"))
    assert len(found["loved"]) == 1
    assert found["nothing_for"] == []


def test_moments_without_any_effect_are_named(planned, index):
    index(Raindrops={"asks": {"shot": {"water": ["calm"]}}})
    found = fit(moment("1", water="calm"), moment("2"), join("3"))
    assert names(found["effects"]) == ["Raindrops"]
    assert found["nothing_for"] == ["2", "3"]


def test_without_json_the_rows_are_printed(planned, index):
    index(
        Raindrops={
            "needs": [{"shot": {"water": ["calm"]}}],
            "sounds": {"tick": "A drop lands: a dry tick"},
        }
    )
    given = json.dumps([moment("1", water="calm"), moment("2")])
    result = CliRunner().invoke(app, ["effects-fit", "--moments", given])
    assert "1: Raindrops: About Raindrops [shot: water calm]" in result.stdout
    assert "    sound tick: A drop lands: a dry tick" in result.stdout
    assert "No effect for: 2" in result.stdout


def test_sounds_are_given_for_todays_name_an_earlier_one_or_other_letters(index):
    water = {"whoosh": "Water climbs: a rush", "hit": "It is full: a low hit"}
    index(Rising_liquid={"sounds": water}, Blend={})
    asked = ["sounds", "pair", "Tide", "bLEND"]
    assert pmag(*asked)["sounds"] == {"Rising liquid": water, "Blend": {}}
    assert CliRunner().invoke(app, asked).stdout.splitlines() == [
        "Rising liquid:",
        "    sound whoosh: Water climbs: a rush",
        "    sound hit: It is full: a low hit",
        "Blend: no natural sound",
    ]


def test_an_unknown_effect_has_no_pair_and_says_so():
    said = fails("sounds", "pair", "Wobble")
    assert "There is no effect called Wobble. Fix: use a name" in said


def test_a_long_answer_comes_in_pages(planned, index):
    recipes = list(effect_recipes.recipes())
    index(**{name: {"plain": "word " * 60} for name in recipes})
    effect_choices.choose(recipes, "liked")
    pages = every_page("effects-fit", "--moments", json.dumps([moment()]))
    assert len(pages) > 1
    assert sum(len(page["loved"]) for page in pages) == len(recipes)


def test_it_waits_for_a_saved_plan(trip):
    assert "pmag plan save" in refusal(json.dumps([moment()]))


@pytest.mark.parametrize(
    "given, said",
    [
        ([moment(water="snow")], "mirror"),
        ([moment(place="middle")], "opening"),
        ([moment(has=["snow"])], "many_clips"),
        ([], "at least 1"),
        ([moment()] * 13, "at most 12"),
        ([{"at": "1", "place": "moment"}], "shot"),
        ([moment(extra=1)], "extra"),
        ([moment(place="join")], "next"),
        ([join() | {"place": "moment"}], "next"),
    ],
)
def test_wrong_moments_are_refused(planned, given, said):
    refused = refusal(json.dumps(given))
    assert said in refused.lower()
    assert "Fix:" in refused


def test_an_unknown_look_is_refused_with_the_known_ones(planned):
    given = json.dumps([moment()])
    for option in ("--likes", "--dislikes"):
        assert f"{option} takes clean (" in refusal(given, option, "nice")


def test_text_that_is_not_json_is_refused(planned):
    assert "Fix:" in refusal("[{")


def with_job(job, **moment_words):
    return moment(**moment_words) | {"job": job}


def test_a_move_that_does_another_job_is_ruled_out(planned, index):
    index(Slam={"jobs": ["hit"]}, Drift={"jobs": ["soft"]})
    assert names(fit(with_job("soft"))["effects"]) == ["Drift"]


def test_the_job_counts_more_than_what_the_picture_shows(planned, index):
    index(
        Any={"asks": {"shot": {"subject": ["view"]}}},
        Drift={"jobs": ["soft"]},
    )
    best, second = fit(with_job("soft"))["effects"]
    assert (best["name"], best["why"]) == ("Drift", ["job: soft"])
    assert second["name"] == "Any"


def test_no_job_rules_nothing_out(planned, index):
    index(Slam={"jobs": ["hit"]}, Drift={"jobs": ["soft"]})
    found = fit()["effects"]
    assert set(names(found)) == {"Slam", "Drift"}
    assert all(row["why"] == [] for row in found)


def test_an_unknown_job_says_which_there_are(planned):
    said = refusal(json.dumps([with_job("wow")]))
    for job in effects_fit.JOBS:
        assert job in said


def test_every_moment_gets_a_choice(planned, index):
    index(**{f"E{number}": {} for number in range(20)})
    found = fit(*(moment(str(number)) for number in range(5)))["effects"]
    assert Counter(row["at"] for row in found) == {str(n): 2 for n in range(5)}


def test_an_effect_says_where_else_it_fits_as_well(planned, index):
    index(
        Anywhere={"jobs": ["hit", "soft"]},
        Slam={"jobs": ["hit"], "asks": {"shot": {"subject": ["view"]}}},
        Drift={"jobs": ["soft"]},
    )
    found = fit(with_job("hit", at="1"), with_job("soft", at="2"))["effects"]
    where = {row["name"]: (row["at"], row["also_at"]) for row in found}
    assert where == {"Slam": ("1", []), "Anywhere": ("1", ["2"]), "Drift": ("2", [])}


def titled(behind=None, **moment_words):
    return moment(has=["words"], **moment_words) | {"behind": behind}


NEON = {
    "kind": "text style",
    "needs": [{"shot": {"behind": ["dark"]}}],
    "has": ["words"],
}
PLAIN_WIPE = {"kind": "text animation", "bold": 1, "has": ["words"]}


def test_text_styles_and_animations_come_apart_from_effects(planned, index):
    index(Neon=NEON, Wipe=PLAIN_WIPE, Trace={})
    found = fit(titled("dark"))
    assert names(found["text_styles"]) == ["Neon"]
    assert found["text_styles"][0]["why"] == ["shot: behind dark", "has words"]
    assert names(found["text_animations"]) == ["Wipe"]
    assert names(found["effects"]) == ["Trace"]


def test_without_words_no_text_style_or_animation_is_offered(planned):
    found = fit(moment() | {"behind": "dark"})
    assert found["text_styles"] == found["text_animations"] == []


def test_a_text_style_that_cannot_be_read_there_is_ruled_out(planned, index):
    index(Neon=NEON)
    assert fit(titled("bright"))["text_styles"] == []


def test_without_what_lies_behind_the_words_a_style_says_what_to_check(planned, index):
    index(Neon=NEON)
    assert "check that shot has behind dark" in fit(titled())["text_styles"][0]["why"]


def test_a_text_style_alone_leaves_a_moment_without_an_effect(planned, index):
    index(Neon=NEON)
    assert fit(titled("dark"))["nothing_for"] == ["1"]


def test_every_text_recipe_of_the_index_needs_words_or_numbers():
    for name, entry in effects_fit.index().items():
        if entry.kind != "effect":
            assert entry.has in (["words"], ["numbers"]), name


def test_the_guide_lists_text_recipes_in_the_group_that_the_index_gives():
    guide = (KIT / effect_recipes.EFFECTS_SKILL / "SKILL.md").read_text()
    for heading, kind in (
        ("### Text styles", "text style"),
        ("### Text animations", "text animation"),
    ):
        listed = guide.split(f"{heading}\n")[1].split("\n### ")[0]
        in_the_index = {
            name for name, each in effects_fit.index().items() if each.kind == kind
        }
        assert {
            name for name in effect_recipes.recipes() if f"**{name}**:" in listed
        } == (in_the_index)


def test_a_simple_transition_is_offered(planned, index):
    index(Whip={"places": ["join"], "bold": 1}, Vignette={"bold": 1})
    found = fit(join("1"), moment("2"))
    assert names(found["transitions"]) == ["Whip"]
    assert found["effects"] == []


def test_a_moment_served_by_an_effect_from_elsewhere_is_not_left_without(
    planned, index
):
    index(Slam={"jobs": ["hit"]})
    found = fit(with_job("hit", at="1"), with_job("hit", at="2"))
    assert found["effects"][0]["also_at"] == ["2"]
    assert found["nothing_for"] == []


def test_every_job_has_an_effect_for_every_place():
    offered = {
        (place, job)
        for entry in effects_fit.index().values()
        if entry.kind == "effect"
        for place in entry.places
        for job in entry.jobs
    }
    wanted = {
        (place, job)
        for place in ("opening", "join", "moment", "ending")
        for job in effects_fit.JOBS
    }
    assert wanted <= offered


def test_a_text_style_says_which_other_titles_it_fits(planned, index):
    index(Neon=NEON)
    found = fit(*(titled("dark", at=str(number)) for number in range(5)))
    assert found["text_styles"][0]["also_at"] == ["1", "2", "3", "4"]


def test_a_loved_text_style_is_not_measured_against_effects(planned, index):
    index(Neon=NEON, Slam={"jobs": ["hit"]})
    effect_choices.choose(["Neon"], "liked", guide="Letters glow", is_own_name=True)
    found = fit(titled("dark", at="1"), titled("dark", at="2") | {"job": "hit"})
    assert found["loved"][0]["also_at"] == ["2"]


def test_moments_with_the_same_name_do_not_hide_each_other(planned, index):
    index(Slam={"jobs": ["hit"]})
    assert fit(with_job("hit"), with_job("soft"))["nothing_for"] == ["1"]


def test_a_helper_for_joins_and_moments_is_offered_only_at_the_join(planned, index):
    index(Flare={"places": ["join", "moment"], "bold": 1})
    found = fit(join("1"), moment("2"))
    assert (names(found["transitions"]), found["effects"]) == (["Flare"], [])


@pytest.mark.parametrize(
    ("given", "said"),
    [
        (with_job("carry", place="ending"), "no next picture"),
        (join() | {"behind": "dark"}, "a moment of their own"),
    ],
)
def test_words_that_mean_nothing_at_a_place_are_refused(planned, given, said):
    assert said in refusal(json.dumps([given]))


def test_without_json_a_row_says_where_else_it_fits(planned, index):
    index(Slam={"jobs": ["hit"]})
    given = json.dumps([with_job("hit", at="1"), with_job("hit", at="2")])
    printed = CliRunner().invoke(app, ["effects-fit", "--moments", given]).output
    assert "also at 2" in printed


def test_every_recipe_file_starts_with_the_name_that_the_list_gives():
    for name in effect_recipes.recipes():
        file = KIT / effect_recipes.recipe_row(name, "")["recipe"]
        assert file.read_text().startswith(f"**{name}**"), name


def test_a_taste_note_that_names_an_effect_changes_no_list(planned, index):
    index(Raindrops={}, Clones={})
    add_taste("like", "Raindrops", "effects")
    add_taste("dislike", "Never Clones", "effects")
    found = fit()
    assert found["loved"] == []
    assert sorted(names(found["effects"])) == ["Clones", "Raindrops"]


MOST_SUITS = 7


def test_every_entry_says_what_it_suits_in_known_words():
    written = json.loads((KIT / effects_fit.INDEX).read_text())
    for name, entry in effects_fit.index().items():
        assert written[name]["suits"] == entry.suits, name
        assert len(set(entry.suits)) == len(entry.suits), name
        assert not set(entry.suits) & set(entry.wrong_on), name
        assert len(entry.suits) <= MOST_SUITS, name
        assert len(entry.not_because.split()) <= 15, name
        assert bool(entry.not_because) == bool(entry.wrong_on), name


MANY_COLOURS = {"cut_out": "several", "colours": "many"}


@pytest.mark.parametrize(
    "shown, is_offered",
    [
        ({"subject": "person", "face": "close"}, False),
        ({"subject": "person", "face": "small"}, False),
        ({"subject": "people"}, False),
        ({"subject": "animal"}, False),
        ({"subject": "view", "detail": "messy"}, False),
        ({"subject": "building", "parts": "yes", "lines": "yes"}, True),
        ({"subject": "object", "light": "lamps"}, True),
    ],
)
def test_colour_pop_is_for_things_with_clear_parts_and_not_for_the_living(
    planned, shown, is_offered
):
    found = fit(moment(**MANY_COLOURS | shown))
    assert ("Color pop" in names(found["effects"])) == is_offered


def test_every_word_for_what_suits_is_told_in_a_few_plain_words():
    assert set(effects_fit.SUITS) == set(get_args(effects_fit.Suit))
    assert max(len(meaning.split()) for meaning in effects_fit.SUITS.values()) <= 8


@pytest.mark.parametrize(
    "words",
    [
        {"suits": ["anything", "water"]},
        {"wrong_on": ["anything"]},
        {"suits": ["trees"]},
        {"suits": []},
    ],
)
def test_anything_stands_alone_and_other_words_must_be_known(words):
    with pytest.raises(ValueError):
        effects_fit.Entry(
            places=["moment"], moves=["pops"], bold=2, plain="About it", **words
        )


@pytest.mark.parametrize(
    "shown, tags",
    [
        ({"subject": "person", "face": "close"}, {"faces"}),
        ({"subject": "person", "face": "away"}, {"people"}),
        ({"subject": "person"}, set()),
        ({"subject": "people", "face": "small"}, {"people", "groups"}),
        ({"place": "nature"}, {"landscapes"}),
        ({"place": "city", "light": "neon"}, {"city", "lights"}),
        ({"subject": "animal", "place": "nature"}, {"animals"}),
        (
            {"subject": "building", "colours": "many", "lines": "yes", "parts": "yes"},
            {"buildings", "distinct_colours", "strong_lines", "separate_parts"},
        ),
        ({"water": "calm", "detail": "calm"}, {"water", "calm"}),
        ({"detail": "messy", "light": "sun"}, {"messy_detail"}),
    ],
)
def test_the_tags_of_a_described_shot(shown, tags):
    assert effects_fit.tags_of(effects_fit.Shot(**shot(**shown))) == tags


def test_an_effect_that_suits_the_shot_comes_first_and_lists_it(planned, index):
    index(Raindrops={}, Clones={"suits": ["lights"]}, Echo={"suits": ["food"]})
    best = fit(moment(light="lamps"))["effects"][0]
    assert (best["name"], best["suits"], best["why"]) == (
        "Clones",
        ["lights"],
        ["suits lights"],
    )


MESSY = {"wrong_on": ["messy_detail"], "not_because": "Leaves turn into noise."}


def test_an_effect_that_looks_wrong_on_the_shot_is_not_suggested(planned, index):
    index(Raindrops=MESSY)
    found = fit(moment(detail="messy"))
    assert (found["effects"], found["nothing_for"]) == ([], ["1"])
    assert names(fit(moment())["effects"]) == ["Raindrops"]


def test_a_loved_effect_that_looks_wrong_stays_with_a_warning(planned, index):
    index(Raindrops=MESSY)
    like("Raindrops")
    found = fit(moment(detail="messy"))
    assert found["loved"][0]["warning"] == "Leaves turn into noise."
    assert found["nothing_for"] == ["1"]
    [row] = fit(moment("1", detail="messy"), moment("2"))["loved"]
    assert (row["at"], row["also_at"], "warning" in row) == ("2", [], False)


def test_a_person_whose_face_is_not_described_counts_as_a_person(planned, index):
    index(Raindrops={"wrong_on": ["faces", "people"], "not_because": "Skin looks ill."})
    assert fit(moment(subject="person"))["effects"] == []
    assert fit(moment(subject="person", face="none"))["effects"] == []
    assert names(fit(moment(subject="water"))["effects"]) == ["Raindrops"]


@pytest.mark.parametrize(
    "on, messy_first, messy_then",
    [(None, False, False), ("next", True, False), ("shot", False, True)],
)
def test_a_join_is_judged_on_the_side_the_effect_plays_on(
    planned, index, on, messy_first, messy_then
):
    index(Raindrops={"places": ["join"], "on": on} | MESSY)
    messy = {"detail": "messy"}
    assert bool(fit(join(first=messy))["transitions"]) == messy_first
    assert bool(fit(join(then=messy))["transitions"]) == messy_then


def test_the_menu_lists_every_effect_once_apart_from_disliked_ones(index):
    index(
        glass_door={"places": ["join", "moment"]},
        slow_sun={},
        torn_map={"places": ["join"]},
        thin_letters={"kind": "text style"},
    )
    effect_choices.choose(["torn map"], "disliked", is_own_name=True)
    (menu,) = every_page("effects-menu")
    assert [row["name"] for row in menu["transitions"]] == ["glass door"]
    assert [row["name"] for row in menu["effects"]] == ["slow sun"]


def test_with_tags_the_menu_has_text_ones_too_and_says_what_each_tag_means():
    effect_choices.choose(["Match cut"], "disliked")
    pages = every_page("effects-menu", "--tags")
    lists = ("transitions", "effects", "text_styles", "text_animations")
    rows = [row for page in pages for name in lists for row in page[name]]
    assert sorted(row["name"] for row in rows) == sorted(
        set(effects_fit.index()) - {"Match cut"}
    )
    words = pages[0]["words"]
    for row in rows:
        assert row["bold"] and row["moves"]
        assert not row.keys() & {"recipe", "places", "needs"}
        assert row["has_example"] == (row["name"] in effect_examples.examples())
        for tag in ("looks", "jobs", "moves"):
            assert set(row[tag]) <= words[tag].keys()


def test_the_menu_follows_what_the_user_said_for_this_kind_of_video(index):
    index(**{"Snap-in": {}, "Grid build": {}})
    effect_choices.choose(["Snap-in"], "disliked", ["funny"])
    effect_choices.choose(["Grid build"], "sometimes", condition="At dusk")
    (cinematic,) = every_page("effects-menu", "--video-type", "cinematic")
    (funny,) = every_page("effects-menu", "--video-type", "funny")
    assert [row["name"] for row in cinematic["effects"]] == ["Grid build", "Snap-in"]
    (grid,) = funny["effects"]
    assert (grid["choice"], grid["condition"]) == ("sometimes", "At dusk")
