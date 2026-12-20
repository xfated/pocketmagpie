import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import build_two_shots, ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie import collage
from pocketmagpie.cli import app
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool

COLOURS = {"a_red": "red", "b_blue": "blue", "c_green": "green"}
RED, BLUE, GREEN = "c001", "c002", "c003"
FPS = 30
LONG_EDGE = 320


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = tmp_path_factory.mktemp("Trip")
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
    return made


@pytest.fixture
def folder(tmp_path, trip, monkeypatch):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    build_two_shots(folder, monkeypatch)
    return folder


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
