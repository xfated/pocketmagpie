import weakref

import numpy as np
import pytest
from looks import look_frames, through_effect
from stand_in_fonts import stand_in

from pocketmagpie import effects
from pocketmagpie.keys import moved_in_time
from pocketmagpie.layers import screen as drawing
from pocketmagpie.layers import shape
from pocketmagpie.state import UserError

SIZES = [(180, 320), (320, 180)]
DOT = {"part": "box", "width": 0.1, "height": 0.1, "corner": 1}


@pytest.fixture(autouse=True)
def fonts_without_a_download(monkeypatch):
    stand_in(monkeypatch)


def drawn(
    cache, *parts, size=(180, 320), frames=1, backdrop="black", **settings
) -> np.ndarray:
    return look_frames(
        "screen",
        size[0],
        backdrop=backdrop,
        frames=frames,
        frame_height=size[1],
        cache=cache,
        parts=list(parts),
        **settings,
    )


def lit(frame: np.ndarray) -> np.ndarray:
    return frame.max(axis=2) > 80


def bounds(frame: np.ndarray) -> tuple[int, int, int, int]:
    rows, columns = np.where(lit(frame))
    return columns.min(), rows.min(), columns.max() + 1, rows.max() + 1


def words(text: str, **given) -> dict:
    return {"part": "text", "words": text, "size": 0.08, "shadow": False, **given}


def keys(*values: tuple[float, float]) -> list[dict]:
    return [{"at": at, "value": value} for at, value in values]


@pytest.mark.parametrize(("wide", "tall"), SIZES)
def test_a_box_is_placed_by_the_frame_and_sized_by_its_height(wide, tall, tmp_path):
    part = {"part": "box", "x": 0.5, "y": 0.25, "width": 0.2, "height": 0.1}
    left, top, right, bottom = bounds(drawn(tmp_path, part, size=(wide, tall))[0])
    assert (left + right) / 2 == pytest.approx(wide / 2, abs=1)
    assert (top + bottom) / 2 == pytest.approx(tall / 4, abs=1)
    assert right - left == pytest.approx(0.2 * tall, abs=1)
    assert bottom - top == pytest.approx(0.1 * tall, abs=1)


def test_a_box_with_a_full_corner_is_a_dot_and_with_a_line_is_hollow(tmp_path):
    dot = drawn(tmp_path, {**DOT, "width": 0.3, "height": 0.3})[0]
    left, top, *_ = bounds(dot)
    assert lit(dot)[160, 90] and not lit(dot)[top + 3, left + 3]
    hollow = drawn(
        tmp_path,
        {"part": "box", "width": 0.3, "height": 0.3, "line": 0.02, "colour": "#ff0000"},
    )[0]
    assert not lit(hollow)[160, 90] and hollow[160, bounds(hollow)[0] + 2, 0] > 200
    assert hollow[..., 1].max() < 60


@pytest.mark.parametrize(("wide", "tall"), SIZES)
def test_corners_mark_only_the_corners_of_their_box(wide, tall, tmp_path):
    part = {"part": "corners", "width": 0.4, "height": 0.4, "arm": 0.05, "line": 0.01}
    frame = drawn(tmp_path, part, size=(wide, tall))[0]
    left, top, right, bottom = bounds(frame)
    assert right - left == pytest.approx(0.4 * tall, abs=1)
    assert bottom - top == pytest.approx(0.4 * tall, abs=1)
    shown = lit(frame)
    assert shown[top + 1, left + 5] and shown[bottom - 2, right - 6]
    assert not shown[top + 1, wide // 2] and not shown[tall // 2, left + 1]


@pytest.mark.parametrize(("wide", "tall"), SIZES)
def test_a_line_runs_between_its_ends(wide, tall, tmp_path):
    part = {"part": "line", "x": 0.25, "y": 0.5, "to_x": 0.75, "to_y": 0.5}
    frame = drawn(tmp_path, {**part, "line": 0.02}, size=(wide, tall))[0]
    left, top, right, bottom = bounds(frame)
    assert (left, right) == pytest.approx((wide / 4, wide * 3 / 4), abs=1)
    assert bottom - top == pytest.approx(0.02 * tall, abs=1)


def test_a_battery_fills_by_its_level(tmp_path):
    def filled(level: float) -> int:
        part = {"part": "battery", "size": 0.2, "level": level}
        return int(lit(drawn(tmp_path, part)[0]).sum())

    assert filled(0) < filled(0.5) < filled(1)
    part = {"part": "battery", "size": 0.1}
    left, top, right, bottom = bounds(drawn(tmp_path, part)[0])
    assert bottom - top == pytest.approx(32, abs=1)
    assert right - left > 1.8 * (bottom - top)


@pytest.mark.parametrize("way", ["across", "down"])
def test_a_scale_has_long_and_short_ticks_and_a_pointer_at_its_value(way, tmp_path):
    part = {
        "part": "scale",
        "way": way,
        "length": 0.4,
        "ticks": 9,
        "major": 4,
        "size": 0.05,
        "pointer": "#ff0000",
        "value": keys((0, 0), (0.5, 1)),
    }
    frames = drawn(tmp_path, part, frames=30)
    white = frames[0].min(axis=2) > 150
    along = white if way == "across" else white.T
    centre = 160 if way == "across" else 90
    spread = along[centre - 20 : centre + 20].sum(axis=0)
    heights = sorted({int(n) for n in spread if n})
    assert max(heights) == pytest.approx(16, abs=2) and heights[0] < max(heights)

    def pointer(frame: np.ndarray) -> float:
        rows, columns = np.where((frame[..., 0] > 150) & (frame[..., 1] < 80))
        return float((columns if way == "across" else rows).mean())

    assert pointer(frames[29]) - pointer(frames[0]) == pytest.approx(128, abs=2)


def test_a_scale_writes_one_label_at_each_long_tick(tmp_path):
    part = {"part": "scale", "way": "down", "length": 0.6, "ticks": 7, "major": 3}
    plain = lit(drawn(tmp_path, part)[0])
    labelled = lit(drawn(tmp_path, {**part, "labels": ["+3", "0", "-3"]})[0])
    rows = np.where((labelled & ~plain).any(axis=1))[0]
    bands = np.split(rows, np.where(np.diff(rows) > 1)[0] + 1)
    assert [band.mean() for band in bands] == pytest.approx([64, 160, 256], abs=3)


def test_a_meter_lights_its_level_in_two_colours_or_moves_by_itself(tmp_path):
    part = {"part": "meter", "width": 0.5, "cells": 10, "height": 0.05}
    colours = {"colour": "#00ff00", "high": "#ff0000", "high_from": 0.5}
    frame = drawn(tmp_path, {**part, **colours, "level": 0.8})[0]
    row = frame[160]
    green = (row[:, 1] > 150) & (row[:, 0] < 80)
    red = (row[:, 0] > 150) & (row[:, 1] < 80)
    assert green.sum() == pytest.approx(1.6 * red.sum(), rel=0.3)
    assert np.where(green)[0].max() < np.where(red)[0].min()

    def moved(seed: int) -> list[int]:
        frames = drawn(tmp_path, {**part, "seed": seed}, frames=20)
        return [int(lit(each).sum()) for each in frames]

    assert len(set(moved(1))) > 3
    assert moved(1) != moved(2)


@pytest.mark.parametrize(("wide", "tall"), SIZES)
def test_text_is_placed_by_its_anchor_at_a_size_of_the_height(wide, tall, tmp_path):
    def at(anchor: str) -> tuple[int, int, int, int]:
        part = words("HHH", anchor=anchor, size=0.1)
        return bounds(drawn(tmp_path, part, size=(wide, tall))[0])

    middle, centre = at("middle"), (wide / 2, tall / 2)
    assert ((middle[0] + middle[2]) / 2, (middle[1] + middle[3]) / 2) == pytest.approx(
        centre, abs=2
    )
    assert middle[3] - middle[1] == pytest.approx(0.073 * tall, abs=2)
    assert at("left")[0] == pytest.approx(centre[0], abs=3)
    assert at("right")[2] == pytest.approx(centre[0], abs=5)
    assert at("top")[1] == pytest.approx(centre[1], abs=2)
    assert at("bottom")[3] == pytest.approx(centre[1], abs=2)


def test_text_takes_its_font_colour_shadow_and_capitals(tmp_path):
    def one(text: str = "Hill", **given) -> np.ndarray:
        return drawn(tmp_path, words(text, **given), backdrop="gray")[0]

    assert (one() != one(font="Caveat")).any()
    red = one(colour="#ff0000")
    assert (red[..., 0] > 240).any() and red[red[..., 0] > 240][:, 1].max() < 140
    assert one().min() > 100 and one(shadow=True).min() < 40
    assert (one(capitals=True) == one("HILL")).all()


@pytest.mark.parametrize(
    "text",
    ["it's", '"q"', "a:b", "50%", "a\\b", "x,y;[z]", "%{pts", "x y}", "-n a", " a "],
)
def test_odd_characters_are_drawn_as_written(text, tmp_path):
    frame = drawn(tmp_path, words(text, size=0.06))[0]
    plain = drawn(tmp_path, words("x", size=0.06))[0]
    assert lit(frame).sum() > lit(plain).sum()


def test_percent_marks_are_not_expanded(tmp_path):
    left, _, right, _ = bounds(drawn(tmp_path, words("%{n", size=0.05))[0])
    one = bounds(drawn(tmp_path, words("0", size=0.05))[0])
    assert right - left > 2.5 * (one[2] - one[0])


def same_as_plain(cache, marked: dict, written: dict[int, str], **settings) -> None:
    shot = np.zeros((max(written) + 1, 320, 180, 3), np.uint8)
    frames = through_effect("screen", shot, cache=cache, parts=[marked], **settings)
    for frame, text in written.items():
        plain = drawn(cache, words(text, size=marked["size"]))[0]
        assert lit(plain).any()
        assert (lit(frames[frame]) == lit(plain)).all(), (frame, text)


def test_the_timer_and_the_frame_count_from_the_effects_start(tmp_path):
    part = words("{timer}:{frames}", size=0.05, timer_from=3599)
    same_as_plain(tmp_path, part, {0: "0:59:59:00", 29: "0:59:59:29"})
    later = words("{timer}", size=0.05, timer_from=3599.5)
    same_as_plain(tmp_path, later, {14: "0:59:59", 15: "1:00:00"})


def test_the_clock_runs_from_the_time_given(tmp_path):
    part = words("{clock:%H:%M:%S} {clock:%b %-d}", size=0.05)
    written = {0: "23:59:59 Oct 4", 30: "00:00:00 Oct 5"}
    same_as_plain(tmp_path, part, written, clock="2026-10-04T23:59:59")


def test_the_frames_count_from_the_same_moment_as_the_timer(tmp_path):
    part = words("{timer}:{frames}", size=0.05, timer_from=12.5)
    written = {0: "0:00:12:15", 14: "0:00:12:29", 15: "0:00:13:00"}
    same_as_plain(tmp_path, part, written)


def test_a_fraction_of_a_second_in_the_clock_is_dropped(tmp_path):
    part = words("{clock:%S}:{frames}", size=0.05)
    written = {0: "59:00", 29: "59:29", 30: "00:00"}
    same_as_plain(tmp_path, part, written, clock="2026-10-04T23:59:59.5")


def test_a_number_is_never_written_as_minus_nothing(tmp_path):
    part = words("{number}", size=0.05, number=-0.04, decimals=1)
    same_as_plain(tmp_path, part, {0: "0.0"})


def test_the_number_takes_keys_and_decimals(tmp_path):
    part = words("{number} m", size=0.05, number=keys((0, 1), (0.5, 4)), decimals=1)
    same_as_plain(tmp_path, part, {0: "1.0 m", 5: "2.0 m", 20: "4.0 m"})


def test_keys_move_a_part_and_fade_it(tmp_path):
    part = {**DOT, "x": keys((0, 0.2), (0.5, 0.8)), "opacity": keys((0, 1), (0.5, 0.4))}
    frames = drawn(tmp_path, part, frames=20)
    assert bounds(frames[0])[0] < 45 and bounds(frames[19])[0] > 125
    assert frames[0].max() > 240 and frames[19].max() == pytest.approx(102, abs=6)


def test_from_to_and_blink_count_from_the_effects_start(tmp_path):
    shown = drawn(tmp_path, {**DOT, "from": 0.2, "to": 0.5}, frames=30)
    assert [bool(lit(each).any()) for each in shown] == [6 <= n < 15 for n in range(30)]
    blinking = drawn(tmp_path, {**DOT, "from": 0.1, "blink": 0.2}, frames=30)
    on = [n >= 3 and (n - 3) // 6 % 2 == 0 for n in range(30)]
    assert [bool(lit(each).any()) for each in blinking] == on


def test_parts_are_drawn_in_order(tmp_path):
    white = {"part": "box", "width": 0.2, "height": 0.2}
    red = {**white, "colour": "#ff0000"}
    assert drawn(tmp_path, white, red)[0][160, 90, 1] < 40
    assert drawn(tmp_path, red, white)[0][160, 90, 1] > 240


@pytest.mark.parametrize(("wide", "tall"), SIZES)
def test_a_row_of_copies_is_the_same_as_separate_boxes(wide, tall, tmp_path):
    one = {"part": "box", "x": 0.2, "y": 0.2, "width": 0.05, "height": 0.05}
    row = {**one, "copies": 3, "step_x": 0.25, "step_y": 0.3}
    apart = [{**one, "x": 0.2 + 0.25 * n, "y": 0.2 + 0.3 * n} for n in range(3)]
    made = drawn(tmp_path, row, size=(wide, tall))
    assert (made == drawn(tmp_path, *apart, size=(wide, tall))).all()


def test_copies_move_together_and_may_run_out_of_the_frame(tmp_path):
    part = {
        **DOT,
        "x": keys((0, 0.2), (0.5, 0.5)),
        "copies": 64,
        "step_x": 0.4,
    }
    frames = drawn(tmp_path, part, frames=20)
    first, last = (np.where(lit(frames[n])[160])[0] for n in (0, 19))
    assert first.min() + 0.3 * 180 == pytest.approx(last.min(), abs=1)
    assert len(first) and len(last)


def test_corners_without_round_are_drawn_as_before(tmp_path):
    part = {"part": "corners", "width": 0.4, "height": 0.4, "arm": 0.05, "line": 0.01}
    plain = drawn(tmp_path, part)
    assert (plain == drawn(tmp_path, {**part, "round": 0})).all()


def test_round_corners_curve_and_keep_their_arms(tmp_path):
    part = {"part": "corners", "width": 0.4, "height": 0.4, "arm": 0.1, "line": 0.015}
    square = drawn(tmp_path, part)[0]
    curved = drawn(tmp_path, {**part, "round": 1})[0]
    left, top, right, bottom = bounds(square)
    assert bounds(curved) == pytest.approx((left, top, right, bottom), abs=1)
    for x, y in ((left, top), (right - 1, top), (left, bottom - 1)):
        assert lit(square)[y, x] and not lit(curved)[y, x]
    assert lit(curved)[top + 1, left + 31] and lit(curved)[top + 31, left + 1]
    bend = curved[top : top + 16, left : left + 16]
    assert lit(bend).any()


@pytest.mark.parametrize(
    ("part", "new"),
    [
        ({"part": "box"}, {"copies", "step_x", "step_y"}),
        ({"part": "corners"}, {"round"}),
        ({"part": "histogram"}, {"of_x", "of_y", "of_width", "of_height"}),
    ],
)
def test_new_settings_left_out_stay_out_of_what_is_saved(part, new):
    saved = effects.check("screen", {"parts": [part]})["parts"][0]
    assert not new & set(saved)


def test_a_histogram_can_measure_one_part_of_the_shot(tmp_path):
    part = {"part": "histogram", "x": 0.5, "y": 0.1, "width": 0.5, "height": 0.1}
    shot = np.zeros((1, 320, 180, 3), np.uint8)
    shot[:, 160:] = 230

    def middle_of_the_bars(**of) -> float:
        made = through_effect("screen", shot, cache=tmp_path, parts=[{**part, **of}])
        changed = (made.astype(int) != shot).any(axis=3)[0, 16:48]
        return np.where(changed.any(axis=0))[0].mean()

    assert middle_of_the_bars(of_y=0.25, of_height=0.5) < 70
    assert middle_of_the_bars(of_y=0.75, of_height=0.5) > 120


def test_the_histogram_follows_the_shot(tmp_path):
    part = {"part": "histogram", "x": 0.5, "y": 0.5, "width": 0.5, "height": 0.2}
    shot = np.zeros((4, 320, 180, 3), np.uint8)
    shot[:2] = 20
    shot[2:] = 230
    made = through_effect("screen", shot, cache=tmp_path, parts=[part]).astype(int)
    inside = (made != shot.astype(int)).any(axis=3)
    inside = inside[:, 128:192, 10:170]
    dark = np.where(inside[0].any(axis=0))[0].mean()
    bright = np.where(inside[3].any(axis=0))[0].mean()
    assert dark < 40 and bright > 120
    assert (made[:, :100] == shot[:, :100]).all()


def test_a_histogram_keeps_its_place_among_the_parts_and_its_times(tmp_path):
    part = {"part": "histogram", "width": 0.5, "height": 0.2, "from": 2 / 30}
    black = {"part": "box", "width": 0.6, "height": 0.3, "colour": "black"}
    red = {"part": "box", "width": 0.6, "height": 0.3, "colour": "#ff0000"}
    under = drawn(tmp_path, black, part, frames=4, backdrop="white")
    assert not lit(under[0]).all() and (under[0][160, 40:140] < 40).all()
    assert (under[3][130:190] > 100).any()
    over = drawn(tmp_path, part, red, frames=4, backdrop="white")
    assert over[3][160, 90].tolist() == pytest.approx([255, 0, 0], abs=3)


def test_a_histogram_refuses_a_blend_with_a_fix(tmp_path):
    with pytest.raises(UserError, match="Fix: leave blend"):
        drawn(tmp_path, {"part": "histogram"}, blend="screen")


@pytest.mark.parametrize(
    ("settings", "refused"),
    [
        ({"parts": [words("{gps}")]}, r"\{gps\} is no mark.*Fix"),
        ({"parts": [words("{clock:%H}")]}, "clock.*Fix"),
        (
            {"parts": [words("{clock:%Q}")], "clock": "2026-03-14T14:20:00"},
            "%Q.*Fix",
        ),
        ({"parts": [words("{clock}")], "clock": "2026-03-14T14:20:00"}, "FORMAT"),
        ({"parts": [words("{number}")]}, "number.*Fix"),
        ({"parts": [words("a\nb")]}, "one line.*Fix"),
        ({"parts": [DOT], "clock": "today"}, "clock.*2026-03-14T14:20:00"),
        (
            {"parts": [words("{clock:%H}")], "clock": "9999-12-31T23:59:59"},
            "before 9999.*Fix",
        ),
        ({"parts": [{"part": "histogram"}] * 2}, "one histogram.*Fix"),
        (
            {"parts": [{"part": "histogram", "x": [{"at": 0, "value": 0.2}]}]},
            "histogram stays.*Fix",
        ),
        ({"parts": [words("a", font="Nope Sans")]}, "font set.*Fix"),
        ({"parts": [{**DOT, "from": 1, "to": 1}]}, "after from.*Fix"),
        (
            {"parts": [{"part": "scale", "ticks": 9, "major": 4, "labels": ["a"]}]},
            "3 labels.*Fix",
        ),
        ({"parts": []}, "at least 1"),
        ({"parts": [DOT] * 41}, "at most 40"),
        ({"parts": [{**DOT, "copies": 3}]}, "copies.*one place.*Fix"),
        ({"parts": [{**DOT, "step_x": 0.1}]}, "step.*one copy.*Fix"),
        ({"parts": [{**DOT, "step_y": 0.1}]}, "step.*one copy.*Fix"),
        ({"parts": [{"part": "histogram", "of_x": 0.2}]}, "of_x.*of_width.*Fix"),
        (
            {"parts": [{"part": "histogram", "of_y": 0.2, "of_width": 0.5}]},
            "of_y.*of_height.*Fix",
        ),
    ],
)
def test_what_cannot_be_drawn_is_refused_with_a_fix(settings, refused):
    with pytest.raises(ValueError, match=refused):
        effects.check("screen", settings)


def test_the_times_of_parts_count_from_the_effects_start_and_keys_from_the_reels():
    within = (10.0, 12.0, 30.0)
    effects.check("screen", {"parts": [{**DOT, "from": 0.5, "to": 1}]}, within=within)
    with pytest.raises(ValueError, match="parts 1: x: key 1"):
        effects.check(
            "screen", {"parts": [{**DOT, "x": keys((1, 0.5))}]}, within=within
        )


def test_a_saved_technique_moves_the_keys_of_a_part_and_not_its_times():
    part = {**DOT, "from": 0.5, "to": 1, "x": keys((2, 0.5))}
    moved = moved_in_time({"parts": [part]}, lambda at: at + 10)
    assert moved == {"parts": [{**DOT, "from": 0.5, "to": 1, "x": keys((12, 0.5))}]}


def test_hundreds_of_different_words_are_drawn(tmp_path):
    font = str(drawing.font_file("Inter"))
    frames = [
        (
            drawing.Words(
                f"REC 0{n}", font, 4, "middle", 32, 32, (255, 255, 255), False, 1
            ),
        )
        for n in range(1000)
    ]
    assert drawing.layer(frames, (64, 64), 30, tmp_path).is_file()


def test_a_layer_drawn_before_is_not_lettered_again(tmp_path, monkeypatch):
    font = str(drawing.font_file("Inter"))
    rec = drawing.Words("REC", font, 9, "middle", 32, 32, (255, 255, 255), False, 1)
    first = drawing.layer([(rec,)], (64, 64), 30, tmp_path)

    def refused(*_):
        raise AssertionError("lettered again")

    monkeypatch.setattr(drawing, "_lettered", refused)
    assert drawing.layer([(rec,)], (64, 64), 30, tmp_path) == first


def test_words_too_large_for_ffmpeg_are_refused_with_a_fix(tmp_path):
    with pytest.raises(UserError, match="too large.*Fix"):
        drawn(tmp_path, words("W" * 80, size=0.3), size=(2160, 3840))


def test_only_the_shapes_of_the_picture_being_drawn_are_kept(tmp_path, monkeypatch):
    drawn_shapes: list[weakref.ref] = []
    kept: list[int] = []

    def watched(*given):
        kept.append(sum(each() is not None for each in drawn_shapes))
        region, levels = painted(*given)
        drawn_shapes.append(weakref.ref(levels))
        return region, levels

    painted = shape.painted
    monkeypatch.setattr(shape, "painted", watched)
    moving = {**DOT, "x": keys((0, 0.2), (2, 0.8))}
    still = {**DOT, "y": 0.2}
    drawn(tmp_path, moving, still, frames=30)
    assert len(drawn_shapes) == 31
    assert max(kept) <= 3
