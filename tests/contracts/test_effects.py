import pytest

from contracts import checks
from pocketmagpie import effects, maps

NAMES = list(effects.EFFECTS)
EXAMPLES = [
    (name, n) for name in NAMES for n in range(len(effects.EFFECTS[name].examples))
]


@pytest.fixture(autouse=True)
def land_without_a_download():
    with maps.made_up_land():
        yield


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


DRAWN_IN_CHROME = {"text"}
KEYED = [name for name in NAMES if checks.keyed_numbers(effects.EFFECTS[name])]
KEYED_IN_PYTHON = [name for name in KEYED if name not in DRAWN_IN_CHROME]


@pytest.mark.parametrize("name", KEYED_IN_PYTHON)
def test_a_key_changes_the_picture_on_the_frame_at_its_time(name, library):
    tool = effects.EFFECTS[name]
    checks.check_key_changes_the_picture_at_its_time(tool, tool.examples[0], library)


KEYED_EXAMPLES = [(name, n) for name, n in EXAMPLES if name in KEYED]


CHECKED_SETTING_BY_SETTING = [
    (name, n)
    for name, n in KEYED_EXAMPLES
    if n == 0 or name in ("overlay", "path", "shape")
]
CHECKED_WITH_ALL_SETTINGS_AT_ONCE = [
    pair for pair in KEYED_EXAMPLES if pair not in CHECKED_SETTING_BY_SETTING
]


@pytest.mark.parametrize(("name", "number"), CHECKED_SETTING_BY_SETTING)
def test_each_keyed_constant_is_the_plain_value(name, number, library):
    tool = effects.EFFECTS[name]
    checks.check_keyed_constant_equals_the_plain_value(
        tool, tool.examples[number], library
    )


@pytest.mark.parametrize(("name", "number"), CHECKED_WITH_ALL_SETTINGS_AT_ONCE)
def test_all_keyed_constants_at_once_are_the_plain_values(name, number, library):
    tool = effects.EFFECTS[name]
    checks.check_keyed_constants_together_equal_the_plain_values(
        tool, tool.examples[number], library
    )


KEYED_COLOUR = [name for name in NAMES if checks.keyed_colours(effects.EFFECTS[name])]
KEYED_COLOUR_IN_PYTHON = [name for name in KEYED_COLOUR if name not in DRAWN_IN_CHROME]


@pytest.mark.parametrize("name", KEYED_COLOUR_IN_PYTHON)
def test_colour_keys_change_the_colour_on_the_frame_at_their_time(name, library):
    tool = effects.EFFECTS[name]
    checks.check_colour_keys_change_the_colour_at_their_time(
        tool, tool.examples[0], library
    )
