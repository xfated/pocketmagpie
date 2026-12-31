import pytest

from pocketmagpie import maps
from pocketmagpie.effects import EFFECTS
from scripts.effect_speed import (
    MAY_GO_UNMEASURED,
    Cost,
    Sample,
    _moved,
    samples_for,
    too_heavy,
)

PLAIN = Cost(processor_seconds=10, memory_gb=1)


def test_an_effect_over_three_times_the_work_of_a_plain_clip_is_too_heavy():
    assert not too_heavy(Sample("grid"), Cost(30, 1), PLAIN)
    [found] = too_heavy(Sample("grid"), Cost(31, 1), PLAIN)
    assert found.startswith("3.1 times the work")


def test_an_effect_that_needs_much_more_memory_is_too_heavy():
    [found] = too_heavy(Sample("grid"), Cost(10, 3.6), PLAIN)
    assert found.startswith("3.6 times the memory")


def test_an_example_with_a_reason_has_a_higher_limit_of_its_own():
    assert not too_heavy(Sample("step", 3), Cost(80, 1), PLAIN)
    assert too_heavy(Sample("step", 0), Cost(80, 1), PLAIN)


def test_every_example_of_a_changed_effect_is_measured():
    changed = ["pocketmagpie/effects/grid.py", "README.md"]
    usual = [Sample("grid", number) for number in range(3)]
    assert samples_for(changed) == [*usual, Sample("grid", moving=True)]


def test_a_change_to_shared_code_measures_every_effect_once():
    wanted = samples_for(
        ["pocketmagpie/layers/radial.py", "pocketmagpie/effects/grid.py"]
    )
    assert wanted.count(Sample("grid", 2)) == 1
    assert Sample("flare") in wanted
    assert Sample("flare", 1) not in wanted


def test_a_change_elsewhere_measures_nothing():
    assert (
        samples_for(["pocketmagpie/effects_fit.py", "tests/effects/test_grid.py"]) == []
    )


def test_every_setting_that_can_move_does_and_the_others_stay():
    settings = _moved(EFFECTS["vignette"], {"amount": 0.6})
    assert set(settings) == {"amount", "x", "y", "size", "softness", "colour"}
    assert [key["value"] for key in settings["amount"]] == pytest.approx([0.6, 0.45])
    assert [key["value"] for key in settings["colour"]] == ["#ff0000", "#0000ff"]


def test_the_moved_settings_are_valid():
    with maps.made_up_land():
        for name in EFFECTS.keys() - MAY_GO_UNMEASURED:
            tool = EFFECTS[name]
            tool.settings.model_validate(_moved(tool, tool.examples[0]))
