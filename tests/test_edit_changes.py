import copy
import json

import pytest

from pocketmagpie.edit_changes import changed
from pocketmagpie.state import UserError


def printed():
    return {
        "song_start": 1,
        "clips": [{"clip": f"c00{n}", "in": n, "until": n} for n in (1, 2, 3, 4)],
        "effects": [{"effect": "one"}, {"effect": "two"}],
        "mix": {"song_volume": -3},
    }


def apply(*changes, edit=None):
    return changed(edit or printed(), json.dumps(changes))


def clips_of(edit):
    return [each["clip"] for each in edit["clips"]]


def test_a_value_is_set_and_missing_keys_and_objects_are_made():
    made = apply(
        {"set": "clips/3/in", "to": 2.1},
        {"set": "clips/3/grade/exposure", "to": 0.2},
        {"set": "song_delay", "to": 1},
    )

    assert made["clips"][2] == {
        "clip": "c003",
        "in": 2.1,
        "until": 3,
        "grade": {"exposure": 0.2},
    }
    assert made["song_delay"] == 1


def test_numbers_mean_the_edit_as_printed_whatever_else_is_removed_or_inserted():
    made = apply(
        {"remove": "clips/1"},
        {"insert": "clips/3", "to": {"clip": "x"}},
        {"set": "clips/4/in", "to": 9},
        {"remove": "clips/2"},
    )

    assert clips_of(made) == ["x", "c003", "c004"]
    assert made["clips"][2]["in"] == 9


def test_inserts_keep_their_order_and_a_list_that_is_not_there_is_made():
    made = apply(
        {"insert": "clips/2", "to": {"clip": "a"}},
        {"insert": "clips/2", "to": {"clip": "b"}},
        {"insert": "clips", "to": {"clip": "z"}},
        {"insert": "sounds", "to": {"sound": "s"}},
        {"insert": "clips/1/moves", "to": {"move": "m"}},
    )

    assert clips_of(made) == ["c001", "a", "b", "c002", "c003", "c004", "z"]
    assert made["sounds"] == [{"sound": "s"}]
    assert made["clips"][0]["moves"] == [{"move": "m"}]


def test_an_item_can_be_replaced_by_removing_it_and_inserting_at_its_place():
    made = apply({"remove": "clips/2"}, {"insert": "clips/2", "to": {"clip": "new"}})

    assert clips_of(made) == ["c001", "new", "c003", "c004"]


def test_removing_a_whole_list_or_the_mix_leaves_it_empty_so_that_build_clears_it():
    made = apply({"remove": "effects"}, {"remove": "mix"})

    assert made["effects"] == [] and made["mix"] == {}


def test_the_edit_that_was_given_is_not_modified():
    edit = printed()
    before = copy.deepcopy(edit)

    apply({"set": "clips/1/in", "to": 0}, {"remove": "effects/1"}, edit=edit)

    assert edit == before


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ("nonsense", "isn't a JSON list of changes"),
        ('{"remove": "effects/1"}', "isn't a JSON list of changes"),
        ("[]", "no changes"),
        ("[1]", "Change 1: "),
        ('[{"set": "clips/1/in"}]', "Change 1 (clips/1/in): to: "),
        ('[{"set": "clips/1/in", "to": 1, "x": 2}]', "Change 1 (clips/1/in): x: "),
        ('[{"add": "clips"}]', "Change 1: "),
        ('[{"remove": "clips/9"}]', "Change 1 (clips/9): clips has 4 items"),
        ('[{"set": "clips/0/in", "to": 1}]', "clips has 4 items"),
        ('[{"insert": "clips/5", "to": {}}]', "clips has 4 items"),
        ('[{"insert": "sounds/1", "to": {}}]', "sounds has 0 items"),
        (
            '[{"set": "clips/first/in", "to": 1}]',
            "clips is a list, so it needs a number",
        ),
        ('[{"set": "clips/1/2", "to": 1}]', "clips/1 is an object, so it needs a name"),
        ('[{"set": "clips/1/in/x", "to": 1}]', "clips/1/in is a single value"),
        ('[{"insert": "mix", "to": 1}]', "mix isn't a list"),
        ('[{"remove": "clips/1/grade"}]', "there is no clips/1/grade"),
        ('[{"remove": "insets"}]', "there is no insets"),
        (
            '[{"set": "clip/1/in", "to": 1}]',
            "the edit has song_start, song_delay, clips",
        ),
        ('[{"remove": "clips"}]', "can't be removed"),
        ('[{"remove": "song_start"}]', "can't be removed"),
        (
            '[{"set": "clips/1", "to": {}}, {"set": "clips/01/in", "to": 1}]',
            "Change 2 (clips/01/in): change 1 already",
        ),
        (
            '[{"set": "clips/1/in", "to": 1}, {"remove": "clips/1/in"}]',
            "change 1 already",
        ),
        (
            '[{"remove": "clips/1"}, {"insert": "clips/1/moves", "to": {}}]',
            "change 1 already",
        ),
    ],
)
def test_a_change_that_cannot_be_made_is_refused_with_its_number_and_path(
    changes, says
):
    with pytest.raises(UserError) as refusal:
        changed(printed(), changes)

    assert says in str(refusal.value)
    assert "Fix: " in str(refusal.value)
