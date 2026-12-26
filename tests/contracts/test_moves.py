import pytest

from contracts import checks
from pocketmagpie import moves

NAMES = list(moves.MOVES)
EXAMPLES = [(name, n) for name in NAMES for n in range(len(moves.MOVES[name].examples))]
PLAIN = moves.Pose(zoom=1, x=0.5, y=0.5, angle=0)
PLAIN_WHERE_NOT_BY_DEFAULT = {"lean": {"pull": 0}}
# A lean holds its spot inside the picture, so only a deep one shows every spot as keyed.
SHOWS_EVERY_KEY = {"lean": {"zoom": 8}}


def use(name: str, settings: dict) -> moves.Use:
    return moves.Use(move=name, settings=moves.check(name, settings))


@pytest.mark.parametrize("name", NAMES)
def test_a_move_is_listed_and_described(name):
    checks.check_listed_and_described("moves", "moves", moves.MOVES, name)


@pytest.mark.parametrize("name", NAMES)
def test_the_examples_of_a_move_are_valid_and_the_same_after_saving(name):
    checks.check_examples_are_valid_and_stable(moves.MOVES[name])


@pytest.mark.parametrize(("name", "number"), EXAMPLES)
def test_a_move_keeps_the_size_and_the_frame_count(name, number):
    tool = moves.MOVES[name]
    frames, size = checks.drawn([use(name, tool.examples[number])])
    assert frames.shape[:3] == (checks.CLIP_FRAMES, checks.EDGE, checks.EDGE)
    assert size[0] <= checks.EDGE


@pytest.mark.parametrize("name", NAMES)
def test_a_move_at_rest_gives_the_plain_picture(name):
    at_rest = PLAIN_WHERE_NOT_BY_DEFAULT.get(name, {})
    tool = moves.MOVES[name]
    on = moves.Canvas(checks.EDGE, checks.EDGE, checks.FPS, 0, checks.CLIP_FRAMES)
    view = tool.make(on, **dict(tool.settings.model_validate(at_rest)))
    assert view.pose_on_frame(7) == PLAIN
    plain, _ = checks.drawn([use(name, at_rest)])
    assert (
        abs(plain - checks.decode([*checks.source("a"), "-vf", "format=gbrp"])).max()
        <= 2
    )


@pytest.mark.parametrize("name", NAMES)
def test_a_key_lands_on_its_frame(name):
    tool = moves.MOVES[name]
    on = moves.Canvas(checks.EDGE, checks.EDGE, checks.FPS, 0, checks.CLIP_FRAMES)

    def make(settings: dict) -> moves.base.View:
        settings = SHOWS_EVERY_KEY.get(name, {}) | settings
        return tool.make(on, **dict(tool.settings.model_validate(settings)))

    for setting, (low, high) in checks.keyed_numbers(tool).items():
        value = low + 0.75 * (high - low)
        keys = [
            {"at": 0, "value": low + 0.25 * (high - low)},
            {"at": 10 / checks.FPS, "value": value},
        ]
        keyed = make({setting: keys})
        constant = make({setting: value})
        assert keyed.pose_on_frame(10) == pytest.approx(constant.pose_on_frame(10))
        assert keyed.pose_on_frame(9) != pytest.approx(constant.pose_on_frame(9))
        assert keyed.pose_on_frame(9) != keyed.pose_on_frame(10)
