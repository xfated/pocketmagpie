from pathlib import Path

import pytest
from pydantic import ValidationError

from contracts import checks
from contracts.checks import WINDOW_FRAMES, decode, window_of
from pocketmagpie import mattes
from pocketmagpie.mattes.base import progress
from pocketmagpie.transitions.base import Window

NAMES = list(mattes.MATTES)
NEEDS_AN_INSET = {"subject"}
NOT_OPENING = {"text"} | NEEDS_AN_INSET
EXAMPLES = [
    (name, n)
    for name in NAMES
    if name not in NOT_OPENING
    for n in range(len(mattes.MATTES[name].examples))
]


@pytest.mark.parametrize("name", NAMES)
def test_a_matte_is_listed_and_described(name):
    checks.check_listed_and_described("transitions", "mattes", mattes.MATTES, name)


@pytest.mark.parametrize("name", NAMES)
def test_the_examples_of_a_matte_are_valid_and_the_same_after_saving(name, drawn):
    checks.check_examples_are_valid_and_stable(mattes.MATTES[name])


@pytest.mark.parametrize(("name", "number"), EXAMPLES)
def test_a_matte_opens_from_black_to_white(name, number, library):
    tool = mattes.MATTES[name]
    checks.check_matte_opens_from_black_to_white(tool, tool.examples[number], library)


def drawn(name, cache, **settings):
    tool = mattes.MATTES[name]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    return decode(["-filter_complex", graph])[..., 0].astype(float)


def white_share(frames):
    return (frames > 127).mean(axis=(1, 2))


@pytest.mark.parametrize("name", [each for each in NAMES if each not in NEEDS_AN_INSET])
def test_closing_a_matte_runs_its_opening_backwards(name, library):
    example = mattes.MATTES[name].examples[0]
    opening = drawn(name, library, **example)
    closing = drawn(name, library, **example, way="close")
    assert abs(closing - opening[::-1]).max() <= checks.ROUNDING


def test_an_eased_circle_is_smaller_half_way_with_cubic_in(library):
    middle = WINDOW_FRAMES // 2
    slow = drawn("shape", library, ease="cubic-in")
    linear = drawn("shape", library)
    assert white_share(slow)[middle] < white_share(linear)[middle]


@pytest.mark.parametrize(("setting", "frame"), [({"to": 0.5}, -1), ({"from": 0.5}, 0)])
def test_a_wipe_stops_part_way_and_starts_part_way(setting, frame, library):
    share = white_share(drawn("wipe", library, **setting))
    assert share[frame] == pytest.approx(0.5, abs=0.05)


def grey_share(frame):
    return ((frame > 5) & (frame < 250)).mean()


@pytest.mark.parametrize(("setting", "frame"), [("to", -1), ("from", 0)])
def test_tiles_stopped_part_way_leave_tiles_black_or_white(setting, frame, library):
    for example in mattes.MATTES["tiles"].examples:
        frames = drawn("tiles", library, **example, **{setting: 0.5})
        assert grey_share(frames[frame]) == 0


def test_default_timing_leaves_the_progress_expression_as_it_was():
    on = Window(64, 64, 30, 12, Path("."))
    assert progress(on) == "N/11"
    assert progress(on._replace(frames=1)) == "1"


def test_a_matte_that_starts_after_it_stops_is_refused():
    with pytest.raises(ValidationError, match="less than"):
        mattes.MATTES["wipe"].settings.model_validate({"from": 0.6, "to": 0.4})
