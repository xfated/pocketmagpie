from pathlib import Path

import numpy as np
import pytest
from contracts.checks import (
    EDGE,
    FPS,
    UNSEEN_STEP,
    WINDOW_FRAMES,
    along_a_down_right_angle,
    biggest_jump,
    shot_frames,
    transitioned,
    two_colour_frames,
)
from looks import TO_RGB, look_frames, made_filter, rgb_frames
from pydantic import ValidationError

from pocketmagpie import transitions
from pocketmagpie.layers.radial import STRAIGHT_MOVE_SAMPLES
from pocketmagpie.transitions.base import (
    TRANSITIONS,
    Window,
    cut_frame,
)

PUSHING = 3


def sharpness(frame):
    return np.abs(np.diff(frame.mean(axis=2), axis=1)).mean()


def test_the_zoom_grows_the_shot_before_towards_the_cut(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    shallow = transitioned("zoom", library, depth=1.5, blur=0)[last]
    deep = transitioned("zoom", library, depth=6, blur=0)[last]
    plain = shot_frames("a")[last]
    assert np.abs(deep - plain).mean() > np.abs(shallow - plain).mean() > 1


def test_zoom_blur_smears_the_picture(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    sharp = transitioned("zoom", library, blur=0)[last]
    smeared = transitioned("zoom", library, blur=1)[last]
    assert sharpness(smeared) < sharpness(sharp) * 0.9


def test_a_push_moves_the_shot_before_to_the_right_and_leaves_the_fill_behind(library):
    frame = transitioned("push", library, angle=0, blur=0, fill="white")[PUSHING]
    assert frame[:, :4].min() > 250
    assert frame[:, -4:].min() < 250


def test_a_push_down_leaves_the_fill_above(library):
    frame = transitioned("push", library, angle=90, blur=0, fill="white")[PUSHING]
    assert frame[:4].min() > 250


def pushed_picture(width, height, frames, paint="", **settings):
    on = Window(width, height, FPS, frames, Path())
    tool = TRANSITIONS["push"]
    graph = tool.make(on, **dict(tool.settings.model_validate(settings)))
    held = f"{TO_RGB},tpad=stop=-1:stop_mode=clone"
    return two_colour_frames(graph, width, height, frames, chains=(held, paint + held))


def pushed(width, height, frames, **settings):
    picture = pushed_picture(width, height, frames, **settings)
    return picture[..., 2] > 128, picture.max(axis=3) < 64


@pytest.mark.parametrize("frames", [11, 12])
@pytest.mark.parametrize("ease", [None, "linear", [0.4, 0, 0.2, 1]])
def test_a_push_moves_the_next_shot_in_right_behind_on_every_frame(frames, ease):
    next_shot, gap = pushed(64, 36, frames, blur=0, ease=ease)
    shares = next_shot.mean(axis=(1, 2))
    steps = np.diff(shares)
    assert shares[0] == 0 and shares[-1] == 1
    assert (steps >= 0).all()
    assert (steps[1:-1] > 0).all()
    assert not gap.any()


def test_a_push_whose_ease_overshoots_still_leaves_no_gap():
    _, gap = pushed(64, 36, 12, blur=0, ease=[0.3, -0.6, 0.7, 1.6])
    assert not gap.any()


@pytest.mark.parametrize("blur", [0, 1])
@pytest.mark.parametrize("angle", [0, 1, 30, 89.5, 90, 120, 135, 181, 210, 359])
def test_a_push_at_any_angle_brings_the_next_shot_from_behind_with_no_gap(angle, blur):
    next_shot, gap = pushed(64, 36, 12, angle=angle, blur=blur)
    assert next_shot[0].mean() == 0 and next_shot[-1].mean() == 1
    assert not gap.any()


def test_a_push_at_zero_degrees_brings_the_next_shot_in_from_the_left():
    next_shot, _ = pushed(64, 36, 12, angle=0, blur=0)
    halfway = next_shot[6]
    assert halfway[:, 0].all() and not halfway[:, -1].any()


def test_a_push_at_ninety_degrees_brings_the_next_shot_in_from_the_top():
    next_shot, _ = pushed(64, 36, 12, angle=90, blur=0)
    halfway = next_shot[6]
    assert halfway[0].all() and not halfway[-1].any()


@pytest.mark.parametrize("angle", [0, 45, 90, 225])
def test_a_blurred_push_shows_no_repeated_edges(angle):
    side = 640 if angle % 90 == 0 else 320
    picture = pushed_picture(side, side, 11, angle=angle, blur=1, ease="linear")
    assert biggest_jump(picture[5]) <= UNSEEN_STEP


@pytest.mark.parametrize("angle", [0, 90])
def test_a_blurred_push_over_a_colour_shows_no_repeated_edges(angle):
    picture = pushed_picture(
        640, 640, 11, angle=angle, blur=1, ease="linear", fill="white"
    )
    assert biggest_jump(picture[4]) <= UNSEEN_STEP


@pytest.mark.parametrize("angle", [0, 30])
def test_the_push_smear_is_as_wide_as_blur_says_and_travels_along_the_angle(angle):
    side = 320
    picture = pushed_picture(side, side, 11, angle=angle, blur=0.2, ease="linear")
    still_there = np.clip((along_a_down_right_angle(side, angle) - 0.4) / 0.2, 0, 1)
    assert np.abs(picture[5][..., 2] - 255 * (1 - still_there)).max() <= UNSEEN_STEP


@pytest.mark.parametrize("fill", ["shots", "white"])
def test_only_a_blurred_push_makes_and_mixes_copies_of_the_moving_shot(fill):
    tool = TRANSITIONS["push"]
    on = Window(64, 36, FPS, 11, Path())
    sharp, blurred = (
        tool.make(
            on, **dict(tool.settings.model_validate({"blur": blur, "fill": fill}))
        )
        for blur in (0, 0.5)
    )
    moves = 1 if fill == "shots" else 2
    assert sharp.count("crop=") == moves
    assert "_s0]" not in sharp and "mix=" not in sharp
    assert blurred.count("crop=") == moves * STRAIGHT_MOVE_SAMPLES
    assert blurred.count(f"mix=inputs={STRAIGHT_MOVE_SAMPLES}") == moves


def rows_run_on(shade, next_shot, rows):
    step = 255 / rows
    jumps = np.diff(shade, axis=0)[next_shot[1:] & next_shot[:-1]]
    next_row = np.abs(jumps) <= 2 * step
    bottom_to_top = jumps <= -(255 - 3 * step)
    return bool((next_row | bottom_to_top).all())


GREY_RAMP = "format=gbrp,geq=r='X*200/W':g='Y*200/H':b='b(X,Y)',"


@pytest.mark.parametrize("angle", [0, 90, 135, 180])
def test_a_mirrored_push_shows_one_shot_at_a_time(angle):
    picture = pushed_picture(64, 36, 12, GREY_RAMP, angle=angle, blur=0, fill="mirror")
    is_next = picture[..., 2].reshape(12, -1) > 128
    here = cut_frame(12)
    assert not is_next[:here].any()
    assert is_next[here:].all()


def test_a_mirrored_push_goes_on_as_the_mirror_image_of_the_shot():
    picture = pushed_picture(64, 36, 13, GREY_RAMP, blur=0, fill="mirror")
    here = cut_frame(13)
    assert np.abs(picture[here, 4:-4] - picture[-1, 4:-4, ::-1]).max() <= 4
    for frame in picture[here:]:
        assert np.abs(np.diff(frame[..., 0].astype(int), axis=1)).max() <= 8


def test_a_mirrored_push_brings_the_next_shot_in_along_the_angle():
    picture = pushed_picture(64, 36, 13, GREY_RAMP, blur=0, fill="mirror")
    here = cut_frame(13)
    right_edge_of_the_shot = [
        int(frame[18, :, 0].argmax()) for frame in picture[here + 1 :]
    ]
    assert right_edge_of_the_shot == pytest.approx(
        [64 - 64 * (1 - n / (12 - here)) ** 2 for n in range(1, 13 - here)], abs=2
    )


STRIPES = "format=gbrp,geq=r='255*mod(floor(X/8),2)':g='255*mod(floor(X/8),2)':b=0,"


def test_a_mirrored_push_is_smeared_most_where_the_shots_change():
    picture = pushed_picture(320, 36, 13, STRIPES, blur=0.6, fill="mirror")
    here = cut_frame(13)
    assert sharpness(picture[here]) < sharpness(picture[-1]) * 0.2
    assert sharpness(picture[here]) <= sharpness(picture[here + 3])


@pytest.mark.parametrize("angle", [30, 60, 210])
def test_a_diagonal_push_keeps_the_next_shot_whole(angle):
    gradient = "format=gbrp,geq=r='X*255/W':g='Y*255/H':b=255,"
    picture = pushed_picture(64, 36, 12, gradient, angle=angle, blur=0)
    for frame in picture[1:-1]:
        next_shot = frame[..., 2] > 128
        assert rows_run_on(frame[..., 1], next_shot, 36)
        assert rows_run_on(frame[..., 0].T, next_shot.T, 64)


def test_a_shorter_travel_leaves_less_of_the_fill(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    half = transitioned("push", library, blur=0, travel=0.5, fill="white")[last]
    filled = (half[:, :, 0] > 250).all(axis=0).sum()
    assert EDGE * 0.4 < filled < EDGE * 0.6


def test_zoom_blur_without_strength_changes_nothing():
    plain = look_frames("zoom_blur", 64, source="testsrc2", frames=1, strength=0)[0]
    assert (
        np.abs(
            plain - look_frames("blur", 64, source="testsrc2", frames=1, amount=0)[0]
        ).max()
        < 3
    )


def test_zoom_blur_smears_outwards():
    sharp = look_frames(
        "zoom_blur", 64, source="testsrc2", frames=1, strength=1, blur=0
    )[0]
    smeared = look_frames(
        "zoom_blur", 64, source="testsrc2", frames=1, strength=1, blur=1
    )[0]
    assert sharpness(smeared) < sharpness(sharp) * 0.9


# ffmpeg 8.0 and 6.1 round a moved frame's edge column differently, by one column.
EDGE_COLUMN_ROUNDING = 1


def filled_columns(frame):
    return int((frame[:, :, 0] > 250).all(axis=0).sum())


@pytest.mark.parametrize("ease", ["linear", "cubic-in-out", [0.5, 0, 0.5, 1]])
@pytest.mark.parametrize("frames", [4, 5, 8])
def test_an_eased_push_has_moved_fully_on_both_sides_of_the_cut(library, ease, frames):
    shown = transitioned(
        "push", library, frames=frames, blur=0, fill="white", ease=ease
    )
    here = cut_frame(frames)
    assert filled_columns(shown[here - 1]) == EDGE
    assert filled_columns(shown[here]) == EDGE


def test_a_linear_push_moves_at_one_speed_and_a_slow_start_lags_behind(library):
    even = transitioned("push", library, blur=0, fill="white", ease="linear")
    slow_start = transitioned("push", library, blur=0, fill="white", ease="cubic-in")
    here = cut_frame(WINDOW_FRAMES)
    away = [filled_columns(frame) for frame in even[:here]]
    back = [2 * EDGE - filled_columns(frame) for frame in even[here:]]
    assert away[0] == 0 and back[-1] == 2 * EDGE
    for side in (away, back):
        assert np.diff(side).max() - np.diff(side).min() <= 2 + 2 * EDGE_COLUMN_ROUNDING
    assert filled_columns(slow_start[here // 2]) < filled_columns(even[here // 2]) - 5
    assert filled_columns(slow_start[-3]) > filled_columns(even[-3]) + 5


def test_a_push_left_out_speeds_up_into_the_cut_and_slows_after_it(library):
    frames = transitioned("push", library, frames=13, blur=0, fill="white")
    here = cut_frame(13)
    leaving = [filled_columns(frame) for frame in frames[:here]]
    arriving = [filled_columns(frame) for frame in frames[here:]]
    assert leaving == pytest.approx(
        [EDGE * (n / (here - 1)) ** 2 for n in range(here)],
        abs=1.5 + EDGE_COLUMN_ROUNDING,
    )
    assert arriving == pytest.approx(
        [EDGE * (1 - n / (12 - here)) ** 2 for n in range(13 - here)],
        abs=1.5 + EDGE_COLUMN_ROUNDING,
    )


@pytest.mark.parametrize("name", ["push", "zoom"])
@pytest.mark.parametrize("curve", [[0.5, -1, 0.5, -1], [0.5, 2, 0.5, 2]])
def test_a_curve_that_is_not_part_way_at_the_cut_is_refused(name, curve):
    with pytest.raises(ValidationError, match="middle of the window"):
        transitions.check(name, {"ease": curve})


def test_a_curve_that_overshoots_never_goes_past_the_depth(library):
    frames = transitioned(
        "zoom",
        library,
        way="out",
        depth=2,
        blur=0,
        fill="white",
        ease=[0.5, 2, 0.5, -2.2],
    )
    shown = [EDGE - filled_columns(frame) for frame in frames]
    assert min(shown) >= EDGE / 2 - 2


def test_a_zoom_out_shrinks_the_shot_before_and_grows_the_next_from_small(library):
    frames = transitioned("zoom", library, way="out", depth=4, blur=0, fill="white")
    here = cut_frame(WINDOW_FRAMES)
    for frame in (frames[here - 1], frames[here]):
        shown = EDGE - filled_columns(frame)
        assert EDGE / 4 - 2 <= shown <= EDGE / 4 + 2
    assert filled_columns(frames[1]) < filled_columns(frames[here - 1])
    assert filled_columns(frames[-2]) < filled_columns(frames[here])
    into = transitioned("zoom", library, way="in", depth=4, blur=0, fill="white")
    assert filled_columns(into[here - 1]) == filled_columns(into[here]) == 0


@pytest.mark.parametrize("blur", [0, 0.6])
def test_a_zoom_out_on_a_curve_ends_with_no_fill_at_the_edges(library, blur):
    settings = {"way": "out", "ease": [0.25, 0.1, 0.25, 1], "blur": blur}
    on_black = transitioned("zoom", library, fill="black", **settings)[-1]
    on_white = transitioned("zoom", library, fill="white", **settings)[-1]
    assert np.array_equal(on_black, on_white)


def test_a_zoom_out_keeps_its_point_still(library):
    frames = transitioned("zoom", library, way="out", x=0, y=0, blur=0, fill="white")
    here = cut_frame(WINDOW_FRAMES)
    corner = frames[here - 1]
    assert corner[:4, :4].max() < 250
    assert corner[-4:, -4:].min() > 250


@pytest.mark.parametrize(
    "names, others",
    [(("x", "y"), {"blur": 0}), (("blur",), {})],
    ids=["point", "spread"],
)
def test_zoom_blur_follows_its_keys(names, others):
    keys = [{"at": 0, "value": 0}, {"at": 29 / 30, "value": 1}]
    settings = {"strength": 1, "frames": 30, "source": "testsrc2", **others}
    moving = look_frames("zoom_blur", 64, **settings, **dict.fromkeys(names, keys))
    for frame, value in [(0, 0), (29, 1)]:
        fixed = look_frames("zoom_blur", 64, **settings, **dict.fromkeys(names, value))
        assert np.abs(moving[frame] - fixed[frame]).max() < 3
    assert np.abs(moving[0] - moving[29]).max() > 30


WIDE, LOW = 540, 32
EVEN_STEPS = 12
BICUBIC_RINGING = 2
DETAIL_KEPT = 0.95


def white_from(share):
    size = f"s={WIDE}x{LOW}:r={FPS}:d=1"
    box = f"drawbox=x=iw*{share}:w=iw:h=ih:color=white:t=fill"
    return f"color=black:{size},{box}"


def grey_rows(graph, *pictures, frames=1):
    arguments = []
    for picture in pictures:
        arguments += ["-f", "lavfi", "-i", picture]
    arguments += ["-filter_complex", graph]
    shown = rgb_frames(arguments, WIDE, LOW, frames)
    return shown[:, LOW // 2, :, 0].astype(int)


def test_zoom_blur_smears_a_hard_edge_without_visible_steps():
    smear = made_filter("zoom_blur", WIDE, LOW, strength=1, blur=1, x=0)
    row = grey_rows(f"[0:v]{TO_RGB},{smear}", white_from(0.6))[0]
    assert row[0] == 0 and row[-1] == 255
    assert np.abs(np.diff(row)).max() <= EVEN_STEPS


def zoomed_rows(way, frames=WINDOW_FRAMES):
    on = Window(WIDE, LOW, FPS, frames, Path())
    tool = TRANSITIONS["zoom"]
    settings = tool.settings.model_validate({"way": way, "blur": 1, "x": 0})
    held = f"{TO_RGB},tpad=stop=-1:stop_mode=clone"
    graph = f"[0:v]{held}[a];[1:v]{held}[b];{tool.make(on, **dict(settings))}"
    picture = white_from(0.25 if way == "in" else 0)
    return grey_rows(graph, picture, picture, frames=frames)


@pytest.mark.parametrize("way", ["in", "out"])
def test_a_blurred_zoom_has_no_visible_steps_at_the_cut(way):
    rows = zoomed_rows(way)
    here = cut_frame(WINDOW_FRAMES)
    for row in (rows[here - 1], rows[here]):
        assert np.abs(np.diff(row)).max() <= EVEN_STEPS


def test_a_blurred_zoom_out_fades_from_the_shot_to_the_fill():
    row = zoomed_rows("out")[cut_frame(WINDOW_FRAMES) - 1]
    assert (row[: int(WIDE * 0.2)] == 255).all()
    assert (row[int(WIDE * 0.55) :] == 0).all()
    assert np.diff(row).max() <= BICUBIC_RINGING


def test_an_unblurred_punch_is_a_plain_scale_and_crop():
    punched = look_frames("zoom_blur", 64, source="testsrc2", strength=1, blur=0)
    picture = f"testsrc2=s=64x64:r={FPS}:d=1"
    plain = f"{TO_RGB},scale=iw*1.4:ih*1.4,crop=64:64:12.8:12.8"
    arguments = ["-f", "lavfi", "-i", picture, "-vf", plain]
    assert (punched == rgb_frames(arguments, 64, 64, 3)).all()


def fine_detail(blur):
    edge = 256
    pattern = "128+100*sin(X*1.3)*sin(Y*1.1)"
    picture = f"color=black:s={edge}x{edge}:r={FPS}:d=1,format=gray,geq=lum='{pattern}'"
    zoomed = made_filter("zoom_blur", edge, edge, strength=1, blur=blur)
    arguments = ["-f", "lavfi", "-i", picture, "-vf", f"{TO_RGB},{zoomed}"]
    return rgb_frames(arguments, edge, edge, 1)[0, 32:-32, 32:-32, 0].std()


def test_a_barely_blurred_zoom_keeps_the_fine_detail_of_a_sharp_one():
    assert fine_detail(0.001) > fine_detail(0) * DETAIL_KEPT


@pytest.mark.parametrize("point", [0, 0.5, 1])
def test_the_smeared_copies_sit_where_the_sharp_picture_does(point):
    settings = {"source": "testsrc2", "strength": 1, "x": point, "y": point}
    sharp = look_frames("zoom_blur", 256, frames=1, blur=0, **settings)[0]
    barely = look_frames("zoom_blur", 256, frames=1, blur=0.001, **settings)[0]
    apart = [
        np.abs(np.roll(barely, shift, axis) - sharp)[4:-4, 4:-4].mean()
        for shift in (-1, 1)
        for axis in (0, 1)
    ]
    assert np.abs(barely - sharp)[4:-4, 4:-4].mean() < min(apart) / 2


def test_zoom_blur_keys_keep_their_time_in_a_later_shot():
    keys = [{"at": 0, "value": 0}, {"at": 29 / 30, "value": 1}]
    settings = {"source": "testsrc2", "frames": 1, "blur": 0.6}
    later = look_frames("zoom_blur", 64, first=15, strength=keys, **settings)[0]
    fixed = look_frames("zoom_blur", 64, first=15, strength=15 / 29, **settings)[0]
    assert np.abs(later - fixed).max() < 3


TALL_WIDTH, TALL_HEIGHT = 180, 320
MARK_RIGHT_OF_THE_MIDDLE = (
    "format=gbrp,drawbox=x=iw*0.7-4:y=ih/2-4:w=8:h=8:color=white:t=fill,"
)


def zoom_graph(**settings):
    on = Window(TALL_WIDTH, TALL_HEIGHT, FPS, WINDOW_FRAMES, Path())
    tool = TRANSITIONS["zoom"]
    return tool.make(on, **dict(tool.settings.model_validate(settings)))


@pytest.mark.parametrize("blur", [0, 0.6])
def test_a_zoom_without_turn_has_the_graph_of_one_with_turn_zero(blur):
    assert zoom_graph(turn=0, blur=blur) == zoom_graph(blur=blur)


def middle_of_the_mark(frame):
    down, across = np.nonzero(frame[..., 1] > 60)
    weights = frame[down, across, 1]
    return np.average(across, weights=weights), np.average(down, weights=weights)


@pytest.mark.parametrize("blur", [0, 0.6])
def test_a_turning_zoom_turns_clockwise_into_the_cut_and_on_out_of_it(blur):
    frames = two_colour_frames(
        zoom_graph(turn=90, blur=blur),
        TALL_WIDTH,
        TALL_HEIGHT,
        WINDOW_FRAMES,
        colours=("black", "black"),
        chains=(MARK_RIGHT_OF_THE_MIDDLE + "null",) * 2,
    )
    here = cut_frame(WINDOW_FRAMES)
    middle_across, middle_down = TALL_WIDTH / 2, TALL_HEIGHT / 2
    across, down = middle_of_the_mark(frames[here - 1])
    assert down > middle_down + 60 and abs(across - middle_across) < 30
    across, down = middle_of_the_mark(frames[here])
    assert down < middle_down - 60 and abs(across - middle_across) < 30


def corners_seen(width, height, factor, turn):
    angle = np.radians(turn)
    middle = np.array([width, height]) / 2
    clockwise = np.array(
        [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    )
    corners = np.array([[0, 0], [width, 0], [0, height], [width, height]])
    return middle + (corners - middle) @ clockwise / factor


@pytest.mark.parametrize("width, height", [(9, 16), (1, 1), (16, 9)])
def test_a_turning_zoom_shows_no_edge_of_the_picture_at_the_default_depth(
    width, height
):
    tool = TRANSITIONS["zoom"]
    depth, blur = (tool.settings().model_dump()[name] for name in ("depth", "blur"))
    for moved in np.linspace(0, 1, 200):
        zoom = 1 + (depth - 1) * moved
        nearest = 1 + (zoom - 1) * (1 - 0.5 * blur)
        for factor in (nearest, zoom):
            share = np.log(factor) / np.log(zoom) if zoom > 1 else 0
            seen = corners_seen(width, height, factor, 90 * moved**2 * share)
            assert (seen >= -1e-9).all()
            assert (seen <= np.array([width, height]) + 1e-9).all()


def test_a_turning_zoom_out_is_refused():
    with pytest.raises(ValidationError, match="turn with way out"):
        transitions.check("zoom", {"turn": 90, "way": "out"})
