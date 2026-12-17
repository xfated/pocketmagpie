import pytest

from contracts import checks
from pocketmagpie import moves

NAMES = list(moves.MOVES)
EXAMPLES = [(name, n) for name in NAMES for n in range(len(moves.MOVES[name].examples))]
PLAIN = moves.Pose(zoom=1, x=0.5, y=0.5, angle=0)


def use(name: str, settings: dict) -> moves.Use:
    return moves.Use(move=name, settings=moves.check(name, settings))


def drawn(uses: list[moves.Use]):
    size, stage = moves.stage(
        uses, (checks.EDGE, checks.EDGE), [checks.EDGE] * 2, checks.FPS, 0
    )
    return checks.decode([*checks.source("a"), "-vf", f"format=gbrp,{stage}"]), size


@pytest.mark.parametrize("name", NAMES)
def test_a_move_is_listed_and_described(name):
    checks.check_listed_and_described("moves", "moves", moves.MOVES, name)


@pytest.mark.parametrize("name", NAMES)
def test_the_examples_of_a_move_are_valid_and_the_same_after_saving(name):
    checks.check_examples_are_valid_and_stable(moves.MOVES[name])


@pytest.mark.parametrize(("name", "number"), EXAMPLES)
def test_a_move_keeps_the_size_and_the_frame_count(name, number):
    tool = moves.MOVES[name]
    frames, size = drawn([use(name, tool.examples[number])])
    assert frames.shape[:3] == (checks.CLIP_FRAMES, checks.EDGE, checks.EDGE)
    assert size[0] <= checks.EDGE


@pytest.mark.parametrize("name", NAMES)
def test_a_move_without_settings_gives_the_plain_picture(name):
    tool = moves.MOVES[name]
    on = moves.Canvas(checks.EDGE, checks.EDGE, checks.FPS, 0, checks.CLIP_FRAMES)
    view = tool.make(on, **dict(tool.settings.model_validate({})))
    assert view.pose_on_frame(7) == PLAIN
    plain, _ = drawn([use(name, {})])
    assert (
        abs(plain - checks.decode([*checks.source("a"), "-vf", "format=gbrp"])).max()
        <= 2
    )


@pytest.mark.parametrize("name", NAMES)
def test_a_key_lands_on_its_frame(name):
    tool = moves.MOVES[name]
    on = moves.Canvas(checks.EDGE, checks.EDGE, checks.FPS, 0, checks.CLIP_FRAMES)
    for setting, (low, high) in checks.keyed_numbers(tool).items():
        value = low + 0.75 * (high - low)
        keys = [
            {"at": 0, "value": low + 0.25 * (high - low)},
            {"at": 10 / checks.FPS, "value": value},
        ]
        view = tool.make(on, **dict(tool.settings.model_validate({setting: keys})))
        constant = tool.make(on, **dict(tool.settings.model_validate({setting: value})))
        moved = view.pose_on_frame(10)
        assert moved == pytest.approx(constant.pose_on_frame(10))
        assert view.pose_on_frame(9) != moved
