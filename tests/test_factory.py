import pytest
from contracts import checks
from typer.testing import CliRunner

from pocketmagpie import effects, mattes, transitions
from pocketmagpie.cli import app
from pocketmagpie.effects.base import enabled_on
from pocketmagpie.state import UserError

LAST = checks.WINDOW_FRAMES - 1


def test_a_tool_is_named_by_its_function_and_described_by_its_docstring(scratch_tools):
    @effects.effect(examples=[{}], version=3)
    def calm(on):
        """Do   nothing."""
        return "null"

    found = effects.find("calm")
    assert (found.description, found.version) == ("Do nothing.", 3)


def test_a_name_is_used_once_and_has_only_lower_case_letters(scratch_tools):
    with pytest.raises(ValueError, match="'fade'"):

        @effects.effect(examples=[{}])
        def fade(on):
            return "null"

    with pytest.raises(ValueError, match="'Loud'"):

        @effects.effect(examples=[{}])
        def Loud(on):
            return "null"


def test_an_unknown_tool_is_refused_with_the_choices():
    with pytest.raises(UserError, match="no transition 'x'.*Choose from"):
        transitions.find("x")


def test_each_kind_finds_its_modules_by_itself():
    assert {"fade", "overlay"} <= set(effects.EFFECTS)


def blank(on):
    return f"lutrgb=r=0:g=0:b=0:{enabled_on(effects.covered_frames(on), on.fps)}"


def test_an_effect_that_changes_outside_its_time_fails_the_contract(
    scratch_tools, library
):
    effects.effect(examples=[{}])(blank)
    checks.check_effect_keeps_its_time(effects.find("blank"), {}, library)

    def blank_always(on):
        return "lutrgb=r=0:g=0:b=0"

    effects.effect(examples=[{}])(blank_always)
    with pytest.raises(AssertionError):
        checks.check_effect_keeps_its_time(effects.find("blank_always"), {}, library)


def test_a_transition_that_does_not_start_on_the_first_shot_fails_the_contract(
    scratch_tools, library
):
    @transitions.transition(examples=[{}])
    def ramp(on):
        position = f"T*{checks.FPS}/{LAST}"
        return f"[a][b]blend=all_expr='A*(1-{position})+B*{position}'"

    checks.check_transition_goes_from_one_shot_to_the_next(
        transitions.find("ramp"), {}, library
    )

    @transitions.transition(examples=[{}])
    def average(on):
        return "[a][b]blend=all_mode=average"

    with pytest.raises(AssertionError):
        checks.check_transition_goes_from_one_shot_to_the_next(
            transitions.find("average"), {}, library
        )


def test_a_matte_that_does_not_open_from_black_to_white_fails_the_contract(
    scratch_tools, library
):
    def grey(on, level: float = 1):
        size = f"s={on.width}x{on.height}:r={on.fps}:d={on.frames / on.fps}"
        return (
            f"color=black:{size},format=gray,geq=lum='{255 * level}*N/{on.frames - 1}'"
        )

    mattes.matte(examples=[{}])(grey)
    checks.check_matte_opens_from_black_to_white(mattes.find("grey"), {}, library)
    with pytest.raises(AssertionError):
        checks.check_matte_opens_from_black_to_white(
            mattes.find("grey"), {"level": 0.5}, library
        )


def test_a_new_version_of_a_tool_makes_the_render_stale(scratch_tools):
    @effects.effect(examples=[{}], version=1)
    def calm(on):
        return "null"

    use = effects.Use.model_validate(
        {"effect": "calm", "from": 0, "to": 1, "settings": {}}
    )
    before = effects.used_hashes([use])
    effects.EFFECTS["calm"] = effects.EFFECTS["calm"]._replace(version=2)
    assert effects.used_hashes([use]) != before


def test_an_unknown_name_in_pmag_transitions_lists_the_choices():
    result = CliRunner().invoke(app, ["transitions", "nope"])
    assert result.exit_code != 0 and "no transition or matte 'nope'" in result.output
