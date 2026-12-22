import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import ffmpeg, pmag, prepare_two_shots
from typer.testing import CliRunner

from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool

FPS = 30
WIDTH, HEIGHT = 180, 320
MOVING, FLAT, WIDE = "c001", "c002", "c003"


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        for name, source in {
            "a_moving": "testsrc2=s=360x640",
            "b_blue": "color=c=blue:s=360x640",
            "c_wide": "testsrc2=s=426x240",
        }.items():
            ffmpeg(
                *("-f", "lavfi", "-i", f"{source}:r={FPS}:d=3"),
                *("-pix_fmt", "yuv420p", made / f"{name}.mp4"),
            )
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": HEIGHT}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            prepare_two_shots(made)

    return shared_template("picked_cells", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def cell(clip, **more):
    return {"clip": clip, "in": 0, "lands": 0, **more}


def edit(cells=None, until=(0.8, 1.6), **more):
    cells = cells or [cell(FLAT), cell(MOVING, picked=True, column=2, row=2)]
    collage = {"from": 0, "to": 1, "columns": 2, "rows": 2, "gap": 0, **more}
    return json.dumps(
        {
            "clips": [
                {"clip": FLAT, "in": 0, "until": until[0]},
                {"clip": MOVING, "in": 1, "until": until[1]},
            ],
            "collages": [collage | {"cells": cells}],
        }
    )


def draft():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3).astype(int)


def difference(one, other):
    return np.abs(one - other).mean()


def test_highlight_dims_the_cells_not_picked_over_its_fade(folder):
    highlight = {"at": 0.5, "fade": 0.2, "dim": 0.5, "line": 0}
    pmag("build", edit(highlight=highlight))
    frames = draft()
    blue = [frames[n, HEIGHT // 4, WIDTH // 4, 2] for n in (14, 15, 25)]
    assert blue[0] > 245
    assert blue[0] > blue[1] > blue[2]
    assert blue[2] == pytest.approx(127, abs=6)


def test_picked_cells_are_outlined_one_after_another_in_cell_order(folder):
    cells = [cell(FLAT, picked=True), cell(FLAT, picked=True), cell(FLAT)]
    highlight = {"at": 0.2, "spacing": 0.4, "fade": 0, "line": 0.02}
    pmag("build", edit(cells, highlight=highlight))
    frames = draft()
    first, second = (frames[:, 2, x, 0] > 200 for x in (WIDTH // 4, 3 * WIDTH // 4))
    assert (first.argmax(), second.argmax()) == (6, 18)


@pytest.mark.parametrize("clip", [MOVING, WIDE])
def test_the_opened_cell_starts_as_it_was_and_ends_as_the_shot(folder, clip):
    def built(**more):
        cells = [cell(FLAT), cell(clip, column=2, row=2)]
        text = json.loads(edit(cells, until=(0.6, 1.6), **more))
        text["clips"][1] = {"clip": clip, "in": 1, "until": 1.6}
        answer = pmag("build", json.dumps(text))
        return answer, draft()

    alone = [
        {"clip": clip, "in": 0, "until": 1},
        {"clip": clip, "in": 1, "until": 1.6},
    ]
    pmag("build", json.dumps({"clips": alone, "collages": []}))
    shot = draft()
    _, cells = built()
    answer, frames = built(opens={"cell": 2, "from": 0.4})

    assert answer["opens"] == [{"collage": 1, "clip": clip, "in": 1.0}]
    assert difference(frames[12], cells[12]) < 0.5
    assert difference(frames[13], cells[13]) < 8
    assert difference(frames[20], cells[20]) > 20
    assert difference(frames[29], shot[29]) < 5
    for edge in (0, -1):
        assert difference(frames[29, edge], shot[29, edge]) < 25
        assert difference(frames[29, :, edge], shot[29, :, edge]) < 25


def test_a_collage_without_the_new_fields_is_saved_as_before(folder):
    pmag("build", edit([cell(FLAT)]))
    text = load_revision(folder).model_dump_json()
    assert not any(f'"{word}":' in text for word in ("picked", "highlight", "opens"))


def test_the_printed_edit_keeps_picked_highlight_and_opens(folder):
    first = pmag(
        "build",
        edit(highlight={"at": 0.3}, opens={"cell": 2, "from": 0.5}),
    )
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert all(word in printed for word in ("picked", "highlight", "opens"))
    assert pmag("build", printed)["revision"] == first["revision"]


@pytest.mark.parametrize(
    ("more", "says"),
    [
        ({"highlight": {"at": 2}}, "outside the collage"),
        ({"highlight": {"at": 0.9, "spacing": 1}, "cells": "two"}, "last outline"),
        ({"highlight": {"at": 0.2}, "cells": "none"}, "no cell is picked"),
        ({"highlight": {"at": 0.2}, "cells": "all"}, "every cell is picked"),
        ({"opens": {"cell": 3, "from": 0.2}}, "no cell 3"),
        ({"opens": {"cell": 2, "from": 1}}, "no time to grow"),
        ({"opens": {"cell": 2, "from": 0.2}, "cells": "late"}, "lands at"),
        ({"opens": {"cell": 1, "from": 0.5}, "highlight": {"at": 0.2}}, "is dimmed"),
    ],
)
def test_what_cant_be_shown_is_refused_with_why(folder, more, says):
    picked, plain = cell(FLAT, picked=True), cell(FLAT)
    cells = {
        "none": [plain],
        "all": [picked],
        "two": [picked, picked, plain],
        "late": [plain, cell(FLAT, lands=0.5)],
    }.get(more.pop("cells", None))
    result = CliRunner().invoke(app, ["build", edit(cells, **more), "--json"])
    assert result.exit_code != 0
    assert says in result.stderr


def test_a_cell_cannot_open_in_a_format_that_fits(folder):
    pmag("set", "framing.default_mode=fit")
    text = edit(opens={"cell": 2, "from": 0.5})
    result = CliRunner().invoke(app, ["build", text, "--json"])
    assert "only open into one that fills" in result.stderr


def test_an_opened_cell_counts_as_shown_at_the_frames_size(folder):
    closer = {"reels_vertical": {"zoom": 2}}
    small = [cell(MOVING, picked=True, crops=closer)]
    plain = pmag("build", edit(small, columns=4, rows=4))["warnings"]
    opened = pmag(
        "build", edit(small, columns=4, rows=4, opens={"cell": 1, "from": 0.5})
    )["warnings"]
    assert not any("Collage 1 cell" in each for each in plain)
    assert any("Collage 1 cell 1" in each for each in opened)
