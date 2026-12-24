import numpy as np
import pytest
from looks import joined

from pocketmagpie import transitions

SIZE = (90, 160)
FRAMES = 30
BEFORE, NEXT = "color=c=gray", "testsrc2=rate=30"
BEFORE_THE_OPENING = 20
BARE = {"crumple": 0, "rim": 0, "shadow": 0, "rough": 0, "shape": "circle"}


def made(cache, frame=SIZE, frames=FRAMES, **settings) -> np.ndarray:
    return joined(
        cache,
        "paper_layers",
        BEFORE,
        NEXT,
        frame=frame,
        frames=frames,
        **settings,
    )


def shot(cache, source, frame=SIZE) -> np.ndarray:
    return joined(cache, "cut", source, source, frame=frame, frames=FRAMES)


@pytest.mark.parametrize(
    "frame", [SIZE, (160, 90), (120, 120)], ids=["portrait", "landscape", "square"]
)
@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"shape": "star", "pile": "behind", "x": 0, "y": 0, "rough": 1},
        {"shape": "circle", "x": 1, "y": 1, "motion_fps": 0, "rim": 0, "size": 1},
    ],
    ids=["ragged", "star-in-a-corner", "circle-in-a-corner"],
)
def test_it_starts_on_the_shot_before_and_ends_exactly_on_the_next(
    tmp_path, frame, settings
):
    frames = made(tmp_path, frame, **settings)
    assert (frames[0] == shot(tmp_path, BEFORE, frame)[0]).all()
    assert (frames[-1] == shot(tmp_path, NEXT, frame)[-1]).all()


@pytest.mark.parametrize(
    ("pile", "middle", "outside"), [("over", 2, 0), ("behind", 0, 2)]
)
def test_the_colours_lie_in_the_order_of_the_pile(tmp_path, pile, middle, outside):
    colours = ["#ff0000", "#00ff00", "#0000ff"]
    size = 0.3 if pile == "over" else 0.15
    frames = made(
        tmp_path,
        colours=colours,
        pile=pile,
        size=size,
        motion_fps=0,
        fills=False,
        **BARE,
    )
    piled = frames[BEFORE_THE_OPENING]
    x, y = SIZE[0] // 2, round(SIZE[1] * 0.45)
    radius = round(0.27 * SIZE[1])
    assert piled[y, x].argmax() == middle
    assert piled[y - radius, x].argmax() == outside


def test_an_opening_shows_the_next_shot_inside_the_sheets(tmp_path):
    opened = made(tmp_path, colours=["#ff0000"], motion_fps=0, **BARE)[22]
    next_shot = shot(tmp_path, NEXT)[22]
    x, y = SIZE[0] // 2, round(SIZE[1] * 0.45)
    assert (opened[y, x] == next_shot[y, x]).all()
    assert opened[y - round(0.32 * SIZE[1]), x].argmax() == 0


@pytest.mark.parametrize(
    ("pile", "middle"), [("over", 1), ("behind", 0)], ids=["over", "behind"]
)
def test_the_last_sheet_grows_over_the_whole_frame_before_the_opening(
    tmp_path, pile, middle
):
    given = {"colours": ["#ff0000", "#00ff00"], "pile": pile, "size": 0.2}
    filled, left = (
        made(tmp_path, fills=fills, motion_fps=0, **given, **BARE)[BEFORE_THE_OPENING]
        for fills in (True, False)
    )
    corners = [0, 0, -1, -1], [0, -1, 0, -1]
    assert (filled[corners].argmax(axis=-1) == 1).all()
    assert filled[round(0.45 * SIZE[1]), SIZE[0] // 2].argmax() == middle
    assert (left[corners] == shot(tmp_path, BEFORE)[0][corners]).all()


def test_each_later_sheet_is_turned_from_the_one_before(tmp_path):
    given = BARE | {"shape": "star", "pile": "behind", "size": 0.2, "fills": False}
    straight, turned = (
        made(tmp_path, colours=["#ff0000", "#00ff00"], turn=turn, motion_fps=0, **given)
        for turn in (0, 36)
    )
    above_the_point = round(0.45 * SIZE[1]) - round(0.22 * SIZE[1]), SIZE[0] // 2
    assert straight[BEFORE_THE_OPENING][above_the_point].argmax() == 1
    before = shot(tmp_path, BEFORE)[0]
    assert (
        turned[BEFORE_THE_OPENING][above_the_point] == before[above_the_point]
    ).all()


def test_the_paper_moves_in_held_steps(tmp_path):
    held = joined(
        tmp_path, "paper_layers", BEFORE, BEFORE, frames=FRAMES, motion_fps=10
    )
    changes = [
        number
        for number in range(1, FRAMES - 1)
        if (held[number] != held[number - 1]).any()
    ]
    assert changes
    assert all(number % 3 == 0 for number in changes)


def test_a_draft_looks_like_the_final(tmp_path):
    draft = made(tmp_path, shadow=0, rim=0.02)
    final = made(tmp_path, frame=(360, 640), shadow=0, rim=0.02)
    shrunk = final.reshape(FRAMES, SIZE[1], 4, SIZE[0], 4, 3).mean(axis=(2, 4))
    plain = shot(tmp_path, NEXT)
    paper = (np.abs(draft - plain).sum(axis=-1) > 60)[:BEFORE_THE_OPENING]
    assert np.abs(shrunk - draft)[:BEFORE_THE_OPENING][paper].mean() < 10


def test_the_two_shots_overlap():
    assert transitions.needs_overlap("paper_layers")
