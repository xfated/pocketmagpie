import json
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import a_video_file, ffmpeg, frames_in, pmag, prepare_two_shots
from typer.testing import CliRunner

from pocketmagpie import collage, render, tools
from pocketmagpie.cli import app
from pocketmagpie.machine_budget import MachineBudget, budget_in_use
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.tools import run_tool

COLOURS = {"a_red": "red", "b_blue": "blue", "c_green": "green"}
RED, BLUE, GREEN = "c001", "c002", "c003"
FPS = 30
LONG_EDGE = 320


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        for name, colour in COLOURS.items():
            ffmpeg(
                *("-f", "lavfi", "-i", f"color=c={colour}:s=320x240:r={FPS}:d=3"),
                *("-pix_fmt", "yuv420p", made / f"{name}.mp4"),
            )
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": LONG_EDGE}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            prepare_two_shots(made)

    return shared_template("collage", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def edit(*collages):
    return json.dumps(
        {
            "clips": [
                {"clip": RED, "in": 1, "until": 0.5},
                {"clip": BLUE, "in": 0.5, "until": 1.1},
            ],
            "collages": list(collages),
        }
    )


def grid(cells, **more):
    return {"from": 0, "to": 1, "columns": 2, "rows": 2, **more, "cells": cells}


def cell(clip, **more):
    return {"clip": clip, "in": 0, **more}


def refused(text):
    result = CliRunner().invoke(app, ["build", text, "--json"])
    assert result.exit_code != 0
    return result.stderr


def test_build_reports_each_cell_its_place_landing_and_box(folder):
    built = pmag(
        "build",
        edit(grid([cell(RED), cell(BLUE), cell(GREEN)], spacing=0.2, gap=0)),
    )
    assert built["collages"] == 1
    places = [(each["column"], each["row"], each["lands"]) for each in built["cells"]]
    assert places == [(1, 1, 0), (2, 1, 0.2), (1, 2, 0.4)]
    [box] = built["cells"][3 - 1]["boxes"].values()
    assert box == pytest.approx({"x": 0.25, "y": 0.75, "width": 0.5, "height": 0.5})


def test_cells_land_together_in_groups_and_a_given_time_wins(folder):
    cells = [cell(RED), cell(BLUE), cell(GREEN, lands=0.9)]
    built = pmag("build", edit(grid(cells, together=2, spacing=0.3)))
    assert [each["lands"] for each in built["cells"]] == [0, 0, 0.9]


def test_a_cell_can_name_its_place_and_span_columns(folder):
    cells = [cell(RED, column=1, row=2, across=2), cell(BLUE)]
    built = pmag("build", edit(grid(cells, gap=0)))
    first, second = built["cells"]
    assert (second["column"], second["row"]) == (1, 1)
    [box] = first["boxes"].values()
    assert box["width"] == pytest.approx(1)


@pytest.mark.parametrize(
    ("collage", "says"),
    [
        (grid([cell(RED, column=1, row=1), cell(BLUE, column=1, row=1)]), "both cover"),
        (grid([cell(RED, column=2, row=1, across=2)]), "outside"),
        (grid([cell(RED)] * 5), "no free place"),
        (grid([cell(RED, lands=1.5)]), "outside the collage"),
        (grid([cell("c009")]), "isn't one of"),
        (grid([cell(RED, column=2)]), "both column and row"),
        (grid([cell(RED)], area={"x": 0.1, "width": 1}), "outside the frame"),
        (grid([cell(RED)], columns=24, rows=1, gap=0.2), "no room for the cells"),
    ],
)
def test_a_collage_that_cant_be_made_is_refused_with_why(folder, collage, says):
    assert says in refused(edit(collage))


def test_the_printed_edit_builds_the_same_revision(folder):
    first = pmag("build", edit(grid([cell(RED), cell(BLUE)], order="random", seed=3)))
    printed = CliRunner().invoke(app, ["build"]).stdout
    again = pmag("build", printed)
    assert again["revision"] == first["revision"]


def draft_frames():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, LONG_EDGE, 180, 3).astype(int)


def colour_at(frames, number, x, y):
    height, width = frames.shape[1:3]
    pixel = frames[number, int(y * height), int(x * width)]
    names = {
        "red": (255, 0, 0),
        "green": (0, 128, 0),
        "blue": (0, 0, 255),
        "black": (0, 0, 0),
    }
    return min(names, key=lambda name: np.abs(pixel - names[name]).sum())


def test_each_cell_shows_its_clip_from_the_frame_it_lands_on(folder):
    cells = [cell(GREEN, column=2, row=1, lands=0.5), cell(BLUE, column=1, row=2)]
    pmag("build", edit(grid(cells, gap=0.1)))
    frames = draft_frames()
    assert colour_at(frames, 14, 0.75, 0.25) == "black"
    assert colour_at(frames, 15, 0.75, 0.25) == "green"
    assert colour_at(frames, 1, 0.25, 0.75) == "blue"
    assert colour_at(frames, 15, 0.5, 0.25) == "black"


def test_without_a_background_the_shot_shows_around_the_cells(folder):
    pmag("build", edit(grid([cell(GREEN, column=2, row=2)], background=None)))
    frames = draft_frames()
    assert colour_at(frames, 5, 0.25, 0.25) == "red"
    assert colour_at(frames, 5, 0.75, 0.75) == "green"


def test_cells_stay_inside_the_area_when_the_gaps_are_wider_than_the_frame_allows():
    made = collage.Collage.model_validate(
        {"from": 0, "to": 1, "columns": 24, "rows": 1, "gap": 0.0425, "cells": []}
    )
    end = collage.Cell(
        shot=RED, file="f", **{"in": 0}, out=1, column=24, row=1, lands=0
    )
    box = collage.cell_pixels(made, end, (720, 1280))
    assert box.left + box.width <= 720


@pytest.mark.parametrize(
    ("proxy", "used"),
    [
        (
            collage.Proxy(
                width_share=0.5, height_share=0.5, every_frame=True, hdr=False
            ),
            True,
        ),
        (
            collage.Proxy(
                width_share=0.2, height_share=0.5, every_frame=True, hdr=False
            ),
            False,
        ),
        (
            collage.Proxy(
                width_share=0.5, height_share=0.2, every_frame=True, hdr=False
            ),
            False,
        ),
        (
            collage.Proxy(
                width_share=0.5, height_share=0.5, every_frame=True, hdr=True
            ),
            False,
        ),
        (
            collage.Proxy(
                width_share=0.5, height_share=0.5, every_frame=False, hdr=False
            ),
            False,
        ),
    ],
)
def test_a_final_reads_the_proxy_only_without_losing_pixels_frames_or_hdr(proxy, used):
    cell = collage.Pixels(left=0, top=0, width=360, height=640)
    framed_part = (1080, 1920)
    assert collage.from_proxy(framed_part, proxy, cell) is used


def test_a_cell_that_fits_shows_the_colour_behind_it(folder):
    fitted = {"reels_vertical": {"mode": "fit", "behind": "#0000ff"}}
    cells = [cell(GREEN, column=2, row=1, crops=fitted)]
    pmag("build", edit(grid(cells, gap=0.1)))
    frames = draft_frames()
    assert colour_at(frames, 15, 0.75, 0.25) == "green"
    assert colour_at(frames, 15, 0.75, 0.02) == "blue"


def test_a_cell_swapped_by_a_second_collage_changes_with_nothing_else_moving(folder):
    first = grid(
        [cell(RED, lands=0), cell(BLUE, lands=0), cell(GREEN, lands=0)],
        **{"from": 0, "to": 0.5, "gap": 0.1},
    )
    second = grid(
        [
            cell(GREEN, lands=0.5),
            cell(BLUE, lands=0.5, **{"in": 0.5}),
            cell(GREEN, lands=0.5, **{"in": 0.5}),
        ],
        **{"from": 0.5, "to": 1, "gap": 0.1},
    )
    pmag("build", edit(first, second))
    frames = draft_frames()
    seen = [
        [colour_at(frames, number, x, 0.25) for x in (0.25, 0.75)]
        for number in (14, 15, 16)
    ]
    assert seen == [["red", "blue"], ["green", "blue"], ["green", "blue"]]


FRAME = (300, 200)


def whole(**more):
    return collage.Collage.model_validate(
        {"from": 0, "to": 1, "columns": 3, "rows": 2, "cells": [], **more}
    )


def placed(column, row, **more):
    return collage.Cell(
        shot=RED, file="f", out=1, lands=0, column=column, row=row, **{"in": 0}, **more
    )


@pytest.mark.parametrize(
    ("gap", "each", "box"),
    [
        (0.02, placed(1, 1), (0, 0, 96, 97)),
        (0.02, placed(3, 2), (204, 103, 96, 97)),
        (0.02, placed(1, 1, across=2), (0, 0, 198, 97)),
        (0.02, placed(2, 1, down=2), (102, 0, 96, 200)),
        (0.02, placed(1, 1, across=3, down=2), (0, 0, 300, 200)),
        (0, placed(1, 1), (0, 0, 100, 100)),
        (0, placed(2, 1), (100, 0, 100, 100)),
        (0, placed(3, 1), (200, 0, 100, 100)),
    ],
)
def test_a_cell_covers_its_columns_and_rows_with_a_gap_between_neighbours(
    gap, each, box
):
    assert collage.cell_pixels(whole(gap=gap), each, FRAME) == box


def test_cells_fill_only_the_area():
    area = {"x": 0.5, "y": 0.6, "width": 0.8, "height": 0.8}
    shown = whole(gap=0, area=area)
    assert collage.area_pixels(shown, FRAME) == (30, 40, 240, 160)
    assert collage.cell_pixels(shown, placed(3, 2), FRAME) == (190, 120, 80, 80)


def test_gaps_are_narrowed_until_every_cell_keeps_a_pixel():
    shown = whole(gap=0.5, columns=3, rows=1)
    boxes = [collage.cell_pixels(shown, placed(n, 1), (10, 10)) for n in (1, 2, 3)]
    assert [(box.left, box.left + box.width) for box in boxes] == [
        (0, 1),
        (4, 6),
        (9, 10),
    ]


def test_a_cell_alone_in_an_area_starts_where_the_area_does():
    area = {"x": 0.65, "y": 0.5, "width": 0.7, "height": 1}
    shown = whole(gap=0, columns=1, rows=1, area=area)
    assert collage.cell_pixels(shown, placed(1, 1), (10, 10)) == (3, 0, 7, 10)


def test_a_box_is_told_as_shares_of_the_frame():
    box = collage.Pixels(30, 40, 240, 160)
    assert box.share_of(FRAME) == {"x": 0.5, "y": 0.6, "width": 0.8, "height": 0.8}


def test_a_cell_share_is_measured_on_the_shape_of_the_format():
    shown = whole(gap=0, columns=2, rows=2)
    assert collage.cell_share(shown, placed(2, 2), (9, 16)) == {
        "x": 0.75,
        "y": 0.75,
        "width": 0.5,
        "height": 0.5,
    }


@pytest.mark.parametrize(
    ("shape", "width_share"),
    [((9, 16), round(8036 / 56250, 6)), ((16, 9), round(14286 / 100000, 6))],
)
def test_a_cell_share_is_rounded_on_a_frame_whose_long_edge_is_a_hundred_thousand(
    shape, width_share
):
    shown = whole(gap=0, columns=7, rows=1)
    share = collage.cell_share(shown, placed(1, 1), shape)
    assert share["width"] == width_share


@pytest.mark.parametrize(("size", "even"), [((5, 7), (6, 8)), ((6, 8), (6, 8))])
def test_a_cell_is_made_in_even_pixels(size, even):
    assert collage.even_size(collage.Pixels(0, 0, *size)) == even


@pytest.mark.parametrize(
    ("columns", "rows", "gap", "area", "shape", "room"),
    [
        (3, 1, 0.25, 0.5, (1, 1), False),
        (3, 1, 0.2499, 0.5, (1, 1), True),
        (1, 2, 0.25, 0.5, (2, 1), False),
        (1, 2, 0.2499, 0.5, (2, 1), True),
        (1, 2, 0.25, 0.5, (1, 2), True),
        (1, 1, 0.2, 1, (1, 1), True),
    ],
)
def test_gaps_leave_room_only_while_the_cells_stay_inside_the_area(
    columns, rows, gap, area, shape, room
):
    shown = whole(
        columns=columns,
        rows=rows,
        gap=gap,
        area={"x": 0.5, "y": 0.5, "width": area, "height": area},
    )
    assert collage.gaps_leave_room(shown, shape) is room


def a_file(number):
    return a_video_file(id=f"f{number}", clip=f"c{number}")


def footage(reel_seconds=10):
    files = {f"c{n}": a_file(n) for n in range(1, 7)}
    return collage.Footage(
        files, {f"f{n}": 100.0 for n in range(1, 7)}, 30, reel_seconds
    )


def gathered(cells=None, reel_seconds=10, **more):
    cells = cells or [{"clip": f"c{n}", "in": 0} for n in range(1, 7)]
    given = collage.Gathered.model_validate(
        {"from": 1, "to": 4, "columns": 3, "rows": 2, **more, "cells": cells}
    )
    return collage.gathered(given, footage(reel_seconds))


def landings(**more):
    made, problems = gathered(**more)
    assert not problems
    return [each.lands for each in made.cells]


@pytest.mark.parametrize(
    ("order", "more", "lands"),
    [
        ("rows", {}, [1.0, 1.5, 2.0, 2.5, 3.0, 3.5]),
        ("columns", {}, [1.0, 2.0, 3.0, 1.5, 2.5, 3.5]),
        ("spiral", {}, [1.5, 1.0, 2.5, 3.5, 2.0, 3.0]),
        ("from", {"x": 1, "y": 0}, [2.5, 1.5, 1.0, 3.5, 3.0, 2.0]),
        ("random", {"seed": 3}, [3.5, 1.0, 3.0, 1.5, 2.5, 2.0]),
        ("list", {"sequence": [[3, 2], [1, 1]]}, [1.5, 2.0, 2.5, 3.0, 3.5, 1.0]),
        ("rows", {"reverse": True}, [3.5, 3.0, 2.5, 2.0, 1.5, 1.0]),
        ("rows", {"together": 2}, [1.0, 1.0, 1.5, 1.5, 2.0, 2.0]),
        ("rows", {"spacing": 0.3}, [1.0, 1.3, 1.6, 1.9, 2.2, 2.5]),
    ],
)
def test_cells_land_in_the_order_one_spacing_apart_from_the_start(order, more, lands):
    assert landings(order=order, **more) == lands


def test_a_cell_with_its_own_time_leaves_the_order_to_the_others():
    cells = [{"clip": f"c{n}", "in": 0} for n in range(1, 7)]
    cells[1]["lands"] = 3
    assert landings(cells=cells) == [1.0, 3.0, 1.5, 2.0, 2.5, 3.0]


def test_a_cell_is_made_from_its_clip_for_as_long_as_the_collage_shows():
    cells = [
        {"clip": "c1", "in": 2, "speed": 2, "column": 1, "row": 2, "across": 2},
        {"clip": "c2", "in": 5, "freeze": True, "lands": 2},
    ]
    made, problems = gathered(cells, columns=2, spacing=0.5)
    assert problems == []
    assert (made.from_, made.to) == (1, 4)
    first, second = (each.model_dump(by_alias=True) for each in made.cells)
    assert first == {
        "shot": "c1",
        "file": "f1",
        "in": 2,
        "out": 8,
        "column": 1,
        "row": 2,
        "across": 2,
        "down": 1,
        "lands": 1,
        "speed": 2,
        "freeze": False,
        "crops": {},
        "subject": None,
        "gamma": None,
    }
    assert (second["in"], second["out"], second["lands"]) == (5, 5, 2)
    assert second["freeze"] is True


@pytest.mark.parametrize(
    ("more", "says"),
    [
        ({"to": 1}, ["to must be after from"]),
        ({"to": 12}, ["the reel ends at 10.00 s"]),
        ({"sequence": [[4, 1]], "order": "list"}, ["[4, 1] is outside the 3 × 2 grid"]),
    ],
)
def test_a_collage_outside_the_reel_or_the_grid_says_so(more, says):
    made, problems = gathered(**more)
    assert made is None and [text.split(". Fix")[0] for text in problems] == says


def test_a_cell_that_cannot_be_filled_says_why():
    cells = [
        {"clip": "c9", "in": 0},
        {"clip": "c1", "in": 0, "lands": 4},
        {"clip": "c2", "in": 0, "speed": 2, "freeze": True},
        {"clip": "c3", "in": 99.5},
    ]
    made, problems = gathered(cells)
    assert made is None
    assert [text.split(". Fix")[0] for text in problems] == [
        "cell 1: c9 isn't one of c1, c2, c3, c4, c5, c6",
        "cell 2: it lands at 4.00 s, outside the collage, 1.00 to 4.00 s",
        "cell 3: speed is not allowed with freeze",
        "cell 4: c3 ends at 100.00 s, so it can't fill 1.50 s",
    ]


def test_the_printed_collage_builds_the_same_revision_with_spans_gaps_and_an_area(
    folder,
):
    cells = [
        cell(RED, column=1, row=1, across=2),
        cell(BLUE, column=1, row=2, speed=2),
        cell(GREEN, column=2, row=2, freeze=True, lands=0.4),
    ]
    shown = grid(
        cells,
        gap=0.02,
        background=None,
        area={"x": 0.5, "y": 0.6, "width": 0.8, "height": 0.8},
    )
    first = pmag("build", edit(shown))
    printed = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    [again] = printed["collages"]
    assert again["gap"] == 0.02 and again["background"] is None
    assert again["area"] == {"y": 0.6, "width": 0.8, "height": 0.8}
    assert [each["column"] for each in again["cells"]] == [1, 1, 2]
    assert again["cells"][0]["across"] == 2
    assert pmag("build", json.dumps(printed))["revision"] == first["revision"]


def test_build_reports_a_cell_box_for_each_format_shape(folder):
    built = pmag("build", edit(grid([cell(RED, across=2), cell(BLUE)], gap=0.05)))
    boxes = [each["boxes"] for each in built["cells"]]
    assert boxes == [
        {"reels_vertical": {"x": 0.5, "y": 0.24297, "width": 1.0, "height": 0.48594}},
        {
            "reels_vertical": {
                "x": 0.237502,
                "y": 0.75703,
                "width": 0.475004,
                "height": 0.48594,
            }
        },
    ]


def cell_pictures(folder):
    return sorted((folder.state / "cache/segments").glob("*.mkv"))


def test_a_frozen_cell_is_one_picture_and_keeps_it_when_its_time_changes(folder):
    small = {"columns": 4, "rows": 3}
    pmag("build", edit(grid([cell(RED, freeze=True)], **small)))
    pmag("render", "--draft")
    [picture] = cell_pictures(folder)
    assert frames_in(picture) == 1
    pmag("build", edit(grid([cell(RED, freeze=True, lands=0.4)], **small)))
    pmag("render", "--draft")
    assert cell_pictures(folder) == [picture]


@pytest.mark.parametrize(
    ("more", "kept_as"),
    [
        ({"columns": 4, "rows": 3, "gap": 0}, ".mkv"),
        ({"columns": 2, "rows": 2, "gap": 0}, ".mp4"),
        ({"columns": 4, "rows": 3, "gap": 0, "scale": 1.2}, ".mp4"),
    ],
    ids=["a_twelfth", "a_quarter", "a_twelfth_scaled_past_a_tenth"],
)
def test_only_a_small_frozen_cell_is_kept_as_one_picture(folder, more, kept_as):
    pmag("build", edit(grid([cell(RED, freeze=True)], **more)))
    pmag("render", "--draft")
    assert bool(cell_pictures(folder)) == (kept_as == ".mkv")


def shown_as(cell_of, **more):
    shown = collage.Collage.model_validate(
        {"from": 0, "to": 1, "columns": 4, "rows": 4, **more, "cells": []}
    )
    values = {"shot": "a", "file": "f", "in": 0, "out": 1, "lands": 0, **cell_of}
    return shown, collage.Cell.model_validate({"freeze": True, **values})


@pytest.mark.parametrize(
    ("cell_of", "more", "small"),
    [
        ({"box": {"width": 0.8, "height": 0.125}}, {}, True),
        ({"box": {"width": 0.8, "height": 0.13}}, {}, False),
        ({"box": {"width": 0.25, "height": 0.25}}, {"scale": 1.2}, True),
        ({"box": {"width": 0.3, "height": 0.3}}, {"scale": 1.2}, False),
        ({"column": 1, "row": 1, "across": 1, "down": 1}, {}, True),
        ({"column": 1, "row": 1, "across": 2, "down": 1}, {}, False),
        ({"column": 1, "row": 1, "across": 1, "down": 2}, {}, False),
        (
            {"column": 1, "row": 1, "across": 4, "down": 4},
            {"area": {"width": 0.1}},
            True,
        ),
        (
            {"column": 1, "row": 1, "across": 4, "down": 4},
            {"area": {"height": 0.2}},
            False,
        ),
        (
            {"column": 1, "row": 1, "across": 2, "down": 1},
            {"area": {"height": 0.8}},
            True,
        ),
        ({"column": 1, "row": 1, "freeze": False}, {}, False),
    ],
)
def test_one_picture_is_for_a_frozen_cell_of_at_most_a_tenth_of_the_frame(
    cell_of, more, small
):
    shown, shown_cell = shown_as(cell_of, **more)
    assert collage.is_one_picture(shown, shown_cell, FPS) is small


def shoot_making(cell_of):
    turns = threading.BoundedSemaphore(render.processors_of_this_machine())
    return SimpleNamespace(cell=cell_of, cell_turns=turns)


@contextmanager
def a_budget():
    outer = budget_in_use.set(MachineBudget(10**12, 4))
    try:
        yield
    finally:
        budget_in_use.reset(outer)


def most_cells_made_at_once(shoots):
    running, most, guard = [0], [0], threading.Lock()

    def cell_of(shown, number):
        with guard:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.05)
        with guard:
            running[0] -= 1

    shoot = shoot_making(cell_of)
    with ThreadPoolExecutor(shoots) as threads:
        making = [
            threads.submit(
                copy_context().run,
                render.Shoot._make_cells_at_once,
                shoot,
                [(None, n) for n in range(4)],
            )
            for _ in range(shoots)
        ]
        for each in making:
            each.result()
    return most[0]


def test_the_shots_of_a_render_share_one_limit_for_cells(monkeypatch):
    monkeypatch.setattr(render, "processors_of_this_machine", lambda: 2)
    with a_budget():
        assert most_cells_made_at_once(shoots=3) == 2


def test_without_a_memory_budget_cells_are_made_one_at_a_time(monkeypatch):
    monkeypatch.setattr(render, "processors_of_this_machine", lambda: 4)
    assert most_cells_made_at_once(shoots=1) == 1


def test_an_interrupt_in_one_cell_stops_the_others(monkeypatch):
    both = threading.Barrier(2, timeout=20)
    stopped = []

    def cell_of(shown, number):
        both.wait()
        if number == 0:
            raise KeyboardInterrupt
        stopped.append(tools.stop.get().wait(10))

    monkeypatch.setattr(render, "processors_of_this_machine", lambda: 2)
    with a_budget(), pytest.raises(KeyboardInterrupt):
        render.Shoot._make_cells_at_once(shoot_making(cell_of), [(None, 0), (None, 1)])
    assert stopped == [True]
    assert tools.stop.get() is None


def test_after_a_cell_fails_the_waiting_ones_are_not_made(monkeypatch):
    made = []

    def cell_of(shown, number):
        made.append(number)
        if number == 0:
            raise UserError("no")
        time.sleep(0.5)

    monkeypatch.setattr(render, "processors_of_this_machine", lambda: 1)
    with a_budget(), pytest.raises(UserError):
        shoot = shoot_making(cell_of)
        render.Shoot._make_cells_at_once(shoot, [(None, n) for n in range(5)])
    assert len(made) <= 2


def test_each_cell_asks_for_one_processor(folder, monkeypatch):
    asked = []
    room = render.room_for

    def recording(need, processors=1):
        asked.append(processors)
        return room(need, processors)

    monkeypatch.setattr(render, "room_for", recording)
    pmag("build", edit(grid([cell(RED), cell(BLUE, freeze=True)])))
    pmag("render", "--draft")
    assert asked.count(1) == 2


def test_cells_are_made_at_the_same_time(folder, monkeypatch):
    both = threading.Barrier(2, timeout=20)
    made = render.Shoot.cell

    calls = count()

    def together(shoot, shown, each):
        if next(calls) < 2:
            both.wait()
        return made(shoot, shown, each)

    monkeypatch.setattr(render, "processors_of_this_machine", lambda: 2)
    monkeypatch.setattr(render.Shoot, "cell", together)
    pmag("build", edit(grid([cell(RED, lands=0), cell(BLUE, lands=0)])))
    pmag("render", "--draft")


def test_one_cell_that_fails_ends_the_draft_with_its_own_message(folder, monkeypatch):
    made = render.Shoot.cell

    def failing(shoot, shown, each):
        if (each.column, each.row) == (2, 1):
            raise UserError("the blue cell failed")
        return made(shoot, shown, each)

    pmag("build", edit(grid([cell(RED), cell(BLUE)])))
    monkeypatch.setattr(render.Shoot, "cell", failing)
    result = CliRunner().invoke(app, ["render", "--draft"])
    assert result.exit_code != 0
    assert "the blue cell failed" in result.stderr
