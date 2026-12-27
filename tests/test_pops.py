import json

import numpy as np
import pytest
from helpers import fails, pmag, save_fake_cutouts
from test_insets import FPS, STEPS, draft_frames, folder, trip
from test_piece_landings import drawn_size

from pocketmagpie import piece_landings, pops
from pocketmagpie.assemble import load_revision
from pocketmagpie.cutouts import Of
from pocketmagpie.state import UserError

__all__ = ["folder", "trip"]

RED = "c001"
LEVELS_OFF = 4
LEFT, RIGHT = 0.25, 0.75


def two_shots(folder):
    plan = {
        "clips": [
            {"clip": RED, "in": 1, "until": 0.5},
            {"clip": STEPS, "in": 0.5, "until": 1.5},
        ]
    }
    pmag("build", json.dumps(plan))


def is_plain(frames, plain, number, x):
    column, row = int(x * 180), 160
    patch = (slice(row - 4, row + 4), slice(column - 4, column + 4))
    difference = frames[number][patch].astype(int) - plain[number][patch]
    return bool(np.abs(difference).max() <= LEVELS_OFF)


def plain_sides(frames, plain, numbers):
    return [
        (is_plain(frames, plain, n, LEFT), is_plain(frames, plain, n, RIGHT))
        for n in numbers
    ]


def test_steps_name_the_pieces_that_are_on():
    assert pops.steps_of("1 / - / 2 / 1+3 / all", 3) == [
        [1],
        [],
        [2],
        [1, 3],
        [1, 2, 3],
    ]
    assert pops.steps_of(None, 3) == [[1], [2], [3]]


@pytest.mark.parametrize(
    ("steps", "says"),
    [("4", "piece 4, but there are 3"), ("1 / x", "read"), ("- / -", "no piece on")],
)
def test_steps_that_cannot_be_shown_are_refused(steps, says):
    with pytest.raises(UserError, match=f"{says}.*Fix: "):
        pops.steps_of(steps, 3)


def test_a_piece_on_in_steps_in_a_row_stays_on():
    steps = [[1], [1], [], [1]]
    assert pops.runs_of(1, steps, [10, 20, 30, 40, 50]) == [(10, 30), (40, 50)]


def step_frames(every, steps, hits=(), **more):
    wanted = pops.Wanted("", every=every, **more)
    return pops.step_frames(
        wanted,
        steps,
        range(30, 90),
        30,
        lambda: list(hits),
        lambda beat: beat / 2,
    )


def test_steps_start_on_hits_seconds_or_listed_times_and_end_with_the_shot_back():
    assert step_frames("hits", 2, hits=[10, 40, 40, 50, 60, 70]) == [40, 50, 60]
    assert step_frames("0.5", 2) == [30, 45, 60]
    assert step_frames("0.5", 2, start="3b") == [45, 60, 75]
    assert step_frames("1.0,4b,2.5", 2) == [30, 60, 75]


@pytest.mark.parametrize(
    ("every", "steps", "more", "says"),
    [
        ("1", 2, {}, "inside the shot"),
        ("0.5", 2, {"start": "0.5"}, "inside the shot"),
        ("1.5,2.0", 2, {}, "one for each step and one"),
        ("2.0,1.5", 1, {}, "must go up"),
        ("hits", 2, {}, "only 0 song hits"),
        ("0.01", 2, {}, "under one frame"),
        ("1.0,2.0", 1, {"start": "1.2"}, "leave out --start"),
    ],
)
def test_times_that_cannot_work_are_refused(every, steps, more, says):
    with pytest.raises(UserError, match=says) as refusal:
        step_frames(every, steps, **more)
    assert "Fix: " in str(refusal.value)


def test_boxes_get_their_picture_back_go_dark_again_and_the_shot_returns(folder):
    two_shots(folder)
    plain = draft_frames()
    done = pmag(
        "edit",
        "pop",
        2,
        "--pieces",
        "boxes",
        "--box",
        f"{LEFT},0.5,0.4,0.4",
        "--box",
        f"{RIGHT},0.5,0.4,0.4",
        "--steps",
        "1 / - / 2 / all",
        "--every",
        0.2,
        "--rest",
        "dark",
    )

    assert [each["on"] for each in done["steps"]] == [[1], [], [2], [1, 2]]
    assert (done["back"], done["insets"], done["effects"]) == (1.3, [1], [1])
    frames = draft_frames()
    assert plain_sides(frames, plain, (18, 24, 30, 36, 41)) == [
        (True, False),
        (False, False),
        (False, True),
        (True, True),
        (True, True),
    ]
    assert not is_plain(frames, plain, 36, 0.5)
    assert is_plain(frames, plain, 41, 0.5)
    assert frames[24, 160, 45].mean() < plain[24, 160, 45].mean() - 30

    [video] = pmag("render", "--draft")["files"]
    found = piece_landings.measure(
        folder, load_revision(folder), folder.root / video, drawn_size(), FPS, 2
    )
    assert [each.at for each in found.landings] == [0.5, 0.9, 1.1, 1.3]
    assert [each.seen for each in found.landings] == [None, True, True, True]
    assert found.arrivals == []


def square_at(column):
    matte = np.zeros((240, 320), np.uint8)
    matte[60:180, column : column + 30] = 255
    return lambda number: matte


def test_an_object_goes_on_off_and_on_again_from_one_cut_out(folder):
    two_shots(folder)
    plain = draft_frames()
    pop = ["edit", "pop", 2, "--pieces", "objects", "--every", 0.2, "--rest", "black"]
    pop += ["--at", "0.39,0.5", "--at", "0.61,0.5", "--steps", "1 / - / 1 / 2"]
    pmag(*pop)

    refusal = fails("render", "--draft")
    assert refusal.count("pmag cutouts") == 2

    for point, column, start in (((0.39, 0.5), 110, 0.5), ((0.61, 0.5), 180, 1.1)):
        save_fake_cutouts(
            folder,
            STEPS,
            start,
            1.3,
            Of("things"),
            point,
            (240, 320),
            square_at(column),
        )
    frames = draft_frames()

    assert plain_sides(frames, plain, (18, 24, 30, 36, 41)) == [
        (True, False),
        (False, False),
        (True, False),
        (False, True),
        (True, True),
    ]


def test_a_second_pop_is_refused_until_it_replaces_the_first(folder):
    two_shots(folder)
    pop = ["edit", "pop", 2, "--pieces", "strips:3", "--every", 0.2]
    pmag(*pop)
    assert "--replace" in fails(*pop)
    again = pmag(*pop, "--replace", "--rest", "#c8102e")
    assert (again["insets"], again["effects"]) == ([1], [1])
    assert again["replaced"] == [{"inset": 1, "clip": STEPS}]
    cut = load_revision(folder)
    assert (len(cut.insets), [each.effect for each in cut.effects]) == (1, ["flat"])


def test_a_pop_on_the_first_shot_can_be_replaced(folder):
    two_shots(folder)
    pop = ["edit", "pop", 1, "--pieces", "rows:2", "--every", 0.1]
    pmag(*pop)

    again = pmag(*pop, "--replace")

    assert [each["clip"] for each in again["replaced"]] == [RED]
    assert len(load_revision(folder).effects) == 1
    assert [each.made_by for each in load_revision(folder).insets] == ["pop"]


def test_a_hand_made_window_on_its_own_shot_is_no_pop(folder):
    halves = [{"x": 0.5, "y": 0.5, "width": 0.5, "height": 1, "lands": 0.6}]
    clone = {
        "clip": STEPS,
        "in": 2,
        "from": 0.5,
        "to": 1,
        "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1},
        "window": True,
        "matte": {"matte": "boxes", "settings": {"boxes": halves}},
    }
    plan = {
        "clips": [
            {"clip": RED, "in": 1, "until": 0.5},
            {"clip": STEPS, "in": 0.5, "until": 1.5},
        ],
        "insets": [clone],
    }
    pmag("build", json.dumps(plan))

    assert [each["at"] for each in pmag("landings")["landings"]] == [0.6]
    done = pmag("edit", "pop", 2, "--pieces", "rows:2", "--every", 0.1)

    assert (done["replaced"], done["insets"]) == ([], [2])


def test_a_dry_run_rounds_objects_to_cells_that_go_at_once(folder):
    two_shots(folder)
    before = load_revision(folder).revision
    done = pmag(
        "edit",
        "pop",
        2,
        "--pieces",
        "objects",
        "--at",
        "0.5,0.5",
        "--cells",
        "9x16",
        "--every",
        0.2,
        "--dry-run",
    )
    inset, dulling = done["added"]
    assert inset["matte"]["cells"] == {"columns": 9, "rows": 16, "hold": 0}
    assert (inset["from"], inset["to"], inset["in"]) == (0.5, 0.7, 0.5)
    assert dulling["settings"] == {
        "saturation": -0.6,
        "contrast": -0.4,
        "under_insets": True,
    }
    assert load_revision(folder).revision == before


@pytest.mark.parametrize(
    ("number", "options", "says"),
    [
        (3, ["--pieces", "rows:2"], "There is no shot 3"),
        (2, ["--pieces", "objects", *["--at", "0.5,0.5"] * 49], "At most 48 objects"),
        (
            2,
            ["--pieces", "grid:16x16", "--steps", "all / - / all", "--every", "0.1"],
            "At most 256 times that boxes go on",
        ),
        (2, ["--pieces", "rows:2", "--every", "0.6"], "inside the shot"),
    ],
)
def test_a_pop_that_cannot_be_made_is_refused(folder, number, options, says):
    two_shots(folder)
    refusal = fails("edit", "pop", number, *options)
    assert says in refusal
    assert "Fix: " in refusal


def test_a_shot_with_a_keyed_speed_is_refused(folder):
    speed = [{"at": 0, "value": 1}, {"at": 0.4, "value": 2}]
    pmag(
        "build",
        json.dumps({"clips": [{"clip": STEPS, "in": 0.5, "until": 1, "speed": speed}]}),
    )
    assert "keyed speed" in fails("edit", "pop", 1, "--pieces", "rows:2")


@pytest.mark.parametrize(
    ("settings", "says"),
    [
        ({"pieces": [{"at": [0.5, 0.5], "lands": 0.3, "until": 0.2}]}, "after lands"),
        (
            {
                "pieces": [{"at": [0.5, 0.5], "lands": 0, "until": 0.3}],
                "ahead": "left",
            },
            "leave out until",
        ),
    ],
)
def test_an_until_that_cannot_work_is_refused(folder, settings, says):
    inset = {
        "clip": STEPS,
        "in": 0.5,
        "from": 0,
        "to": 0.5,
        "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1},
        "window": True,
        "matte": {"matte": "subject", "settings": settings},
    }
    plan = {"clips": [{"clip": RED, "in": 1, "until": 0.5}], "insets": [inset]}
    assert says in fails("build", json.dumps(plan))
