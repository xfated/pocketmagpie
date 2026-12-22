import numpy as np
import pytest
from looks import look_frames

from pocketmagpie import effects

EDGE = 64
MIDDLE = EDGE // 2
GREY = 128
FACE = (32, 64, 192)
RIM = (255, 0, 0)
PLAIN = {"colour": "#2040c0", "grain": 0, "shadow": 0, "rim": 0}
TORN = {"colour": "#2040c0", "grain": 0, "shadow": 0, "rim": 0.04}
RED_RIM = TORN | {"rim_colour": "#ff0000"}
# The core's shading stays with the sheet, so it may differ where the edge has moved to.
CORE_SHADING_LEVELS = 30


@pytest.fixture
def frames(tmp_path):
    def drawn(
        count: int = 1, edge: int = EDGE, frame_height: int | None = None, **settings
    ) -> np.ndarray:
        return look_frames(
            "paper",
            edge,
            frames=count,
            frame_height=frame_height,
            cache=tmp_path,
            **settings,
        )

    return drawn


def close_to(frame: np.ndarray, colour, within: int = 2) -> np.ndarray:
    return (np.abs(frame - colour) <= within).all(axis=-1)


def reddish(frame: np.ndarray) -> np.ndarray:
    red, green, blue = (frame[..., channel] for channel in range(3))
    return (red > green + 60) & (red > blue + 60)


def test_straight_sides_are_exact(frames):
    [frame] = frames(torn=[], width=0.5, height=0.25, **PLAIN | {"rim": 0.04})
    sheet = np.zeros((EDGE, EDGE), bool)
    sheet[24:40, 16:48] = True
    assert close_to(frame, FACE)[sheet].all()
    assert close_to(frame, GREY)[~sheet].all()


@pytest.mark.parametrize(
    ("side", "columns", "rows"),
    [("left", (0, 32), (0, 64)), ("top", (0, 64), (0, 32))],
)
def test_the_rim_lies_only_along_torn_sides(frames, side, columns, rows):
    [frame] = frames(torn=[side], width=0.6, height=0.6, **RED_RIM)
    found_rows, found_columns = np.nonzero(reddish(frame))
    assert len(found_rows) > 10
    near = np.zeros((EDGE, EDGE), bool)
    near[slice(*rows), slice(*columns)] = True
    assert near[found_rows, found_columns].all()


def test_a_hole_shows_the_shot_untouched(frames):
    [frame] = frames(width=0.9, height=0.9, hole={"width": 0.6, "height": 0.6}, **TORN)
    assert close_to(frame[24:40, 24:40], GREY, within=0).all()
    assert close_to(frame[MIDDLE, 8], FACE)


def test_a_shadow_falls_under_the_sheet_and_inside_the_hole(frames):
    settings = TORN | {"shadow": 1, "shadow_size": 0.06, "torn": []}
    [frame] = frames(
        width=0.6, height=0.6, hole={"width": 0.6, "height": 0.6}, **settings
    )
    below, inside = frame[53, MIDDLE], frame[22, MIDDLE]
    assert below[0] < GREY - 8 and inside[0] < GREY - 8


def test_the_same_seed_tears_the_same_edge(tmp_path, frames):
    settings = {"width": 0.6, "height": 0.6, "rough": 1} | TORN
    first = frames(seed=3, **settings)
    for path in tmp_path.iterdir():
        path.unlink()
    assert (frames(seed=3, **settings) == first).all()
    assert (frames(seed=4, **settings) != first).any()


def test_the_edge_does_not_change_while_the_sheet_moves(frames):
    step = 3
    moving = [{"at": 0, "value": 0.375}, {"at": 4 / 30, "value": 0.375 + 4 * step / 64}]
    drawn = frames(5, x=moving, width=0.4, height=0.5, rough=1, **TORN)
    for number in range(1, 5):
        shifted = np.roll(drawn[0], number * step, axis=1)
        assert np.abs(drawn[number] - shifted).max() <= 2


def test_a_keyed_width_uncovers_more_of_the_same_edge(frames):
    growing = [{"at": 0, "value": 0.3}, {"at": 4 / 30, "value": 0.7}]
    drawn = frames(5, edge=128, width=growing, height=0.4, rough=1, **TORN)
    middle_of_the_top = np.s_[20:52, 58:70]
    assert (drawn[0][middle_of_the_top] == drawn[-1][middle_of_the_top]).all()
    assert (drawn[0] != drawn[-1]).any()


@pytest.mark.parametrize(
    ("hole", "moved_each_frame", "around_the_edge"),
    [
        (None, 5, np.arange(-30, 30)),
        ({"width": 0.6, "height": 0.6}, 3, np.arange(-10, 30)),
    ],
    ids=["outer edge", "hole"],
)
def test_a_torn_edge_keeps_its_shape_while_the_width_is_keyed(
    frames, hole, moved_each_frame, around_the_edge
):
    edge, step = 512, 5
    growing = [
        {"at": 0, "value": 0.5},
        {"at": 4 / 30, "value": 0.5 + 4 * 2 * step / edge},
    ]
    drawn = frames(
        5,
        edge=edge,
        width=growing,
        height=0.6,
        rough=1,
        detail=1,
        hole=hole,
        **RED_RIM | {"rim": 0.02},
    )
    left_side = 256 - 128 * (1 if hole is None else 0.6)
    band = round(left_side) + around_the_edge
    rows = slice(220, 290)
    for number in range(1, 5):
        moved = drawn[number][rows, band - number * moved_each_frame]
        assert np.abs(moved - drawn[0][rows, band]).max() <= CORE_SHADING_LEVELS


def test_a_draft_has_the_look_of_the_final(frames):
    settings = {"width": 0.4, "height": 0.3, "rough": 1, "rim": 0.02}
    [draft] = frames(edge=270, frame_height=480, **settings)
    [final] = frames(edge=1080, frame_height=1920, **settings)
    shrunk = final.reshape(480, 4, 270, 4, 3).mean(axis=(1, 3))
    assert np.abs(shrunk - draft).mean() < 1.5


def test_no_settings_draw_a_sheet_and_save_as_they_are_read(frames):
    saved = effects.check("paper", {})
    assert effects.check("paper", saved) == saved
    [frame] = frames()
    assert close_to(frame[MIDDLE, MIDDLE], (244, 239, 228), within=20)


def test_a_sheet_of_no_size_leaves_the_shot(frames):
    [frame] = frames(width=0)
    assert close_to(frame, GREY, within=0).all()
