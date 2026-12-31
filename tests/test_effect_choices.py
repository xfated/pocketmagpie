import json
from datetime import datetime

import pytest
from helpers import fails, pmag
from typer.testing import CliRunner

from pocketmagpie import effect_choices, effect_recipes, effects_fit, techniques
from pocketmagpie.cli import app, logged
from pocketmagpie.state import UserError, open_folder

TRIED = [
    "Match cut",
    "Freeze and introduce",
    "Speed ramp",
    "Slide over",
    "Whip",
    "Over the top",
    "Zoom through",
    "Snap zoom",
]
NEVER_ON_PEOPLE = "On places, vehicles and things, never on people"
GUIDE = (
    "Small pictures sit inside things of the place.\n"
    "Works where one shot has a shape that repeats.\n"
    "Cut the shapes out, then land a clip in each on the beat.\n"
    "Change the number of pictures and the shape."
)
MOMENT = {"at": "1", "place": "moment", "shot": {"subject": "view", "cut_out": "no"}}


def choose(answer, *names, video_types=(), condition="", guide="", own=False):
    more = [part for each in video_types for part in ("--video-type", each)]
    more += ["--condition", condition] if condition else []
    more += ["--guide", guide] if guide else []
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
            name: effects_fit.Entry(
                places=["moment"],
                moves=["stays_still"],
                bold=2,
                plain=f"About {name}",
            )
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
    choose("sometimes", "Speed ramp", condition=NEVER_ON_PEOPLE)
    choose("dislike", "Slide over", "Whip", "Over the top")
    choose("dislike", "Zoom through", "Snap zoom", video_types=["cinematic"])


def test_the_file_holds_each_answer_and_leaves_out_what_is_empty():
    choose_the_tried_ones()
    choose("like", "Pictures inside things", guide=GUIDE, own=True)

    assert effect_choices._path().name == "effect-choices.json"
    assert file() == {
        "choices": [
            {"effect": "Match cut", "choice": "liked"},
            {"effect": "Freeze and introduce", "choice": "liked"},
            {
                "effect": "Speed ramp",
                "choice": "sometimes",
                "condition": NEVER_ON_PEOPLE,
            },
            {"effect": "Slide over", "choice": "disliked"},
            {"effect": "Whip", "choice": "disliked"},
            {"effect": "Over the top", "choice": "disliked"},
            {
                "effect": "Zoom through",
                "choice": "disliked",
                "video_types": ["cinematic"],
            },
            {
                "effect": "Snap zoom",
                "choice": "disliked",
                "video_types": ["cinematic"],
            },
            {"effect": "Pictures inside things", "choice": "liked", "guide": GUIDE},
        ]
    }
    assert kept() == file()["choices"]


@pytest.mark.parametrize(
    "video_types, never_offered",
    [
        ((), {"Slide over", "Whip", "Over the top"}),
        (("Fast and fun",), {"Slide over", "Whip", "Over the top"}),
        (
            ("Cinematic",),
            {"Slide over", "Whip", "Over the top", "Zoom through", "Snap zoom"},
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
    loved = [(row["name"], row["choice"]) for row in found["loved"]]
    assert sorted(loved[:2]) == [
        ("Freeze and introduce", "liked"),
        ("Match cut", "liked"),
    ]
    assert loved[2:] == [("Speed ramp", "sometimes")]
    last = found["loved"][-1]
    assert last["condition"] == NEVER_ON_PEOPLE
    assert last["use"] == effects_fit.ONLY_WHERE
    assert "use" not in found["loved"][0]


def test_the_tried_effects_are_ones_that_pmag_has():
    assert set(TRIED) <= set(effects_fit.index())


def test_a_name_is_kept_with_the_capitals_of_the_list_and_once():
    assert choose("like", "slide OVER", "Slide over") == [
        {"effect": "Slide over", "choice": "liked"}
    ]


def test_a_new_answer_replaces_the_old_one_with_its_condition_and_kinds():
    choose("sometimes", "Whip", video_types=["cinematic"], condition="On hard hits")

    choose("dislike", "whip")

    assert kept() == [{"effect": "Whip", "choice": "disliked"}]


@pytest.mark.parametrize("condition", [(), ("--condition", "  ")])
def test_sometimes_needs_a_condition(condition):
    said = fails("effect-choice", "sometimes", "Whip", *condition)

    assert "needs to say when. Fix: add --condition" in said
    assert kept() == []


@pytest.mark.parametrize("answer", ["like", "dislike"])
def test_like_and_dislike_take_a_condition(answer):
    (made,) = choose(answer, "Whip", condition="Indoors")

    assert made["condition"] == "Indoors"
    assert kept() == [made]


def answers():
    return [(each.effect, each.choice) for each in effect_choices.every()]


def test_a_tap_adds_switches_and_takes_back_an_answer():
    assert effect_choices.tap("whip", "none")
    assert effect_choices.tap("whip", "liked")
    assert answers() == [("Whip", "liked")]
    assert effect_choices.tap("Whip", "disliked")
    assert answers() == [("Whip", "disliked")]
    assert effect_choices.tap("Whip", "none")
    assert effect_choices.tap("Whip", "none")
    assert answers() == []
    with pytest.raises(UserError, match="no effect called Gold wall"):
        effect_choices.tap("Gold wall", "liked")


@pytest.mark.parametrize(
    "held",
    [
        {"choice": "liked", "condition": "Indoors"},
        {"choice": "liked", "video_types": ["cinematic"]},
        {"choice": "disliked", "guide": GUIDE},
        {"effect": "Flash on a beat", "choice": "liked"},
    ],
)
def test_a_tap_leaves_an_answer_that_holds_more_than_a_tick(held):
    held = {"effect": "Flash"} | held
    saved((held.pop("effect"), held.pop("choice"), held))
    before = file()
    name = effect_choices.every()[0].effect

    for answer in ("liked", "disliked", "none"):
        assert not effect_choices.tap(name, answer)

    assert file() == before


@pytest.mark.parametrize(
    "args",
    [["like"], ["sometimes", "--condition", "Indoors"]],
)
def test_a_liked_effect_of_their_own_needs_a_guide(args):
    said = fails("effect-choice", *args, "Gold wall", "--own-name")

    assert "needs a guide" in said
    assert "Fix: add --guide" in said
    assert kept() == []


def test_a_disliked_own_name_and_a_saved_technique_need_no_guide():
    keep_technique("slow_door")

    choose("dislike", "Gold wall", own=True)
    choose("like", "slow_door")

    assert [each["effect"] for each in kept()] == ["Gold wall", "slow_door"]


@pytest.mark.parametrize(
    "names, own, said",
    [
        (["Whip"], False, "only for an effect that isn't in the effects skill"),
        (["whip"], True, "only for an effect that isn't in the effects skill"),
        (["Gold wall"], False, "There is no effect called Gold wall"),
        (["Gold wall", "Tin roof"], True, "A guide is for one effect"),
    ],
)
def test_a_guide_is_for_one_effect_that_is_not_in_the_list(names, own, said):
    more = ["--own-name"] if own else []

    assert said in fails("effect-choice", "like", *names, "--guide", GUIDE, *more)
    assert kept() == []


def test_a_guide_stays_until_another_is_given():
    choose("like", "Gold wall", guide=GUIDE, own=True)

    choose("sometimes", "gold WALL", condition="At the end", own=True)

    assert kept() == [
        {
            "effect": "gold WALL",
            "choice": "sometimes",
            "condition": "At the end",
            "guide": GUIDE,
        }
    ]
    choose("like", "Gold wall", guide="A new way", own=True)
    assert kept()[0]["guide"] == "A new way"


def test_a_guide_keeps_single_line_breaks_and_drops_empty_lines():
    choose("like", "Gold wall", guide="Idea.  \r\n\n\nSteps.\n", own=True)

    assert kept()[0]["guide"] == "Idea.\nSteps."


@pytest.mark.parametrize(
    "guide, said",
    [
        ("x" * 1501, "A guide has"),
        ("Stand at 1.3521, 103.8198", "never says where"),
    ],
)
def test_a_guide_that_is_too_long_or_says_where_is_refused(guide, said):
    args = ["effect-choice", "like", "Gold wall", "--own-name", "--guide", guide]

    assert said in fails(*args)
    assert kept() == []


def test_a_guide_of_1500_characters_is_kept():
    choose("like", "Gold wall", guide="x" * 1500, own=True)

    assert len(kept()[0]["guide"]) == 1500


def test_an_unknown_name_is_refused_with_the_closest_and_nothing_is_kept():
    said = fails("effect-choice", "dislike", "Whip", "Speed ramps")

    assert "no effect called Speed ramps. Closest: Speed ramp" in said
    assert "--own-name" in said
    assert kept() == []


def test_an_own_name_is_kept_as_written_and_can_be_answered_again():
    choose("dislike", "Gold frame wall", own=True)
    choose("dislike", "gold frame WALL", own=True)

    assert kept() == [{"effect": "gold frame WALL", "choice": "disliked"}]


@pytest.mark.parametrize(
    "args, said",
    [
        (["x" * 61, "--own-name"], "An effect name has 1 to 60 characters"),
        (["Whip", "--condition", "x" * 201], "A condition has"),
        (["Whip", "--video-type", " "], "A video type has 1 to 40 characters"),
    ],
)
def test_what_is_too_long_or_empty_is_refused(args, said):
    assert said in fails("effect-choice", "sometimes", "--condition", "x", *args)


def test_at_most_300_are_kept_and_one_of_them_can_still_change():
    effect_choices.choose(
        [f"own {n}" for n in range(300)], "disliked", is_own_name=True
    )

    assert "At most 300" in fails("effect-choice", "like", "Whip")
    choose("dislike", "own 7", own=True)
    assert len(kept()) == 300


def test_forgetting_takes_one_answer_out_whatever_its_capitals():
    choose("dislike", "Whip", "Snap zoom")

    assert pmag("effect-choice", "forget", "whip") == {"forgot": "Whip"}

    assert [each["effect"] for each in kept()] == ["Snap zoom"]
    assert "Nothing is kept" in fails("effect-choice", "forget", "Whip")


def test_a_disliked_name_takes_the_saved_technique_of_that_name_out(planned, index):
    index("Raindrops")
    keep_technique("slow_door")
    keep_technique("match_cut")
    choose("dislike", "slow_door", "Match cut")

    assert fit()["loved"] == []


def test_liked_ones_come_before_every_sometimes_one(planned, index):
    index("Raindrops", "Whip")
    keep_technique("slow_door")
    keep_technique("paper_flip", about="Paper turns")
    choose("sometimes", "Raindrops", condition="By water")
    choose("sometimes", "slow_door", condition="Only indoors")
    choose("sometimes", "Gold wall", condition="At the end", guide=GUIDE, own=True)
    choose("like", "Tin roof", guide="Rain on tin", own=True)
    choose("like", "Whip", condition="Outdoors")
    choose("dislike", "Glitter", own=True)

    loved = fit()["loved"]

    assert [(row["name"], row["choice"]) for row in loved] == [
        ("Whip", "liked"),
        ("paper_flip", "liked"),
        ("Tin roof", "liked"),
        ("Raindrops", "sometimes"),
        ("slow_door", "sometimes"),
        ("Gold wall", "sometimes"),
    ]
    assert loved[0]["use"] == effects_fit.ONLY_WHERE
    assert loved[1] == {
        "name": "paper_flip",
        "about": "Paper turns",
        "show": "pmag technique show paper_flip --json",
        "choice": "liked",
        "use": effects_fit.MAKE_ANEW,
    }
    assert loved[2] == {
        "name": "Tin roof",
        "choice": "liked",
        "guide": "Rain on tin",
        "use": effects_fit.MAKE_ANEW,
    }
    assert loved[4]["condition"] == "Only indoors"
    assert loved[4]["use"] == f"{effects_fit.ONLY_WHERE} {effects_fit.MAKE_ANEW}"
    assert loved[5] == {
        "name": "Gold wall",
        "choice": "sometimes",
        "condition": "At the end",
        "guide": GUIDE,
        "use": f"{effects_fit.ONLY_WHERE} {effects_fit.MAKE_ANEW}",
    }


@pytest.mark.parametrize("about", ["Pictures inside THINGS", GUIDE])
def test_a_saved_part_and_the_effect_it_shows_are_one(planned, index, about):
    index("Raindrops")
    keep_technique("wall_of_pictures", about=about)
    choose("like", "Pictures inside things", guide=GUIDE, own=True)

    assert fit()["loved"] == [
        {
            "name": "Pictures inside things",
            "about": "",
            "show": "pmag technique show wall_of_pictures --json",
            "choice": "liked",
            "guide": GUIDE,
            "use": effects_fit.MAKE_ANEW,
        }
    ]

    choose("dislike", "Pictures inside things", own=True)

    assert fit()["loved"] == []


def test_a_sometimes_one_counts_only_for_its_kinds_of_video(planned, index):
    index("Raindrops")
    choose("sometimes", "Raindrops", condition="By water", video_types=["cinematic"])

    assert fit()["loved"] == []
    assert fit("Cinematic")["loved"][0]["choice"] == "sometimes"


def test_a_sometimes_one_that_does_not_fit_is_not_loved(planned, index):
    index("Whip")
    choose("sometimes", "Whip", condition="Indoors")
    moment = MOMENT | {"place": "ending"}

    found = pmag("effects-fit", "--moments", json.dumps([moment]))

    assert found["loved"] == []


def test_a_liked_recipe_that_fits_nowhere_is_not_listed(planned, index):
    index("Raindrops")
    choose("like", "Whip")

    assert fit()["loved"] == [{"name": "Whip", "choice": "liked"}]

    index("Raindrops", "Whip")
    moment = MOMENT | {"place": "ending"}
    found = pmag("effects-fit", "--moments", json.dumps([moment]))
    assert found["loved"] == []


def test_without_json_the_answers_conditions_and_guides_are_printed(planned, index):
    index("Raindrops")
    said = CliRunner().invoke(app, ["effect-choice"]).stdout
    assert "None yet" in said
    CliRunner().invoke(
        app,
        ["effect-choice", "sometimes", "Gold wall", "--own-name"]
        + ["--condition", "At the end", "--guide", "Idea.\nSteps."],
    )
    CliRunner().invoke(
        app, ["effect-choice", "dislike", "Whip", "--video-type", "cinematic"]
    )

    listed = CliRunner().invoke(app, ["effect-choice", "list"]).stdout
    printed = CliRunner().invoke(
        app, ["effects-fit", "--moments", json.dumps([MOMENT])]
    )

    assert "sometimes  Gold wall: At the end\n    guide: Idea.\n      Steps." in listed
    assert "disliked  [only cinematic]  Whip" in listed
    assert (
        "  Gold wall\n    condition: At the end\n    guide: Idea.\n      Steps.\n"
        f"    use: {effects_fit.ONLY_WHERE} {effects_fit.MAKE_ANEW}\n"
    ) in printed.stdout


def test_the_log_keeps_no_name_condition_or_guide():
    said = logged(
        ["effect-choice", "sometimes", "Gold wall", "--condition", "At the end"]
        + ["--guide", "Idea", "--own-name"]
    )

    assert said == "effect-choice sometimes <text> --condition --guide --own-name"


@pytest.mark.parametrize(
    "answer, condition",
    [("like", ""), ("sometimes", "By water"), ("dislike", "")],
)
def test_a_saved_part_is_left_out_of_a_kind_of_video_its_answer_does_not_hold_for(
    planned, index, answer, condition
):
    index("Raindrops")
    keep_technique("slow_door")
    choose(answer, "slow_door", condition=condition, video_types=["cinematic"])

    assert fit("Fast and fun")["loved"] == []


@pytest.mark.parametrize(
    "answer, condition, said",
    [
        ("like", "", "Only in these kinds of video: cinematic, calm"),
        ("sometimes", "By water", "By water"),
    ],
)
def test_without_a_kind_of_video_an_answer_for_some_kinds_is_never_a_plain_like(
    planned, index, answer, condition, said
):
    index("Raindrops")
    keep_technique("wall_of_pictures", about=GUIDE)
    choose(
        answer,
        "Pictures inside things",
        condition=condition,
        video_types=["cinematic", "calm"],
        guide=GUIDE,
        own=True,
    )

    [row] = fit()["loved"]

    assert row["name"] == "Pictures inside things"
    assert row["choice"] == "sometimes"
    assert row["condition"] == said
    assert row["video_types"] == ["cinematic", "calm"]
    assert row["use"].startswith(effects_fit.ONLY_WHERE)


def test_without_a_kind_of_video_a_part_disliked_for_one_kind_is_left_out(
    planned, index
):
    index("Raindrops")
    keep_technique("slow_door")
    choose("dislike", "slow_door", video_types=["cinematic"])

    assert fit()["loved"] == []


def test_the_list_of_techniques_shows_and_marks_the_answers():
    keep_technique("slow_door")
    keep_technique("paper_flip", about="Paper turns")
    keep_technique("tin_roof", about=GUIDE)
    keep_technique("plain_one", about="Nothing said")
    choose("dislike", "slow_door")
    choose("sometimes", "paper_flip", condition="Indoors", video_types=["cinematic"])
    choose("like", "Gold wall", guide=GUIDE, own=True)

    found = {row["name"]: row for row in pmag("technique", "list")["techniques"]}
    said = CliRunner().invoke(app, ["technique", "list"]).stdout

    assert found["slow_door"]["choice"] == "disliked"
    assert found["paper_flip"]["choice"] == "sometimes"
    assert found["paper_flip"]["condition"] == "Indoors"
    assert found["paper_flip"]["video_types"] == ["cinematic"]
    assert found["tin_roof"]["choice"] == "liked"
    assert not {"choice", "condition", "video_types"} & found["plain_one"].keys()
    assert "disliked  slow_door: 1 shots" in said
    assert "sometimes  [only cinematic]  paper_flip: 1 shots" in said
    assert "    condition: Indoors" in said
    assert "\nplain_one: 1 shots" in said


def test_a_dislike_takes_no_guide():
    args = ["effect-choice", "dislike", "Gold wall", "--own-name", "--guide", GUIDE]

    result = CliRunner().invoke(app, args)

    assert result.exit_code != 0
    assert kept() == []


def saved(*answers):
    choices = [
        {"effect": effect, "choice": choice, **more} for effect, choice, more in answers
    ]
    effect_choices._path().parent.mkdir(parents=True, exist_ok=True)
    effect_choices._path().write_text(json.dumps({"choices": choices}))


@pytest.mark.parametrize(
    "answers, now",
    [
        (
            [("Trail camera at night", "disliked", {})],
            {"effect": "Hidden camera", "choice": "disliked"},
        ),
        (
            [("Whip", "disliked", {}), ("Negative whip", "disliked", {})],
            {"effect": "Whip", "choice": "disliked"},
        ),
        (
            [("Torn edge", "disliked", {}), ("Tear to the next place", "disliked", {})],
            {"effect": "Paper tear", "choice": "disliked"},
        ),
        (
            [("Negative whip", "disliked", {})],
            {
                "effect": "Whip",
                "choice": "sometimes",
                "condition": "Not: with a negative flash",
            },
        ),
        (
            [("Whip", "liked", {}), ("Negative whip", "disliked", {})],
            {
                "effect": "Whip",
                "choice": "sometimes",
                "condition": "They like: otherwise. Not: with a negative flash",
            },
        ),
        (
            [("Torn edge", "liked", {})],
            {
                "effect": "Paper tear",
                "choice": "liked",
                "condition": "They like: one sheet",
            },
        ),
        (
            [
                ("Torn edge", "sometimes", {"condition": "At the end"}),
                ("Tear to the next place", "disliked", {}),
            ],
            {
                "effect": "Paper tear",
                "choice": "sometimes",
                "condition": "They like: one sheet (At the end). Not: ripped in two",
            },
        ),
    ],
)
def test_answers_about_merged_effects_go_to_the_effect_of_today(answers, now):
    saved(*answers)
    before = file()

    assert kept() == [now]

    assert file() == before


def test_a_merged_effect_keeps_the_kinds_of_video_only_when_each_answer_has_some():
    calm = {"video_types": ["calm"]}
    saved(
        ("Torn edge", "liked", {"video_types": ["travel"]}),
        ("Tear to the next place", "liked", calm),
        ("Tide", "liked", calm),
        ("Rising drink", "liked", {}),
    )

    paper, liquid = kept()

    assert paper["video_types"] == ["calm", "travel"]
    assert "video_types" not in liquid


def test_an_answer_about_one_kind_of_video_leaves_the_other_kinds_alone():
    saved(
        ("Torn edge", "disliked", {"video_types": ["calm"]}),
        ("Tear to the next place", "liked", {}),
    )

    [travel] = effect_choices.for_video(["travel"])
    [calm] = effect_choices.for_video(["calm"])

    assert (travel.choice, calm.choice) == ("liked", "sometimes")


def test_a_new_answer_about_the_whole_effect_ends_the_older_ones_about_its_variants():
    saved(("Whip", "disliked", {}), ("Negative whip", "disliked", {}))

    choose("like", "Whip")

    assert kept() == [{"effect": "Whip", "choice": "liked"}]
    assert file()["choices"] == kept()


def test_an_older_name_can_still_be_answered_and_means_only_that_variant():
    choose("like", "Whip")

    choose("dislike", "negative WHIP")

    [whip] = kept()
    assert (whip["effect"], whip["choice"]) == ("Whip", "sometimes")


def test_forgetting_an_effect_forgets_its_older_names_and_no_other():
    saved(
        ("Torn edge", "liked", {}),
        ("Tear to the next place", "disliked", {}),
        ("Tide", "liked", {}),
    )

    assert pmag("effect-choice", "forget", "paper tear") == {"forgot": "Paper tear"}

    assert [each["effect"] for each in kept()] == ["Rising liquid"]


def test_an_older_name_takes_no_guide():
    args = ["--own-name", "--guide", GUIDE]

    assert "only for an effect that isn't" in fails(
        "effect-choice", "like", "Torn edge", *args
    )


def test_each_older_name_leads_to_an_effect_that_there_is():
    names_of_today = set(effects_fit.index())
    earlier = effect_recipes.earlier_names()

    assert {each.now for each in earlier.values()} <= names_of_today
    keys = [effect_choices.name_key(name) for name in earlier]
    assert len(set(keys)) == len(keys)
    keys_of_today = {effect_choices.name_key(name): name for name in names_of_today}
    for name, key in zip(earlier, keys, strict=True):
        if key in keys_of_today:
            meant = (keys_of_today[key], effect_recipes.WHOLE_EFFECT)
            assert earlier[name] == meant, "an answer of today would mean a variant"


def test_a_saved_part_keeps_its_own_name_when_an_older_effect_had_it(monkeypatch):
    saved(("Trail camera at night", "disliked", {}))
    part = {
        "name": "trail camera at night",
        "about": "A night in the woods",
        "show": "pmag technique show",
    }
    monkeypatch.setattr(effect_recipes, "saved_rows", lambda: [part])

    assert [row["effect"] for row in kept()] == ["Trail camera at night"]


def test_dislikes_for_other_kinds_of_video_are_not_made_one():
    saved(
        ("Whip", "disliked", {"video_types": ["cinematic"]}),
        ("Negative whip", "disliked", {}),
    )

    [whip] = kept()
    assert whip["choice"] == "sometimes"
    assert whip["condition"] == "Not: otherwise (in cinematic), with a negative flash"
    [there] = effect_choices.for_video(["cinematic"])
    assert there.choice == "disliked"


def test_an_answer_under_a_name_that_only_changed_takes_the_place_of_the_older_one():
    saved(("Hidden camera", "liked", {}))
    choose("dislike", "Trail camera at night")

    assert [row["choice"] for row in kept()] == ["disliked"]
    pmag("effect-choice", "forget", "Trail camera at night")
    assert kept() == []


@pytest.mark.parametrize(
    "disliked, now",
    [(["Luma fade"], "Blend"), (["Slow push", "Climb along"], "Push in")],
)
def test_a_dislike_from_before_an_effect_grew_leaves_its_new_ways(disliked, now):
    saved(*((name, "disliked", {}) for name in disliked))

    [row] = kept()
    assert (row["effect"], row["choice"]) == (now, "sometimes")


def test_a_guide_stays_when_answers_are_read_as_one():
    saved(("Flash", "liked", {"guide": "Do it"}), ("Flash cut", "liked", {}))

    [flash] = kept()
    assert flash["guide"] == "Do it"


def test_a_saved_part_named_like_a_new_effect_has_only_answers_about_itself(
    monkeypatch, planned
):
    saved(("Torn edge", "disliked", {}), ("Tear to the next place", "disliked", {}))
    part = {"name": "Paper tear", "about": "It tears", "show": "pmag technique show"}
    monkeypatch.setattr(effect_recipes, "saved_rows", lambda: [part])

    [row] = effects_fit._saved_parts([])[0]
    assert row["choice"] == "liked"


def test_a_part_named_like_one_variant_leaves_that_variant_wanted(monkeypatch):
    saved(("Tear to the next place", "disliked", {}))
    part = {"name": "Torn edge", "about": "It tears", "show": "pmag technique show"}
    monkeypatch.setattr(effect_recipes, "saved_rows", lambda: [part])

    assert [row["choice"] for row in kept()] == ["sometimes"]


def test_answers_that_differ_only_in_capitals_are_one():
    saved(
        ("hidden camera", "liked", {"guide": "Do it"}),
        ("Trail camera at night", "disliked", {}),
    )

    [camera] = kept()
    assert (camera["effect"], camera["choice"]) == ("Hidden camera", "disliked")


def test_the_printed_menu_says_which_variant_they_do_not_want():
    saved(("Tile flash", "disliked", {}))
    printed = CliRunner().invoke(app, ["effects-menu"]).stdout
    assert "Not: tile by tile" in printed
