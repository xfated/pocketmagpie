import json
import shutil
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from helpers import ffmpeg, pmag, save_fake_cutouts, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie import moves
from pocketmagpie.cli import app
from pocketmagpie.cutouts import Of
from pocketmagpie.framing import Crop, view
from pocketmagpie.moves.base import Pose, _composed
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.subject_placing import Entry, Frame, placed

SIZES = [(3840, 2160), (1080, 1920), (1440, 1080)]
SHAPES = [9 / 16, 16 / 9, 4 / 5]
SIZES_AND_SHAPES = [(size, shape) for size in SIZES for shape in SHAPES]


def frame(size=(1920, 1080), shape=9 / 16):
    return Frame(SimpleNamespace(width=size[0], height=size[1]), shape)


def of_box(on, box, height, **more):
    entry = Entry(clip="c001", box=box, height=height, **more)
    return placed(on, entry, entry.box)


def of_line(on, line, **more):
    return placed(on, Entry(clip="c001", line=line, **more), None)


def seen_by_crop(on, crop):
    return view(on.video, on.shape, None, crop, "fill")


def move_of(made):
    moving = made.opening["move"]
    settings = moves.check(moving["move"], moving["settings"])
    return Pose(settings["zoom"], settings["x"], settings["y"], settings["rotation"])


def window_of(on, made):
    left, top, wide, high = seen_by_crop(on, Crop(**made.opening["crop"]))
    size = wide * on.video.width, high * on.video.height
    return (left * on.video.width, top * on.video.height), size


def seen_by_opening(on, made):
    (left, top), (wide, high) = window_of(on, made)
    moving = made.opening["move"]
    [extent] = moves.seen(
        [moves.Use(**moving)], (wide, high), (wide, high), 30, range(1)
    )
    return (
        (left + extent.left * wide) / on.video.width,
        (top + extent.top * high) / on.video.height,
        (extent.right - extent.left) * wide / on.video.width,
        (extent.bottom - extent.top) * high / on.video.height,
    )


def shows_an_edge(on, made):
    _, size = window_of(on, made)
    return moves.edges([moves.Use(**made.opening["move"])], size, 30, 1)


def point_in_the_frame(on, made, point):
    (window_left, window_top), size = window_of(on, made)
    left, top, scale, cos, sin = _composed([move_of(made)], size)
    across = point[0] * on.video.width - window_left - left
    down = point[1] * on.video.height - window_top - top
    return (
        0.5 + (cos * across - sin * down) / scale / size[0],
        0.5 + (sin * across + cos * down) / scale / size[1],
    )


def line_in_the_frame(on, made, line):
    (x1, y1), (x2, y2) = (point_in_the_frame(on, made, point) for point in line)
    crossing = y1 + (y2 - y1) * (0.5 - x1) / (x2 - x1)
    _, size = window_of(on, made)
    level = np.degrees(np.arctan2((y2 - y1) * size[1], (x2 - x1) * size[0]))
    return crossing, (level + 90) % 180 - 90


@pytest.mark.parametrize(("size", "shape"), SIZES_AND_SHAPES)
def test_a_box_lands_where_asked_by_crop_and_by_opening(size, shape):
    on = frame(size, shape)
    box = (0.465, 0.45, 0.03, 0.08)

    made = of_box(on, box, 0.4, x=0.4, y=0.6)

    assert made.warnings == []
    for left, top, wide, high in (
        seen_by_crop(on, made.crops),
        seen_by_opening(on, made),
    ):
        landed = (0.48 - left) / wide, (0.49 - top) / high, box[3] / high
        assert landed == pytest.approx((0.4, 0.6, 0.4), abs=0.002)
    assert (made.shown.x, made.shown.y, made.shown.height) == pytest.approx(
        (0.4, 0.6, 0.4), abs=0.002
    )
    assert made.pixels[1] == pytest.approx(box[3] * size[1] / 0.4, abs=2)
    assert not shows_an_edge(on, made)


def test_a_zoom_above_what_a_move_can_do_is_shared_with_the_crop():
    on = frame((1920, 1080), 16 / 9)

    made = of_box(on, (0.5, 0.5, 0.03, 0.04), 0.36)

    assert made.crops.zoom == 9
    assert made.opening["move"]["settings"]["zoom"] == 8
    assert seen_by_opening(on, made) == pytest.approx(
        seen_by_crop(on, made.crops), abs=1e-3
    )


@pytest.mark.parametrize(
    ("box", "height", "said"),
    [
        ((0.3, 0.2, 0.2, 0.5), 0.3, "can't be smaller than 0.500"),
        ((0.5, 0.5, 0.01, 0.02), 0.5, "Zoom stops at 10"),
        ((0.02, 0.4, 0.1, 0.2), 0.3, "of the frame further left than asked. It fits"),
        ((0.2, 0.4, 0.6, 0.2), 0.4, "of the subject's width is past the frame's left"),
        ((0.0, 0.4, 0.1, 0.2), 0.3, "touches the clip's left edge"),
    ],
)
def test_a_box_that_cannot_be_placed_as_asked_says_why(box, height, said):
    made = of_box(frame((1920, 1080), 16 / 9), box, height)

    assert said in " ".join(made.warnings)


def test_the_least_height_it_gives_fits():
    on = frame((1920, 1080), 16 / 9)
    box = (0.2, 0.4, 0.04, 0.05)
    [said] = of_box(on, box, 0.06).warnings
    least = float(said.rsplit(" ", 1)[1].rstrip("."))

    assert not of_box(on, box, least).warnings


@pytest.mark.parametrize(("size", "shape"), SIZES_AND_SHAPES)
@pytest.mark.parametrize(
    ("line", "level"),
    [
        (((0.1, 0.56), (0.9, 0.44)), 0),
        (((0.2, 0.3), (0.8, 0.7)), 10),
        (((0.5, 0.2), (0.6, 0.8)), 0),
    ],
)
def test_a_line_is_turned_to_its_level_and_crosses_where_asked(
    size, shape, line, level
):
    on = frame(size, shape)

    made = of_line(on, line, level=level, y=0.45)

    crossing, landed = line_in_the_frame(on, made, line)
    assert landed == pytest.approx(level, abs=0.1)
    assert crossing == pytest.approx(0.45, abs=0.002)
    assert made.shown.level == pytest.approx(level, abs=0.01)
    assert made.crops is None
    assert not shows_an_edge(on, made)


def test_a_line_that_is_already_level_also_has_crops():
    on = frame()

    made = of_line(on, ((0.1, 0.5), (0.9, 0.5)), y=0.33)

    _, top, _, high = seen_by_crop(on, made.crops)
    assert (0.5 - top) / high == pytest.approx(0.33, abs=0.002)
    assert made.opening["move"]["settings"]["rotation"] == 0
    assert made.warnings == []


def test_a_line_keeps_the_chosen_part_of_the_clip_in_the_middle():
    on = frame()

    made = of_line(on, ((0, 0.4), (1, 0.4)), y=0.4, across=0.3)

    left, _, wide, _ = seen_by_crop(on, made.crops)
    assert left + wide / 2 == pytest.approx(0.3, abs=0.001)
    assert made.crops.zoom == 1


def test_a_line_that_would_show_the_edge_is_refused():
    with pytest.raises(UserError, match="give another y or across"):
        of_line(frame(), ((0.1, 0.01), (0.9, 0.03)), y=0.5)


def test_a_steep_line_that_leaves_the_picture_before_the_middle_is_refused():
    with pytest.raises(UserError, match="can't cross the frame"):
        of_line(frame((1080, 1920)), ((0, 0.0312), (0.05, 0.0031)), y=0.1)


def test_a_steep_line_that_keeps_its_angle_is_refused_when_it_leaves_the_picture():
    with pytest.raises(UserError, match="can't cross the frame"):
        of_line(frame(), ((0.5, 0.2), (0.6, 0.8)), level=73.5, y=0, across=0.2)


def test_a_large_inset_can_have_its_middle_far_outside_the_frame():
    made = of_box(frame((1080, 1920)), (0.85, 0.4, 0.1, 0.1), 0.3, inset=True)

    assert (made.box.x, made.box.width) == pytest.approx((-0.7, 3), abs=0.001)


def test_an_inset_shows_the_whole_picture_with_the_subject_where_asked():
    on = frame((1920, 1080), 9 / 16)

    made = of_box(on, (0.4, 0.2, 0.2, 0.4), 0.2, inset=True, x=0.5, y=0.3)

    box = made.box
    assert box.height == 0.5
    assert box.width * 9 / box.height / 16 == pytest.approx(16 / 9, abs=1e-3)
    assert box.x == pytest.approx(0.5, abs=0.002)
    assert box.y - 0.1 * box.height == pytest.approx(0.3, abs=0.002)
    assert made.crops is None and made.opening is None
    assert made.warnings == [
        "The inset leaves 0.100 of the frame empty on the top.",
        "The inset leaves 0.400 of the frame empty on the bottom.",
    ]


FPS = 30


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        picture = (
            "color=s=640x360:r=30:d=2,format=gray,"
            "geq=lum='if(between(X,384,447)*between(Y,108,179),255,"
            "if(between(Y-X/8,230,237),170,20))'"
        )
        ffmpeg(*("-f", "lavfi", "-i", picture, "-pix_fmt", "yuv420p", made / "a.mp4"))
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": 320}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
            song_and_lengths(folder)

    return shared_template("subject-placing", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def run(entries, *more):
    return CliRunner().invoke(app, ["place", json.dumps(entries), *more])


SQUARE = (0.6, 0.3, 0.1, 0.2)
SLOPE = ((0.0, 234 / 360), (1.0, 314 / 360))


def test_the_command_places_a_box_and_a_line(folder):
    result = run(
        [
            {"clip": "c001", "box": SQUARE, "height": 0.3},
            {"clip": "c001", "line": SLOPE},
        ],
        "--json",
    )

    assert result.exit_code == 0, result.output + result.stderr
    box, line = json.loads(result.stdout)["shots"]
    [placed_box] = box["formats"].values()
    assert set(placed_box) == {"crops", "opening", "shown", "pixels", "warnings"}
    [placed_line] = line["formats"].values()
    assert set(placed_line) == {"opening", "shown", "pixels", "warnings"}
    assert "warning" not in run([{"clip": "c001", "line": SLOPE}]).stdout


def test_every_problem_of_every_entry_is_listed(folder):
    result = run(
        [
            {"clip": "c009", "box": SQUARE},
            {"clip": "c001", "box": [0.9, 0, 0.2, 1], "line": SLOPE, "height": 0.3},
            {"clip": "c001", "object": {"at": [0.5, 0.5]}, "time": 9, "height": 0.3},
            {"clip": "c001", "line": [[0.5, 0.5], [0.5, 0.5]], "level": 89.5},
            {"clip": "c001", "line": SLOPE, "inset": True, "size": 1},
            {"clip": "c001", "line": SLOPE, "inset": True},
        ]
    )

    assert result.exit_code == 1
    said = result.stderr
    for problem in (
        "(c009): isn't a clip",
        "height is missing",
        "exactly one of box, object and line",
        "reaches outside the picture",
        "height and x are not for a line",
        "time 9 is past the clip's end",
        "stands upright or is one point",
        "never crosses the middle",
        "entry 5: size",
        "inset is not for a line",
        "Nothing was placed",
    ):
        assert problem in said
    assert "That isn't JSON" in CliRunner().invoke(app, ["place", "["]).stderr


def test_an_object_is_read_from_its_cut_out(folder):
    entry = {
        "clip": "c001",
        "object": {"at": [0.65, 0.4]},
        "time": 1,
        "height": 0.3,
    }
    missing = run([entry, entry | {"time": 0.5}])
    assert "entry 1 (c001): " in missing.stderr
    assert "entry 2 (c001): " in missing.stderr
    assert "has no saved cut-out" in missing.stderr
    assert "then run this again" in missing.stderr

    def square(_):
        matte = np.zeros((360, 640), bool)
        matte[108:180, 384:448] = True
        return matte

    save_fake_cutouts(
        folder, "c001", 1, 1 + 1 / FPS, Of.things, (0.65, 0.4), (360, 640), square
    )

    result = run([entry], "--json")

    assert result.exit_code == 0, result.output + result.stderr
    [shot] = json.loads(result.stdout)["shots"]
    [made] = shot["formats"].values()
    assert made["shown"] == {"x": 0.5, "y": 0.5, "height": 0.3}


def rendered(folder, shot=None, **more):
    plan = {"clips": [{"clip": "c001", "in": 0, "until": 1.2, **(shot or {})}], **more}
    pmag("build", json.dumps(plan))
    [draft] = pmag("render", "--draft")["files"]
    found, picture = cv2.VideoCapture(draft).read()
    assert found
    return cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)


def square_in(picture):
    rows, columns = np.nonzero(picture > 215)
    height, width = picture.shape
    return (
        (columns.min() + columns.max() + 1) / 2 / width,
        (rows.min() + rows.max() + 1) / 2 / height,
        (rows.max() + 1 - rows.min()) / height,
    )


def line_in(picture):
    height, width = picture.shape
    below_the_square = np.arange(height)[:, None] > height / 2
    bright = (picture > 100) & below_the_square
    columns = np.arange(2, width - 2)
    centres = [np.flatnonzero(bright[:, column]).mean() for column in columns]
    slope, start = np.polyfit(columns, centres, 1)
    return (start + slope * width / 2) / height, np.degrees(np.arctan(slope))


def placed_by_command(entry):
    [shot] = pmag("place", json.dumps([{"clip": "c001", **entry}]))["shots"]
    [(name, made)] = shot["formats"].items()
    return name, made


def test_the_rendered_crop_puts_the_subject_where_asked(folder):
    name, made = placed_by_command({"box": SQUARE, "height": 0.3, "x": 0.4, "y": 0.6})

    picture = rendered(folder, {"crops": {name: made["crops"]}})

    assert square_in(picture) == pytest.approx((0.4, 0.6, 0.3), abs=0.01)


def test_the_rendered_opening_levels_the_line(folder):
    name, made = placed_by_command({"line": SLOPE, "y": 0.65})
    opening = made["opening"]

    picture = rendered(
        folder, {"crops": {name: opening["crop"]}, "moves": [opening["move"]]}
    )

    crossing, level = line_in(picture)
    assert crossing == pytest.approx(0.65, abs=0.01)
    assert level == pytest.approx(0, abs=0.5)


def test_the_rendered_inset_puts_the_subject_where_asked(folder):
    name, made = placed_by_command(
        {"box": SQUARE, "height": 0.1, "x": 0.5, "y": 0.3, "inset": True}
    )
    inset = {"clip": "c001", "in": 0, "from": 0, "to": 0.5, "box": made["box"]}

    without_the_square = {"crops": {name: {"x": 0, "y": 0.5}}}

    picture = rendered(folder, without_the_square, insets=[inset])

    assert square_in(picture) == pytest.approx((0.5, 0.3, 0.1), abs=0.01)
