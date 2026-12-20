import pytest

from contracts import checks
from pocketmagpie import effects

NAMES = list(effects.EFFECTS)
EXAMPLES = [
    (name, n) for name in NAMES for n in range(len(effects.EFFECTS[name].examples))
]


@pytest.mark.parametrize("name", NAMES)
def test_an_effect_is_listed_and_described(name):
    checks.check_listed_and_described("effects", "effects", effects.EFFECTS, name)


@pytest.mark.parametrize("name", NAMES)
def test_the_examples_of_an_effect_are_valid_and_the_same_after_saving(name, library):
    checks.check_examples_are_valid_and_stable(effects.EFFECTS[name])
    for example in effects.EFFECTS[name].examples:
        effects.check(name, example)


@pytest.mark.parametrize(("name", "number"), EXAMPLES)
def test_an_effect_keeps_its_time_and_its_cache(name, number, library):
    tool = effects.EFFECTS[name]
    checks.check_effect_keeps_its_time(tool, tool.examples[number], library)


KEYED = [name for name in NAMES if checks.keyed_numbers(effects.EFFECTS[name])]


# The stand-in layer draws a gradient, not letters, so it shows no keyed x, y or colour.
# tests/effects/test_text.py checks them in Chrome.
DRAWN_IN_CHROME = {"text"}


@pytest.mark.parametrize("name", [n for n in KEYED if n not in DRAWN_IN_CHROME])
def test_a_key_changes_the_picture_on_the_frame_at_its_time(name, library):
    tool = effects.EFFECTS[name]
    checks.check_key_changes_the_picture_at_its_time(tool, tool.examples[0], library)


KEYED_EXAMPLES = [(name, n) for name, n in EXAMPLES if name in KEYED]


@pytest.mark.parametrize(("name", "number"), KEYED_EXAMPLES)
def test_a_keyed_constant_is_the_plain_value_in_every_example(name, number, library):
    tool = effects.EFFECTS[name]
    checks.check_keyed_constant_equals_the_plain_value(
        tool, tool.examples[number], library
    )


KEYED_COLOUR = [name for name in NAMES if checks.keyed_colours(effects.EFFECTS[name])]


@pytest.mark.parametrize("name", [n for n in KEYED_COLOUR if n not in DRAWN_IN_CHROME])
def test_colour_keys_change_the_colour_on_the_frame_at_their_time(name, library):
    tool = effects.EFFECTS[name]
    checks.check_colour_keys_change_the_colour_at_their_time(
        tool, tool.examples[0], library
    )
