import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, prepare_two_shots

from pocketmagpie.assemble import load_revision
from pocketmagpie.collage import largest_scale
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool

FPS = 30
WIDTH, HEIGHT = 180, 320
COLOURS = {"a_red": "red", "b_blue": "blue", "c_white": "white"}
RED, BLUE, WHITE = "c001", "c002", "c003"


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        for name, colour in COLOURS.items():
            ffmpeg(
                *("-f", "lavfi", "-i", f"color=c={colour}:s=360x640:r={FPS}:d=3"),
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

    return shared_template("collage_windows", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def box(x=0.5, y=0.5, width=0.5, height=0.25):
    return {"x": x, "y": y, "width": width, "height": height}


def window(clip, place=None, **more):
    return {"clip": clip, "in": 0, "lands": 0, "box": place or box(), **more}


def edit(cells, **more):
    return json.dumps(
        {
            "clips": [
                {"clip": RED, "in": 0, "until": 0.5},
                {"clip": BLUE, "in": 1, "until": 1.1},
            ],
            "collages": [{"from": 0, "to": 1, **more, "cells": cells}],
        }
    )


def draft():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3).astype(int)


def built_draft(cells, **more):
    pmag("build", edit(cells, **more))
    return draft()


def colour_at(frames, number, x, y):
    pixel = frames[number, y, x]
    names = {
        "red": (255, 0, 0),
        "blue": (0, 0, 255),
        "white": (255, 255, 255),
        "black": (0, 0, 0),
    }
    return min(names, key=lambda name: np.abs(pixel - names[name]).sum())


def lit_width(frames, number, row=HEIGHT // 2):
    light = frames[number, row].mean(axis=-1)
    # `premultiply` and `unpremultiply` of ffmpeg 8.0 make white 253, not 255.
    white = np.median(light[light > 200])
    assert white >= 252
    return light.sum() / white


def lit_height(frames, number, column=WIDTH // 2):
    return frames[number, :, column].mean(axis=-1).sum() / 255


def lit_centre(frames, number, row=HEIGHT // 2):
    light = frames[number, row].mean(axis=-1)
    return (light * (np.arange(WIDTH) + 0.5)).sum() / light.sum()


def test_a_box_lands_where_it_says_also_cut_by_the_frames_edge(folder):
    cells = [window(WHITE, box(0.5, 0.25)), window(RED, box(0, 0.75))]
    built = pmag("build", edit(cells))
    [first] = built["cells"][0]["boxes"].values()
    assert first == pytest.approx(box(0.5, 0.25), abs=0.01)
    assert (built["cells"][0]["column"], built["cells"][0]["row"]) == (None, None)
    frames = draft()
    assert colour_at(frames, 5, 90, 80) == "white"
    assert colour_at(frames, 5, 40, 80) == "black"
    assert colour_at(frames, 5, 50, 80) == "white"
    assert colour_at(frames, 5, 90, 36) == "black"
    assert colour_at(frames, 5, 90, 44) == "white"
    assert colour_at(frames, 5, 2, 240) == "red"
    assert colour_at(frames, 5, 42, 240) == "red"
    assert colour_at(frames, 5, 48, 240) == "black"


def test_a_later_cell_covers_only_its_own_window_and_stays_under_the_next(folder):
    cells = [
        window(RED),
        window(BLUE, box(0.75, 0.5)),
        window(WHITE, lands=0.5),
    ]
    frames = built_draft([cells[0], cells[2], cells[1]])
    assert colour_at(frames, 10, 60, 160) == "red"
    assert colour_at(frames, 20, 60, 160) == "white"
    assert colour_at(frames, 20, 120, 160) == "blue"
    assert colour_at(frames, 20, 170, 160) == "blue"


def test_boxes_without_lands_land_together_in_the_order_of_cells(folder):
    cells = [{"clip": RED, "in": 0, "box": box()} for _ in range(5)]
    cells += [{"clip": RED, "in": 0}]
    built = pmag("build", edit(cells, together=2, spacing=0.2))
    assert [each["lands"] for each in built["cells"]] == [0, 0, 0.2, 0.2, 0.4, 0]


def test_until_gives_the_shot_back(folder):
    frames = built_draft([window(WHITE, until=0.4)], background=None)
    assert colour_at(frames, 11, 90, 160) == "white"
    assert colour_at(frames, 12, 90, 160) == "red"


def test_footage_is_needed_only_until_the_cell_ends(folder):
    late = window(WHITE, **{"in": 2.7})
    assert "ends at" in fails("build", edit([late]))
    built = pmag("build", edit([late | {"until": 0.25}]))
    assert built["cells"][0]["until"] == pytest.approx(7 / FPS, abs=1e-6)


def test_a_flash_colours_the_cells_first_frame(folder):
    cells = [window(RED, lands=0.2, flash={"seconds": 0.001})]
    frames = built_draft(cells)
    seen = [colour_at(frames, number, 90, 160) for number in (5, 6, 7)]
    assert seen == ["black", "white", "red"]


def test_a_border_is_a_line_inside_the_cells_edges(folder):
    frames = built_draft([window(RED, border={"width": 0.025})])
    across = [colour_at(frames, 5, x, 160) for x in (42, 46, 56, 124, 133, 138)]
    assert across == ["black", "white", "red", "red", "white", "black"]
    assert colour_at(frames, 5, 90, 123) == "white"
    assert colour_at(frames, 5, 90, 132) == "red"


def test_scale_places_and_sizes_every_cell_around_the_middle(folder):
    cells = [window(WHITE), window(WHITE, box(0.3, 0.2, 0.2, 0.1))]
    scale = [{"at": 0, "value": 0.5}, {"at": 29 / FPS, "value": 1.5}]
    frames = built_draft(cells, scale=scale)
    for number, size in ((0, 0.5), (15, 0.5 + 15 / 29), (29, 1.5)):
        assert lit_width(frames, number) == pytest.approx(90 * size, abs=1)
        assert lit_height(frames, number) == pytest.approx(80 * size, abs=1)
        assert lit_centre(frames, number) == pytest.approx(90, abs=0.5)
        small = 90 - 36 * size, 160 - 96 * size
        row = round(small[1] - 0.5)
        assert lit_width(frames, number, row) == pytest.approx(36 * size, abs=1)
        assert lit_centre(frames, number, row) == pytest.approx(small[0], abs=0.75)


def test_a_slow_scale_moves_by_parts_of_a_pixel_across_shots(folder):
    scale = [{"at": 0, "value": 1}, {"at": 29 / FPS, "value": 1.05}]
    frames = built_draft([window(WHITE, box(0.45, 0.5))], scale=scale)
    widths = np.array([lit_width(frames, number) for number in range(30)])
    expected = 90 * (1 + 0.05 * np.arange(30) / 29)
    assert np.abs(widths - expected).max() < 0.5
    assert np.abs(np.diff(widths)).max() < 0.6
    centres = np.array([lit_centre(frames, number) for number in range(30)])
    assert np.abs(centres - (90 - 9 * expected / 90)).max() < 0.3


def test_a_scale_step_happens_on_its_frame(folder):
    scale = [{"at": 0, "value": 1}, {"at": 0.4, "value": 1.5, "ease": "hold"}]
    frames = built_draft([window(WHITE)], scale=scale)
    assert lit_width(frames, 11) == pytest.approx(90, abs=1)
    assert lit_width(frames, 12) == pytest.approx(135, abs=1)


def test_no_more_than_48_cells_are_on_screen_at_once(folder):
    assert "49 cells are on screen" in fails("build", edit([window(RED)] * 49))
    in_turns = [window(RED, until=0.5)] * 30 + [window(RED, lands=0.5)] * 30
    assert pmag("build", edit(in_turns), "--dry-run")["collages"] == 1


@pytest.mark.parametrize(
    ("cells", "more", "says"),
    [
        ([window(RED, column=1, row=1)], {}, "box"),
        ([window(RED, across=2)], {"columns": 2}, "box"),
        ([window(RED, box(x=2.5))], {}, "less than or equal to 2"),
        ([window(RED, until=0.5, lands=0.5)], {}, "until must be after lands"),
        ([window(RED, until=1.05)], {}, "after to"),
        ([window(RED)], {"scale": 5}, "from 0.1 to 4"),
        (
            [window(RED)],
            {"scale": [{"at": 0, "value": 1}, {"at": 1.05, "value": 2}]},
            "outside the collage",
        ),
        (
            [window(RED)],
            {"scale": 2, "opens": {"cell": 1, "from": 0.5}},
            "opens is refused with scale",
        ),
        (
            [window(RED, until=0.9)],
            {"opens": {"cell": 1, "from": 0.5}},
            "until or border",
        ),
        (
            [window(RED, border={})],
            {"opens": {"cell": 1, "from": 0.5}},
            "until or border",
        ),
        ([window(RED)] * 121, {}, "at most 120"),
        ([window(RED, round=1.5)], {}, "less than or equal to 1"),
        (
            [window(RED)],
            {"behind": {"at": [0.5, 0.5]}, "opens": {"cell": 1, "from": 0.5}},
            "opens is refused with behind",
        ),
        ([window(RED)], {"behind": {"at": [0.5, 0.5], "invert": True}}, "invert"),
    ],
)
def test_what_cant_be_shown_is_refused_with_why(folder, cells, more, says):
    assert says in fails("build", edit(cells, **more))


SHAPED = [{"round": 0.5}, {"soft": 0.05}, {"object": {"at": [0.5, 0.5]}}]


@pytest.mark.parametrize("shape", SHAPED)
@pytest.mark.parametrize("lined", [{"border": {}}, {"picked": True}])
def test_a_shaped_cell_takes_no_square_lines(folder, shape, lined):
    [name] = shape
    said = fails("build", edit([window(RED, **shape, **lined)]))
    assert f"{name} is refused with border or picked" in said


@pytest.mark.parametrize("shape", SHAPED)
def test_a_shaped_cell_cant_open(folder, shape):
    [name] = shape
    given = edit([window(RED, **shape)], opens={"cell": 1, "from": 0.5})
    assert f"cell 1 has {name}" in fails("build", given)


@pytest.mark.parametrize(
    ("more", "says"),
    [
        ({"scale": 2}, "grows is refused with scale"),
        ({"opens": {"cell": 1, "from": 0.5}}, "opens is refused with grows"),
    ],
)
def test_grows_is_refused_with_what_moves_cells_otherwise(folder, more, says):
    assert says in fails("build", edit([window(RED)], grows=0.1, **more))


def test_a_collage_without_the_new_words_is_saved_as_before(folder):
    plain = {"clip": RED, "in": 0, "lands": 0}
    pmag("build", edit([plain], columns=2, rows=2))
    text = load_revision(folder).model_dump_json()
    words = ("box", "until", "border", "flash", "scale", "round", "behind")
    words += ("soft", "object", "grows", "around")
    assert not any(f'"{word}":' in text for word in words)


def everything():
    cells = [
        {"clip": RED, "in": 0, "column": 1, "row": 1},
        window(BLUE, until=0.6, border={}, flash={}),
        window(WHITE, lands=0.3, round=0.5, soft=0.05),
    ]
    scale = [{"at": 0, "value": 0.8}, {"at": 0.5, "value": 1, "ease": "cubic-out"}]
    return edit(cells, scale=scale)


def test_the_printed_edit_builds_the_same_revision(folder):
    first = pmag("build", everything())
    printed = json.dumps(pmag("build"))
    words = ("box", "until", "border", "flash", "scale", "round")
    assert all(f'"{word}":' in printed for word in words)
    assert pmag("build", printed)["revision"] == first["revision"]


def test_a_technique_keeps_and_moves_the_new_times(folder):
    pmag("build", everything())
    pmag("technique", "save", "windows", "--shots", "1-2")
    placed = pmag("technique", "place", "windows", "--at", "10", "--no-stretch")
    [collage] = placed["fragment"]["collages"]
    assert [key["at"] for key in collage["scale"]] == [10, 10.5]
    assert collage["cells"][1]["until"] == pytest.approx(10.6, abs=0.02)
    assert collage["cells"][2]["lands"] == pytest.approx(10.3, abs=0.02)
    assert collage["cells"][1]["box"] == {"width": 0.5, "height": 0.25}


def test_a_moving_window_has_no_dark_edge(folder):
    scale = [{"at": 0, "value": 0.7}, {"at": 29 / FPS, "value": 1.3}]
    cells = [window(WHITE, box(0.3, 0.3, 0.31, 0.17), border={}, flash={})]
    frames = built_draft(cells, scale=scale, background="white")
    assert frames[:30].min() > 245


def test_a_boxed_cell_can_open_into_the_next_shot(folder):
    cells = [window(WHITE, box(0.1, 0.5))]
    frames = built_draft(cells, opens={"cell": 1, "from": 0.4})
    assert colour_at(frames, 10, 90, 160) == "black"
    assert colour_at(frames, 29, 5, 5) == "white"
    assert colour_at(frames, 29, 175, 315) == "white"


def test_a_cell_counts_as_shown_at_its_largest_scale(folder):
    cells = [window(WHITE, box(width=0.25, height=0.25))]
    plain = pmag("build", edit(cells))["warnings"]
    grown = pmag(
        "build",
        edit(cells, scale=[{"at": 0, "value": 1}, {"at": 0.5, "value": 4}]),
    )["warnings"]
    assert not any("Collage 1 cell" in each for each in plain)
    assert any("Collage 1 cell 1" in each for each in grown)


def test_a_shot_under_the_background_with_no_cell_on_screen_renders(folder):
    frames = built_draft([window(WHITE, until=0.4)])
    assert colour_at(frames, 20, 90, 160) == "black"


@pytest.mark.parametrize(
    ("size", "cell", "scale", "refused"),
    [
        (None, box(width=2, height=2), 1, False),
        (None, box(width=2, height=0.25), 1.1, True),
        ("2160x3840", box(width=2, height=0.25), 1, True),
        ("2160x3840", box(width=1, height=1), 1, False),
    ],
)
def test_a_cell_too_big_to_make_is_refused(folder, size, cell, scale, refused):
    if size:
        pmag("set-folder", f"presets.formats.reels_vertical.size={size}")
    given = edit([window(RED, cell)], scale=scale)
    if not refused:
        pmag("build", given, "--dry-run")
        return
    said = fails("build", given, "--dry-run")
    assert "Collage 1 cell 1: in reels_vertical" in said
    assert "Fix:" in said


def test_a_cell_that_lands_after_the_scale_was_largest_is_drawn(folder):
    scale = [{"at": 0, "value": 3}, {"at": 0.4, "value": 1}]
    frames = built_draft([window(WHITE, lands=0.6)], scale=scale)
    assert colour_at(frames, 17, 90, 160) == "black"
    assert lit_width(frames, 18) == pytest.approx(90, abs=1)
    assert lit_height(frames, 18) == pytest.approx(80, abs=1)


def test_a_scale_in_thirds_keeps_the_cells_whole_width(folder):
    frames = built_draft([window(WHITE)], scale=5 / 3)
    assert lit_width(frames, 5) == pytest.approx(150, abs=0.5)


def test_the_largest_scale_is_taken_while_the_cell_shows(folder):
    cells = [window(WHITE, box(width=0.25, height=0.25), until=0.2)]
    scale = [{"at": 0.3, "value": 1}, {"at": 0.5, "value": 4}]
    built = pmag("build", edit(cells, scale=scale))
    assert not any("Collage 1 cell" in each for each in built["warnings"])
    [collage] = load_revision(folder).collages
    assert largest_scale(collage, collage.cells[0], 2) == 1


@pytest.mark.parametrize(("first", "second"), [(0.5, 0.9), (0.9, 0.7)])
def test_a_picked_cell_that_ends_before_its_outline_is_refused(folder, first, second):
    cells = [
        window(RED, picked=True, until=first),
        window(BLUE, picked=True, until=second),
        window(WHITE),
    ]
    given = edit(cells, highlight={"at": 0.5, "spacing": 0.2})
    assert "until" in fails("build", given)


def test_a_cell_cant_open_before_its_flash_ends(folder):
    cells = [window(WHITE, flash={"seconds": 0.5})]
    early = edit(cells, opens={"cell": 1, "from": 0.4})
    assert "flash" in fails("build", early)
    pmag("build", edit(cells, opens={"cell": 1, "from": 0.5}))


GROWING_SCALE = [{"at": 0, "value": 0.7}, {"at": 29 / FPS, "value": 1.3}]


@pytest.mark.parametrize("scale", [1, GROWING_SCALE])
def test_a_round_cell_shows_the_shot_in_its_corners(folder, scale):
    cells = [window(WHITE, box(0.5, 0.5, 0.5, 0.28125), round=1)]
    frames = built_draft(cells, scale=scale, background=None)
    for number in (2, 7):
        size = scale if scale == 1 else 0.7 + 0.6 * number / 29
        half = 45 * size
        left, top = round(90 - half) + 2, round(160 - half) + 2
        assert colour_at(frames, number, 90, 160) == "white"
        assert colour_at(frames, number, left, 160) == "white"
        assert colour_at(frames, number, 90, top) == "white"
        assert colour_at(frames, number, left, top) == "red"


@pytest.mark.parametrize("scale", [1, GROWING_SCALE])
@pytest.mark.parametrize(
    ("clip", "background", "shown_until"), [(WHITE, "white", 30), (RED, None, 15)]
)
def test_a_round_cell_has_no_dark_or_bright_rim(
    folder, scale, clip, background, shown_until
):
    cells = [window(clip, box(0.3, 0.3, 0.31, 0.17), round=1)]
    frames = built_draft(cells, scale=scale, background=background)[:shown_until]
    assert np.abs(frames - frames[0, 0, 0]).max() < 8


@pytest.mark.parametrize("scale", [1, 1.5])
def test_a_soft_edge_fades_inside_the_box_and_leaves_the_middle(folder, scale):
    soft = 0.05
    cells = [window(WHITE, soft=soft)]
    frames = built_draft(cells, scale=scale, background="black")
    row = frames[5, HEIGHT // 2].mean(axis=-1)
    fade = soft * HEIGHT * scale
    left = 90 - 45 * scale
    assert row[: round(left)].max() < 3
    assert row[round(left)] < 12
    assert row[round(left + fade / 2) - 1] == pytest.approx(127, abs=30)
    assert row[round(left + fade) + 1 : 90].min() > 245
    across_the_fade = row[round(left) : round(left + fade)]
    assert (np.diff(across_the_fade) >= -2).all()


def test_the_softest_edge_leaves_the_middle_of_a_small_cell(folder):
    cells = [window(WHITE, box(0.5, 0.5, 0.5, 0.25), soft=0.3)]
    frames = built_draft(cells, background="black")
    assert frames[5, HEIGHT // 2, WIDTH // 2].min() > 240


def test_a_cell_too_large_from_growing_is_told_to_grow_less(folder):
    said = fails("build", edit([window(RED, box(0.5, 0.5, 2, 2))], grows=1))
    assert "a smaller grows, or an earlier until" in said


def test_a_soft_cell_shows_the_shot_through_its_fade_without_a_dark_rim(folder):
    cells = [window(RED, soft=0.1, round=0.5)]
    frames = built_draft(cells, background=None)[:15]
    assert np.abs(frames - frames[0, 0, 0]).max() < 8


def test_a_flash_takes_the_soft_edge(folder):
    cells = [window(RED, soft=0.1, flash={"seconds": 0.2})]
    frames = built_draft(cells)
    middle, faded = frames[2, 160, 90], frames[2, 160, 90 - 45 + 16]
    assert middle.min() > 245
    assert 60 < faded.min() <= faded.max() < 200


def test_grows_takes_each_cell_from_its_box_away_from_a_point(folder):
    place = box(0.3, 0.5, 0.3, 0.2)
    cells = [window(WHITE, place), window(WHITE, place | {"y": 0.2}, lands=0.4)]
    frames = built_draft(cells, grows=0.2, around=[0.8, 0.5])
    for number, lands, y in ((0, 0, 160), (24, 0, 160), (12, 12, 64), (27, 12, None)):
        grown = 1 + 0.2 * (number - lands) / FPS
        row = y if y is not None else round(160 - 96 * grown)
        assert lit_width(frames, number, row) == pytest.approx(54 * grown, abs=1)
        centre = 144 - 90 * grown
        assert lit_centre(frames, number, row) == pytest.approx(centre, abs=0.75)


def test_the_printed_edit_keeps_shapes_growth_and_what_stays_in_front(folder):
    cells = [window(WHITE, object={"at": [0.4, 0.6], "grow": 0.1}, soft=0.02)]
    given = json.loads(edit(cells, grows=0.14, around=[0.4, 0.5]))
    given["collages"][0] |= {"to": 0.4, "behind": {"at": [0.5, 0.5]}}
    first = pmag("build", json.dumps(given))
    printed = pmag("build")
    [shown] = printed["collages"]
    assert (shown["grows"], shown["around"]) == (0.14, [0.4, 0.5])
    assert shown["behind"] == {"at": [0.5, 0.5]}
    assert shown["cells"][0]["object"] == {"at": [0.4, 0.6], "grow": 0.1}
    assert pmag("build", json.dumps(printed))["revision"] == first["revision"]


def lit(frames, number):
    return frames[number].mean(axis=-1) / 255


def lean_of_the_long_side(frame):
    rows, columns = np.nonzero(frame > 0.5)
    across, down = columns - columns.mean(), rows - rows.mean()
    twice = np.arctan2(2 * (across * down).mean(), (across**2 - down**2).mean())
    return np.degrees(twice / 2)


@pytest.mark.parametrize("turn", [20, -45])
def test_a_turned_cell_turns_about_its_middle_and_outside_its_box(folder, turn):
    cells = [window(WHITE, box(0.5, 0.5, 0.6, 0.1), turn=turn)]
    shown = lit(built_draft(cells), 5)
    rows, columns = np.nonzero(shown > 0.5)
    assert rows.mean() == pytest.approx(HEIGHT / 2 - 0.5, abs=0.5)
    assert columns.mean() == pytest.approx(WIDTH / 2 - 0.5, abs=0.5)
    assert lean_of_the_long_side(shown) == pytest.approx(turn, abs=1)
    assert shown.sum() == pytest.approx(108 * 32, rel=0.02)
    assert rows.max() - rows.min() > 1.5 * 32
    assert ((shown > 0.1) & (shown < 0.9)).sum() > 100


def test_a_turned_cells_border_and_round_corners_turn_with_it(folder):
    cells = [window(RED, turn=30, border={"width": 0.025})]
    frames = built_draft(cells)
    cos, sin = np.cos(np.radians(30)), np.sin(np.radians(30))

    def at(u, v):
        x, y = 90 + u * cos - v * sin, 160 + u * sin + v * cos
        return colour_at(frames, 5, int(x), int(y))

    assert [at(u, 0) for u in (-49, -41, 0, 41, 49)] == [
        "black",
        "white",
        "red",
        "white",
        "black",
    ]
    assert [at(0, v) for v in (-36, 0, 36)] == ["white", "red", "white"]
    rounded = built_draft([window(RED, turn=30, round=1)])
    corner = int(90 + 42 * cos - 37 * sin), int(160 + 42 * sin + 37 * cos)
    assert colour_at(rounded, 5, *corner) == "black"


def test_a_turned_cell_that_scales_keeps_its_middle_and_its_lean(folder):
    cells = [window(WHITE, box(0.5, 0.5, 0.4, 0.1), turn=20)]
    scale = [{"at": 0, "value": 0.6}, {"at": 29 / FPS, "value": 1.6}]
    frames = built_draft(cells, scale=scale)
    for number in (0, 15, 29):
        size = 0.6 + number / 29
        shown = lit(frames, number)
        assert shown.sum() == pytest.approx(72 * 32 * size**2, rel=0.03)
        assert lean_of_the_long_side(shown) == pytest.approx(20, abs=1)


def test_the_printed_edit_keeps_a_turn(folder):
    first = pmag("build", edit([window(RED, turn=-12.5)]))
    printed = pmag("build")
    assert printed["collages"][0]["cells"][0]["turn"] == -12.5
    assert pmag("build", json.dumps(printed))["revision"] == first["revision"]


@pytest.mark.parametrize(
    ("cells", "more", "says"),
    [
        ([window(RED, turn=46)], {}, "less than or equal to 45"),
        (
            [{"clip": RED, "in": 0, "turn": 5}],
            {},
            "turn is refused on a cell of the grid",
        ),
        ([window(RED, turn=5, picked=True)], {}, "turn is refused with picked"),
        (
            [window(RED, turn=5)],
            {"opens": {"cell": 1, "from": 0.5}},
            "cell 1 has turn",
        ),
    ],
)
def test_a_turn_that_cant_be_shown_is_refused(folder, cells, more, says):
    assert says in fails("build", edit(cells, **more))
