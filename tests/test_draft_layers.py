import json

import pytest
import test_server
import test_transitions
from helpers import fails, pmag
from typer.testing import CliRunner

from pocketmagpie import draft_layers, edit, effects, transitions
from pocketmagpie.cli import app
from pocketmagpie.layer_sentences import (
    clip_grade_words,
    effect_words,
    transition_words,
)
from pocketmagpie.layer_words import (
    ANOTHER_CHANGE,
    ANOTHER_EFFECT,
    EFFECT_NAMES,
    TRANSITION_NAMES,
    effect_in_short,
    transition_in_short,
    words_in_short,
)

trip = test_transitions.trip
folder = test_transitions.folder
address = test_server.address

WHOLE = {"from": 0, "to": 4}
TITLE = {"words": "SPRING IN", "font": "DejaVu Sans", "size": 0.03, "colour": "white"}
ZOOM = {
    "move": "frame",
    "settings": {"zoom": [{"at": 0, "value": 1}, {"at": 1, "value": 1.12}]},
}
CLIPS = [
    {
        "clip": "c001",
        "in": 0,
        "until": 1,
        "why": "Running up the hill (the best). Then more",
        "moves": [ZOOM],
        "steady": {"smoothing": 1, "edges": "zoom"},
        "then": {"transition": "slide", "length": 0.2},
    },
    {
        "clip": "c002",
        "in": 0.5,
        "until": 2,
        "speed": 0.5,
        "sound": -6,
        "grade": {"saturation": -1},
        "zones": [
            {
                "key": {"light": [0, 0.5]},
                "grade": {"exposure": 0.5},
                "amount": [{"at": 0.5, "value": 0}, {"at": 1, "value": 1}],
            }
        ],
        "why": "quality 0.60, 50% fit for a mid-energy part",
    },
    {"clip": "c001", "in": 1, "until": 3, "freeze": True},
    {"clip": "c001", "in": 1, "until": 4, "reverse": True},
]
EFFECTS = [
    {"effect": "text", "settings": TITLE, "from": 0, "to": 1},
    {"effect": "grain", **WHOLE},
    {"effect": "grain", **WHOLE},
    {"effect": "tone", "settings": {"exposure": -1}, "from": 1, "to": 2},
    {
        "effect": "grain",
        "settings": {"amount": [{"at": 2, "value": 0.1}, {"at": 2.5, "value": 0.9}]},
        "from": 2,
        "to": 3,
    },
]
INSET = {
    "clip": "c002",
    "in": 0,
    "box": {"width": 0.5, "height": 0.5},
    "from": 3,
    "to": 4,
}
SOUNDS = [
    {"sound": "swoosh", "at": 1.5, "align": "peak"},
    {"sound": "swoosh", "at": 3, "length": 0.25, "voice": True},
]


@pytest.fixture
def made(folder, monkeypatch, drawn):
    test_transitions.two_shots(folder, monkeypatch, {"transition": "cut"})
    pmag("sounds", "make", "whoosh", "--name", "swoosh", "--length", 1)
    pmag("edit", "grade", "--warmth", 0.4)
    build(clips=CLIPS, effects=EFFECTS, insets=[INSET], sounds=SOUNDS)
    return folder


def build(**parts):
    current = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    pmag("build", json.dumps(current | parts))


def layers(*options):
    return pmag("layers", *options)["layers"]


def by_part(*options):
    return {each["part"]: each for each in layers(*options)}


def told(each):
    return (each["name"], each["start"], each["end"], each["short"]["words"])


def shown_with(monkeypatch, change):
    shown = edit.show

    def changed(*given, **options):
        plan = shown(*given, **options)
        change(plan)
        return plan

    monkeypatch.setattr(draft_layers.edit, "show", changed)


def test_every_kind_of_row_has_its_part_times_and_words(made):
    found = by_part()

    assert [(part, *told(each)) for part, each in found.items()] == [
        ("effects/1", "SPRING IN", 0.0, 1.0, "small white words"),
        ("insets/1", "Clip on top: Clip 2", 3.0, 4.0, "a second clip over this one"),
        ("effects/2", "Tiny specks", 0.0, 4.0, "like an old film photo"),
        ("clips/1/zoom", "Zoom in: Running up the hill", 0.0, 1.0, "moves closer"),
        ("clips/1/steady", "Steadied: Running up the hill", 0.0, 1.0, "less shaking"),
        ("settings/grade", "Colours of the whole video", 0.0, 4.0, "warmer"),
        ("look", "The look of the video", 0.0, 4.0, None),
        (
            "clips/1/then",
            "Slide to the next clip",
            0.9,
            1.1,
            "one clip slides over the other",
        ),
        ("effects/4", "Light and colour: Clip 2", 1.0, 2.0, "much darker"),
        ("clips/2/speed", "Slow motion: Clip 2", 1.0, 2.0, "half speed"),
        ("clips/2/grade", "Colours: Clip 2", 1.0, 2.0, "black and white"),
        (
            "effects/5",
            "Tiny specks: Clip 3",
            2.0,
            3.0,
            "like an old film photo, only here",
        ),
        (
            "clips/3/freeze",
            "Still picture: Clip 3",
            2.0,
            3.0,
            "stands still, like a photo",
        ),
        ("clips/4/reverse", "Backwards: Clip 4", 3.0, 4.0, "the clip plays in reverse"),
        ("clips/1", "Running up the hill", 0.0, 1.0, "“Running up the hill”"),
        ("clips/2", "Clip 2", 1.0, 2.0, "clip number 2 of the video"),
        ("clips/3", "Clip 3", 2.0, 3.0, "clip number 3 of the video"),
        ("clips/4", "Clip 4", 3.0, 4.0, "clip number 4 of the video"),
        ("sounds/1", "Swoosh", 0.835, 1.835, "swoosh"),
        (
            "clips/2/sound",
            "Sound of the clip: Clip 2",
            1.0,
            2.0,
            "what the camera recorded",
        ),
        ("sounds/2", "Voice", 3.0, 3.25, "someone talking"),
        ("song", "Song", 0.0, 4.0, "starts from its beginning"),
    ]
    assert found["look"]["did"] == "like an old film photo, warmer"
    assert found["clips/1/zoom"]["did"] == (
        "The picture moves closer, until things look 12% bigger."
    )
    assert found["effects/5"]["best"] == 2.53
    assert found["clips/2/grade"]["did"] == (
        "Black and white. In one part of the picture only, later on: brighter."
    )
    assert [part for part, each in found.items() if each["in_look"]] == [
        "effects/2",
        "settings/grade",
        "effects/4",
        "clips/2/grade",
        "effects/5",
    ]


def test_one_moment_and_one_part(made):
    assert [each["part"] for each in layers("--at", 1.0)] == [
        "effects/2",
        "settings/grade",
        "look",
        "clips/1/then",
        "effects/4",
        "clips/2/speed",
        "clips/2/grade",
        "clips/2",
        "sounds/1",
        "clips/2/sound",
        "song",
    ]

    [zoom] = layers("--part", "clips/1/zoom")
    assert zoom["settings"]["moves"][0]["move"] == "frame"
    [grade] = layers("--part", "settings/grade")
    assert grade["settings"]["grade"]["warmth"] == 0.4
    [song] = layers("--part", "song")
    assert set(song["settings"]) == {"song_start", "song_delay"}
    assert "settings" not in layers()[0]
    assert "Fix: pmag layers" in fails("layers", "--part", "clips/9")
    assert "add --revision" in fails("layers", "--alternative", "a")
    assert "There is no revision 99a" in fails("layers", "--revision", 99)


def test_an_older_revision_gives_its_own_layers(made):
    before = pmag("layers")
    build(effects=[], insets=[], sounds=[])

    assert pmag("layers", "--revision", before["revision"]) == before
    assert "effects/1" not in by_part()


def test_the_page_gets_the_layers_of_the_draft_it_shows(made, address):
    revision = pmag("layers")["revision"]
    draft = f"trip-square-r{revision}a-draft-0123abcd.mp4"
    made.output.mkdir(exist_ok=True)
    (made.output / draft).touch()
    build(effects=[])

    status, _, body = test_server.ask(address, f"/api/layers?video={draft}")

    assert status == 200
    assert json.loads(body)["revision"] == revision
    assert json.loads(body)["layers"][0]["name"] == "SPRING IN"
    assert test_server.ask(address, "/api/layers?video=other.mp4")[0] == 404


def test_cut_outs_and_collages_are_told_and_a_broken_layer_keeps_its_name(
    made, monkeypatch
):
    def change(plan):
        plan["insets"][0]["matte"] = {
            "matte": "subject",
            "settings": {"pieces": [{"of": "dog"}]},
        }
        plan["collages"] = [{"from": 0, "to": 1, "cells": []}]
        plan["effects"][0]["settings"]["under_insets"] = True
        plan["effects"][0] |= {"from": 3, "to": 4}
        plan["effects"][1] = {"effect": "vignette", "to": 4, "settings": {"colour": 5}}

    shown_with(monkeypatch, change)
    found = by_part()

    assert found["insets/1"]["name"] == "Cut-out: Clip 2"
    assert found["insets/1"]["short"] == {
        "name": "Dog",
        "words": "placed in front of the words",
    }
    assert told(found["collages/1"]) == (
        "Clips side by side",
        0.0,
        1.0,
        "several clips at once",
    )
    assert found["effects/2"]["name"] == "Darker edges"
    assert found["effects/2"]["short"] == {"name": "Darker edges", "words": None}
    assert found["effects/2"]["did"] is None


@pytest.mark.parametrize("name", sorted(set(effects.EFFECTS) - {"text"}))
def test_every_effect_has_a_name_and_words(name):
    assert name in EFFECT_NAMES
    assert effect_words(name, {})
    assert effect_in_short(name, {}).words != ANOTHER_EFFECT


@pytest.mark.parametrize("name", sorted(set(transitions.TRANSITIONS) - {"cut"}))
def test_every_transition_has_a_name_and_words(name):
    fields = transitions.find(name).settings.model_fields
    ways = getattr(fields.get("way"), "annotation", None)
    assert name in TRANSITION_NAMES
    for way in getattr(ways, "__args__", [None]):
        settings = {"way": way} if way else {}
        assert transition_words(name, {"settings": settings})
        assert transition_in_short(name, settings).words != ANOTHER_CHANGE


def keys(*values):
    return [{"at": at, "value": value} for at, value in enumerate(values)]


@pytest.mark.parametrize(
    "effect, settings, did, words",
    [
        ("tone", {}, "hardly shows", "hardly changed"),
        ("tone", {"saturation": -1}, "Black and white.", "black and white"),
        (
            "tone",
            {"exposure": keys(0, 1.2), "width": 0.5},
            "In one part of the picture only: much brighter. It changes",
            "other colours, in one part",
        ),
        ("grain", {"amount": 0}, "you can't see it", "too weak to see"),
        ("grain", {"amount": 0.2}, "film. Just a touch.", "like an old film photo"),
        (
            "grain",
            {"amount": 0.8, "mask": {}},
            "film. Quite strong.",
            "like an old film photo",
        ),
        ("glow", {"object": {"at": [0, 0]}}, "Only on part", "in one part"),
        (
            "colour_map",
            {},
            "lean towards dark blue and bright parts towards orange",
            "more blue and orange",
        ),
        (
            "colour_map",
            {"strength": 0.2},
            "lean towards",
            "a little more blue and orange",
        ),
        (
            "colour_map",
            {"strength": 0.9, "shadows": "black", "highlights": "#20d040"},
            "towards green",
            "a lot more green",
        ),
        (
            "colour_map",
            {"shadows": "black", "highlights": "white"},
            "towards white",
            "hardly changed",
        ),
        (
            "colour_map",
            {"way": "replace", "strength": 1},
            "turn dark blue",
            "only blue and orange",
        ),
        (
            "colour_map",
            {"way": "replace"},
            "bright parts turn orange",
            "leans to blue and orange",
        ),
        ("fade", {}, "fades to black.", "to black"),
        (
            "fade",
            {"way": "in", "colour": "#ffffff"},
            "appears out of white.",
            "out of white",
        ),
        ("fade", {"amount": 0.5}, "ends partly covered in black.", "partly to black"),
        (
            "fade",
            {"way": "in", "amount": 0.5},
            "starts partly covered",
            "partly out of black",
        ),
        ("fade", {"amount": 0}, "partly covered", "too weak to see"),
        ("flat", {}, "Black covers the picture.", "black over the picture"),
        (
            "flat",
            {"opacity": 0.5, "colour": "#808080"},
            "see through it",
            "see-through grey over the picture",
        ),
        (
            "flat",
            {"width": 0.5, "colour": "#3050ff"},
            "Blue covers part",
            "blue over part of the picture",
        ),
        ("flat", {"opacity": 0}, "see through it", "too weak to see"),
        ("lens", {"bulge": 0.5}, "round lens", "round glass"),
        ("lens", {"swirl": 1}, "twists", "twisted round one point"),
        ("lens", {"ripple": 1}, "Waves", "as on water"),
        ("lens", {"fringe": 1}, "drift apart", "red and blue at the edges"),
        ("lens", {}, "you can't see it", "too weak to see"),
        ("light_leak", {"colour": "#402000"}, "Soft brown light", "soft brown light"),
        (
            "light_leak",
            {"colour": "#ffd0d0"},
            "Soft pale red light",
            "soft pale red light",
        ),
        ("shape", {}, "A box is drawn", "a box over the video"),
        (
            "shape",
            {"shape": "ellipse"},
            "A round shape",
            "a round shape over the video",
        ),
        ("vignette", {"colour": "#8020a0"}, "fade to purple", "fade to purple"),
    ],
)
def test_an_effect_is_told_by_what_it_was_set_to(effect, settings, did, words):
    assert did in effect_words(effect, settings)
    assert words in effect_in_short(effect, settings).words


@pytest.mark.parametrize(
    "settings, name, words",
    [
        ({"words": "Hi", "size": 0.1, "colour": "#ff0000"}, "“Hi”", "big red words"),
        (
            {"words": "Hi", "colour_to": "white", "colour": "red"},
            "“Hi”",
            "words on the video",
        ),
        (
            {"words": "A very long title indeed"},
            "“A very long tit…”",
            "words on the video",
        ),
        ({}, "Words", "words on the video"),
    ],
)
def test_words_on_the_video_are_told_by_size_and_colour(settings, name, words):
    assert words_in_short(settings).model_dump() == {"name": name, "words": words}


def test_rows_tell_how_clips_move_change_and_sound(made, monkeypatch):
    def change(plan):
        first, second, third, _ = plan["clips"]
        first["moves"][0]["settings"]["zoom"] = keys(1.2, 1)
        second["speed"] = keys(1, 2, 3)
        second["then"] = {"transition": "dip", "settings": {"colour": "white"}}
        third["speed"] = 2
        there_and_back = [
            {"at": 2, "value": 1},
            {"at": 2.5, "value": 1.3},
            {"at": 3, "value": 1},
        ]
        third["moves"] = [{"move": "frame", "settings": {"zoom": there_and_back}}]
        third["then"] = {
            "transition": "zoom",
            "length": 0.4,
            "align": "before",
            "settings": {"way": "out"},
        }
        first["then"] = {"transition": "over", "align": "after", "length": 0.4}
        plan["sounds"][0] = {"sound": "gone", "at": 1.5}
        plan["sounds"][1] = {"sound": "swoosh", "at": 0.2, "align": "peak"}
        plan["mix"] = {"song_volume": -80}
        plan["effects"] = [{"effect": "magpie", "to": 4}]

    shown_with(monkeypatch, change)
    found = by_part()

    assert [
        (part, each["name"], each["start"], each["end"], each["short"]["words"])
        for part, each in found.items()
        if part.endswith(("zoom", "then", "speed")) or part in ("sounds/1", "song")
    ] == [
        (
            "clips/1/zoom",
            "Zoom out: Running up the hill",
            0.0,
            1.0,
            "moves further away",
        ),
        ("clips/1/then", "Swoop to the next clip", 1.0, 1.4, "swoops in at the top"),
        ("clips/2/speed", "Speed change: Clip 2", 1.0, 2.0, "speeds up"),
        ("clips/2/then", "Fade through a colour", 1.8, 2.2, "fades through white"),
        ("clips/3/zoom", "Zoom in: Clip 3", 2.0, 3.0, "moves closer, then back"),
        ("clips/3/speed", "Faster: Clip 3", 2.0, 3.0, "2 times normal speed"),
        ("clips/3/then", "Zoom into the next clip", 2.6, 3.0, "pulls back"),
        ("sounds/1", "Gone", 1.5, 2.0, "gone"),
    ]
    assert "effects/1" not in found
    assert (found["sounds/2"]["start"], found["sounds/2"]["end"]) == (0.0, 0.535)


@pytest.mark.parametrize("reverse, when", [(False, "Later on"), (True, "At first")])
def test_a_grade_that_comes_in_is_told_in_the_order_it_is_seen(reverse, when):
    clip = {"in": 0, "out": 2, "reverse": reverse}
    clip["zones"] = [{"grade": {"warmth": 0.4}, "amount": keys(0, 0, 1)}]

    assert clip_grade_words(clip) == f"{when}: warmer."
