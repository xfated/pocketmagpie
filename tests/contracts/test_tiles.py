import hashlib

import numpy as np
import pytest
from pydantic import ValidationError

from contracts.checks import EDGE, WINDOW_FRAMES, decode, window_of
from pocketmagpie import mattes
from pocketmagpie.mattes.base import grey_frames
from pocketmagpie.mattes.tiles import _opened, _table_file
from pocketmagpie.order import Position, Turns, landing_groups, start_expression


def opened(cache, **settings):
    tool = mattes.MATTES["tiles"]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    return decode(["-filter_complex", graph])[..., 0]


def white_share(frames):
    return (frames > 127).mean(axis=(1, 2))


def test_rows_open_in_reading_order(library):
    frames = opened(library, columns=2, rows=2, order="rows", stagger=0.9)
    half = WINDOW_FRAMES // 2
    top_left, bottom_right = frames[half, 1, 1], frames[half, EDGE - 2, EDGE - 2]
    assert top_left >= bottom_right


def test_another_seed_opens_the_tiles_in_another_order(library):
    one, other = (opened(library, seed=seed, stagger=0.9) for seed in (0, 1))
    assert not np.array_equal(one, other)


def test_the_same_seed_opens_the_same_way(library):
    assert np.array_equal(opened(library, seed=3), opened(library, seed=3))


def test_no_stagger_opens_every_tile_together(library):
    frames = opened(library, stagger=0)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid.min() == mid.max()


def test_tiles_are_whole_cells(library):
    frames = opened(library, columns=2, rows=1, order="columns", stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert len(np.unique(mid[:, : EDGE // 2 - 1])) == 1


def test_spiral_opens_the_centre_before_the_corners(library):
    frames = opened(library, columns=3, rows=3, order="spiral", stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid[EDGE // 2, EDGE // 2] > mid[-2, -2]


def test_from_opens_the_tile_at_the_point_first(library):
    frames = opened(library, columns=3, rows=3, order="from", x=0.9, y=0.1, stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid[1, EDGE - 2] > mid[EDGE - 2, 1]


def test_columns_and_rows_can_differ(library):
    frames = opened(library, columns=3, rows=1, order="columns", stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid[1, 1] >= mid[1, EDGE // 2] >= mid[1, EDGE - 2]


def test_a_seed_too_big_to_draw_is_refused():
    with pytest.raises(ValidationError):
        mattes.MATTES["tiles"].settings.model_validate({"seed": 10**400})


OLD_SETTINGS = [
    ({}, "09baf3fd26fa1b1b"),
    (
        {"columns": 6, "rows": 4, "order": "from", "x": 0.2, "y": 0.8},
        "1773ff84be920875",
    ),
    ({"columns": 3, "rows": 3, "order": "spiral", "stagger": 0.5}, "f67b828c28f57b78"),
    ({"columns": 5, "rows": 2, "order": "rows", "stagger": 0.9}, "75985d53a6427d79"),
    ({"columns": 2, "rows": 5, "order": "columns", "seed": 4}, "59ef9b933138593e"),
    ({"columns": 7, "rows": 3, "seed": 11, "stagger": 0.3}, "b2c7cc064fa9b2a3"),
]
STORED_FIELDS = {"columns", "rows", "order", "seed", "stagger", "x", "y"}


def drawn_a_pixel_at_a_time(on, given):
    width, height = on.width / given.columns, on.height / given.rows
    start = start_expression(
        Turns(given.order, given.seed, given.x, given.y),
        f"floor(X/{width:.9f})",
        f"floor(Y/{height:.9f})",
        given.columns,
        given.rows,
    )
    return grey_frames(on, f"255*{_opened(on, start, min(given.stagger, 0.999))}")


@pytest.mark.parametrize(("settings", "digest"), OLD_SETTINGS)
def test_settings_from_before_the_new_orders_draw_and_save_as_they_did(
    settings, digest, library
):
    given = mattes.MATTES["tiles"].settings.model_validate(settings)
    before = drawn_a_pixel_at_a_time(window_of(library), given)
    assert hashlib.sha256(before.encode()).hexdigest()[:16] == digest
    pictures = decode(["-filter_complex", before])[..., 0]
    assert np.array_equal(opened(library, **settings), pictures)
    assert set(mattes.check("tiles", settings)) == STORED_FIELDS


def tile_levels(frames, columns, rows):
    middles = [
        ((row + 0.5) * EDGE / rows, (column + 0.5) * EDGE / columns)
        for row in range(rows)
        for column in range(columns)
    ]
    return {
        Position(int(x * columns / EDGE), int(y * rows / EDGE)): frames[
            :, int(y), int(x)
        ]
        for y, x in middles
    }


def first_white(levels):
    return {spot: int(np.argmax(level > 127)) for spot, level in levels.items()}


@pytest.mark.parametrize(
    "settings",
    [
        {"order": "random", "seed": 7},
        {"order": "spiral"},
        {"order": "from", "x": 0.1},
        {"order": "snake"},
        {"order": "diagonal"},
        {"order": "rings", "x": 0.1, "y": 0.9},
    ],
)
def test_the_tiles_open_in_the_order_that_a_collage_lands_in(library, settings):
    frames = opened(library, columns=4, rows=3, stagger=0.95, **settings)
    opening = first_white(tile_levels(frames, 4, 3))
    turns = Turns(
        settings["order"], **{k: v for k, v in settings.items() if k != "order"}
    )
    order = [spot for group in landing_groups(turns, 4, 3) for spot in group]
    assert [opening[spot] for spot in order] == sorted(opening.values())


def test_reversed_rows_open_the_last_tile_first(library):
    frames = opened(library, columns=2, rows=2, order="rows", stagger=0.9, reverse=True)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid[EDGE - 2, EDGE - 2] > mid[1, 1]


def test_tiles_together_open_at_the_same_time(library):
    frames = opened(library, columns=4, rows=1, order="rows", stagger=0.9, together=2)
    levels = tile_levels(frames, 4, 1)
    assert np.array_equal(levels[Position(0, 0)], levels[Position(1, 0)])
    assert not np.array_equal(levels[Position(1, 0)], levels[Position(2, 0)])


def test_a_list_opens_its_tiles_first(library):
    frames = opened(
        library, columns=3, rows=1, order="list", sequence=[[3, 1]], stagger=0.9
    )
    opening = first_white(tile_levels(frames, 3, 1))
    assert opening[Position(2, 0)] < opening[Position(0, 0)] < opening[Position(1, 0)]


def test_a_list_position_outside_the_tiles_is_refused():
    with pytest.raises(ValueError, match="outside"):
        mattes.check("tiles", {"columns": 2, "order": "list", "sequence": [[3, 1]]})


def first_white_frames(frames):
    opened_at = np.argmax(frames > 127, axis=0)
    opened_at[(frames <= 127).all(axis=0)] = len(frames)
    return opened_at


def block_areas(frames):
    _, areas = np.unique(first_white_frames(frames), return_counts=True)
    return areas


def test_scattered_blocks_cover_the_frame_by_the_end(library):
    frames = opened(library, layout="scatter", count=7, stagger=0.95)
    assert frames[0].max() <= 3 and frames[-1].min() >= 252


def test_scattered_blocks_differ_in_size(library):
    areas = block_areas(opened(library, layout="scatter", count=6, stagger=0.95))
    assert 1 < len(areas) <= 6
    assert areas.min() < areas.max()


def test_another_seed_scatters_other_blocks(library):
    one, other = (
        first_white_frames(opened(library, layout="scatter", seed=seed, stagger=0.95))
        for seed in (0, 1)
    )
    assert not np.array_equal(one, other)


def test_scattered_blocks_from_a_point_open_the_block_there_first(library):
    frames = opened(
        library, layout="scatter", count=8, order="from", x=0.05, y=0.05, stagger=0.95
    )
    opened_at = first_white_frames(frames)
    assert opened_at[1, 1] == opened_at.min()
    assert opened_at[EDGE - 2, EDGE - 2] > opened_at[1, 1]


def test_scattered_blocks_in_rows_open_top_before_bottom(library):
    frames = opened(library, layout="scatter", count=8, order="rows", stagger=0.95)
    opened_at = first_white_frames(frames)
    assert opened_at[1, 1] <= opened_at[EDGE - 2, EDGE - 2]


def test_a_list_order_with_scattered_blocks_is_refused():
    with pytest.raises(ValueError, match="scatter"):
        mattes.check(
            "tiles", {"layout": "scatter", "order": "list", "sequence": [[1, 1]]}
        )


def test_scatter_settings_are_saved_and_grid_defaults_are_not():
    assert "layout" not in mattes.check("tiles", {"layout": "grid"})
    saved = mattes.check("tiles", {"layout": "scatter", "count": 9})
    assert saved["layout"] == "scatter" and saved["count"] == 9


LEVELS = np.array([[0, 65535, 100], [7, 8, 9]])


def test_a_table_file_is_a_16_bit_pgm_of_its_levels(tmp_path):
    path = _table_file(tmp_path, LEVELS)
    assert path.parent == tmp_path / "mattes"
    assert path.read_bytes() == b"P5\n3 2\n65535\n" + LEVELS.astype(">u2").tobytes()


def test_a_table_file_is_named_by_the_hash_of_its_bytes(tmp_path):
    path = _table_file(tmp_path, LEVELS)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    assert path.name == f"tiles-{digest}.pgm"


def test_a_table_file_that_exists_is_kept_when_written_again(tmp_path):
    path = _table_file(tmp_path, LEVELS)
    path.write_bytes(b"kept")
    assert _table_file(tmp_path, LEVELS) == path
    assert path.read_bytes() == b"kept"


def test_other_levels_or_another_shape_make_another_file_beside_it(tmp_path):
    path = _table_file(tmp_path, LEVELS)
    other = _table_file(tmp_path, LEVELS + 1)
    reshaped = _table_file(tmp_path, LEVELS.reshape(3, 2))
    assert len({path, other, reshaped}) == 3
    assert len(list(path.parent.iterdir())) == 3


TABLE_SETTINGS = [
    (
        {"columns": 4, "rows": 2, "order": "list", "sequence": [[4, 2]], "together": 2},
        "011c428b819893bc",
    ),
    ({"layout": "scatter", "count": 10, "seed": 4}, "7197dcaa8fb2faa3"),
]


@pytest.mark.parametrize(("settings", "digest"), TABLE_SETTINGS)
def test_one_strip_draws_a_table_of_tiles_as_it_did(settings, digest, tmp_path):
    tool = mattes.MATTES["tiles"]
    valid = tool.settings.model_validate(settings | {"strips": 1})
    graph = tool.make(window_of(tmp_path), **dict(valid))
    drawn = graph.replace(str(tmp_path), "CACHE")
    assert hashlib.sha256(drawn.encode()).hexdigest()[:16] == digest


def test_strips_of_one_tile_open_at_their_own_times(library):
    frames = opened(library, columns=1, rows=1, strips=4, seed=1, stagger=0)
    strips = np.split(first_white_frames(frames), 4)
    assert all(len(np.unique(strip)) == 1 for strip in strips)
    assert len({int(strip[0, 0]) for strip in strips}) > 1
    assert frames[0].max() == 0 and frames[-1].min() == 255


def test_another_seed_opens_the_strips_at_other_times(library):
    one, other = (
        opened(library, columns=1, rows=1, strips=6, seed=seed, stagger=0)
        for seed in (0, 1)
    )
    assert not np.array_equal(one, other)


def test_scattered_blocks_open_in_strips(library):
    plain, stripped = (
        opened(library, layout="scatter", count=3, stagger=0, strips=strips)
        for strips in (1, 4)
    )
    assert len(block_areas(stripped)) > len(block_areas(plain))
    assert stripped[0].max() <= 3 and stripped[-1].min() >= 252


def test_one_strip_is_not_saved():
    assert "strips" not in mattes.check("tiles", {"strips": 1})
    assert mattes.check("tiles", {"strips": 3})["strips"] == 3


def test_a_larger_strip_share_makes_each_strip_take_longer_to_open(library):
    def part_open(share):
        frames = opened(
            library, columns=1, rows=1, strips=4, stagger=0, strip_share=share
        )
        return ((frames > 5) & (frames < 250)).any(axis=(1, 2)).sum()

    assert part_open(1) > part_open(0.3) > part_open(0.05)


def test_the_strip_share_left_at_its_default_is_not_saved():
    assert "strip_share" not in mattes.check("tiles", {"strips": 3})
    assert mattes.check("tiles", {"strip_share": 0.5})["strip_share"] == 0.5
