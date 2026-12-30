import json
import re
import shutil

import cv2
import numpy as np
import pytest
from contracts.checks import rgb_frames
from helpers import CLICKS, ffmpeg, pmag
from test_steady import scan_with_proxies

from pocketmagpie import render
from pocketmagpie.assemble import load_revision
from pocketmagpie.layers import line_snapping
from pocketmagpie.scan import library
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import encode_frames
from pocketmagpie.transitions import Then, Window, graph
from pocketmagpie.transitions import open_along_lines as transition_module
from pocketmagpie.windows import window_frames

FPS = 10
WIDTH, HEIGHT = 90, 160
LENGTH = 1.6
RED, BLUE = (254, 0, 0), (0, 0, 254)
CENTRE = [0.5, 0.5]
UP_RIGHT_DOWN_LEFT = [
    [[0.5, 0.44], [0.5, 0.0]],
    [[0.6, 0.5], [1.0, 0.5]],
    [[0.5, 0.56], [0.5, 1.0]],
    [[0.4, 0.5], [0.0, 0.5]],
]
TOP_RIGHT, BOTTOM_RIGHT, BOTTOM_LEFT, TOP_LEFT = (
    (0.75, 0.25),
    (0.75, 0.75),
    (0.25, 0.75),
    (0.25, 0.25),
)
FLOOR = [[0.0, 0.8], [1.0, 0.8], [1.0, 1.0], [0.0, 1.0]]
PLAIN = {
    "centre": CENTRE,
    "lines": UP_RIGHT_DOWN_LEFT,
    "opens": [0.5, 1.0, 1.0, 1.0],
    "opens_in": 0.2,
    "lines_lit": 0.4,
    "snap": False,
}


def drawn(
    settings, size=(WIDTH, HEIGHT), fps=FPS, cache=None, next_shot=None, **window
):
    width, height = size
    frames = round(LENGTH * fps)
    on = Window(width, height, fps, frames, cache, **window)
    then = Then(transition="open_along_lines", length=LENGTH, settings=settings)
    chains = [
        f"color=c={colour}:s={width}x{height}:r={fps},{drawing}format=gbrp,"
        f"trim=end_frame={frames}[{name}]"
        for name, colour, drawing in (
            ("a", "red", ""),
            ("b", *(next_shot or ("blue", ""))),
        )
    ]
    graph_text = f"{';'.join(chains)};{graph(then, on)}[out]"
    command = ["-filter_complex", graph_text, "-map", "[out]"]
    return rgb_frames(command, width, height).astype(int)


def at(frames, seconds, place, fps=FPS):
    height, width = frames.shape[1:3]
    return frames[round(seconds * fps), int(place[1] * height), int(place[0] * width)]


def is_next(pixel):
    return pixel[2] > 200 and pixel[0] < 60


def is_before(pixel):
    return pixel[0] > 200 and pixel[2] < 60


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    return drawn(PLAIN, cache=tmp_path_factory.mktemp("plain"))


def test_the_first_frame_is_the_shot_before_and_the_last_the_next(plain):
    assert len(plain) == round(LENGTH * FPS)
    assert (np.abs(plain[0] - RED) <= 3).all()
    assert (np.abs(plain[-1] - BLUE) <= 3).all()


def test_an_area_opens_after_its_second_while_its_neighbours_wait(plain):
    assert is_before(at(plain, 0.45, TOP_RIGHT))
    assert is_next(at(plain, 0.8, TOP_RIGHT))
    for waiting in (BOTTOM_RIGHT, BOTTOM_LEFT, TOP_LEFT):
        assert is_before(at(plain, 0.8, waiting))


def test_light_runs_outwards_along_the_lines_and_shows_nowhere_far(plain):
    near, far = (0.5, 0.35), (0.5, 0.05)
    green = plain[..., 1]
    assert at(green, 0.2, near) > 80
    assert at(green, 0.2, far) < 8
    assert at(green, 0.4, far) > 80
    assert at(green, 0.4, TOP_RIGHT) < 8


def test_the_light_at_the_centre_glares_first_and_is_gone_when_all_is_open(tmp_path):
    settings = PLAIN | {"light_at_centre": 1, "opens": 0.6, "lines_stay": 0}
    frames = drawn(settings, cache=tmp_path)
    green = frames[..., 1]
    corner, beside_centre = (0.05, 0.05), (0.53, 0.52)
    assert at(green, 0, corner) > 60
    assert at(green, 0, beside_centre) > 180
    assert at(green, 0.35, corner) < 15
    assert at(green, 0.35, beside_centre) > 180
    assert (np.abs(at(frames, 0.9, (0.5, 0.5)) - BLUE) <= 8).all()


def test_what_stays_is_lit_less_by_the_light_at_the_centre(tmp_path):
    floor = [[0.0, 0.5], [1.0, 0.5], [1.0, 1.0], [0.0, 1.0]]
    settings = PLAIN | {"light_at_centre": 1, "stays": floor, "flies_from": 1.2}
    frames = drawn(settings | {"centre": [0.5, 0.45]}, cache=tmp_path)
    above, below = (0.56, 0.36), (0.56, 0.54)
    assert at(frames, 0.35, above)[1] > at(frames, 0.35, below)[1] + 20


DARK_BOX = "drawbox=x=0:y=0:w=iw:h=ih/4:c=black:t=fill,"


@pytest.mark.parametrize("behind", [0, 1])
def test_light_of_the_lines_goes_behind_what_is_dark_in_the_next_shot(tmp_path, behind):
    settings = PLAIN | {
        "opens": 0.6,
        "lines_stay": 2,
        "behind_dark_things": behind,
        "line": 0.012,
    }
    frames = drawn(settings, cache=tmp_path, next_shot=("0x808080", DARK_BOX))
    green = frames[..., 1]
    over_the_box, under_the_box = (0.5, 0.1), (0.5, 0.35)
    assert at(green, 0.5, over_the_box) > 120
    assert at(green, 1.1, under_the_box) > 190
    if behind:
        assert at(green, 1.1, over_the_box) < 40
    else:
        assert at(green, 1.1, over_the_box) > 150


def test_shot_a_starts_darker_and_comes_to_its_light_from_the_centre_out(tmp_path):
    settings = PLAIN | {"starts_dark": 0.6, "opens": [0.0, 1.0, 1.0, 1.0]}
    frames = drawn(settings, cache=tmp_path)
    red = frames[..., 0]
    near_the_centre, far = (0.4, 0.42), (0.05, 0.95)
    assert 80 < at(red, 0, far) < 125
    assert at(red, 0.27, near_the_centre) > at(red, 0.27, far) + 40
    assert at(red, 0.6, far) > 245
    assert is_next(at(frames, 0.3, TOP_RIGHT))


def test_the_openings_light_keeps_off_the_edge_of_what_stays(tmp_path):
    floor = [[0.0, 0.6], [1.0, 0.6], [1.0, 1.0], [0.0, 1.0]]
    opening = [[0.3, 0.3], [0.7, 0.3], [0.7, 0.6], [0.3, 0.6]]
    settings = PLAIN | {"opening": opening, "stays": floor, "opens": 0.5}
    settings |= {"lines_stay": 3, "flies_from": 1.2, "line": 0.012}
    frames = drawn(settings, size=(360, 640), cache=tmp_path)
    green = frames[..., 1]
    assert at(green, 1.1, (0.3, 0.45)) > 150
    for above_the_edge in (0.575, 0.585, 0.595):
        assert at(green, 1.1, (0.4, above_the_edge)) < 40


DIAGONAL_LINES = [
    [[0.55, 0.44], [0.65, 0.0]],
    [[0.5, 0.56], [0.5, 1.0]],
    [[0.4, 0.5], [0.0, 0.5]],
]
FLYING = PLAIN | {
    "lines": DIAGONAL_LINES,
    "opens": 0.5,
    "lines_stay": 3,
    "flies_from": 0.9,
}


def test_in_the_flight_the_lines_grow_without_turning_whiter(tmp_path):
    frames = drawn(FLYING | {"line": 0.008}, size=(360, 640), cache=tmp_path)

    def brightest(seconds, channel):
        return int(frames[round(seconds * FPS), 100:200, 200:, channel].max())

    assert 0.6 * brightest(0.85, 1) < brightest(1.2, 1) < brightest(0.85, 1) - 8


def test_in_the_flight_a_slanted_line_shows_no_stair_steps(tmp_path):
    floor = [[0.0, 0.58], [1.0, 0.58], [1.0, 1.0], [0.0, 1.0]]
    settings = FLYING | {"stays": floor, "line": 0.002, "glow": 0}
    frames = drawn(settings, size=(720, 1280), cache=tmp_path)
    shown = frames[round(1.33 * FPS), :, :, 1]
    peaks = shown[1280 // 8 : 1280 // 4, 360:].max(axis=1)
    assert peaks.mean() > 100
    assert peaks.std() < 0.05 * peaks.mean()


def test_the_opening_is_rounded_where_it_bends_gently_and_sharp_at_a_corner():
    angles = np.linspace(np.pi, 2 * np.pi, 7)
    arch = np.column_stack([np.cos(angles), np.sin(angles)]) * 100
    outline = np.vstack([arch, [[100, 100], [-100, 100]]])
    rounded = transition_module._gentle_corners_rounded(outline)
    assert len(rounded) > 4 * len(outline)
    assert [100, 100] in rounded.tolist()
    assert np.abs(np.hypot(*rounded[rounded[:, 1] < -20].T) - 100).max() < 4


def lit_across(frames, seconds, row=0.2):
    green = frames[round(seconds * FPS), int(row * frames.shape[1]), :, 1]
    return int((green > 60).sum())


def test_in_the_flight_the_lines_stay_lit_and_grow_thicker(tmp_path):
    settings = PLAIN | {"lines": UP_RIGHT_DOWN_LEFT[:3], "opens": 0.5}
    settings |= {"lines_stay": 3, "flies_from": 0.9, "line": 0.008}
    frames = drawn(settings, size=(360, 640), cache=tmp_path)
    assert lit_across(frames, 1.3) > 1.15 * lit_across(frames, 0.85)
    assert lit_across(frames, 1.5) == 0


def test_lines_given_out_of_order_are_sorted_clockwise_from_the_first(tmp_path):
    top, right, bottom, left = UP_RIGHT_DOWN_LEFT
    frames = drawn(PLAIN | {"lines": [top, left, right, bottom]}, cache=tmp_path)
    assert is_next(at(frames, 0.8, TOP_RIGHT))
    assert is_before(at(frames, 0.8, TOP_LEFT))


def test_what_stays_shows_the_shot_before_until_the_flight(tmp_path):
    settings = PLAIN | {"opens": 0.5, "stays": FLOOR, "flies_from": 1.0}
    frames = drawn(settings, cache=tmp_path)
    on_the_floor = (0.3, 0.9)
    assert is_before(at(frames, 0.95, on_the_floor))
    assert is_next(at(frames, 0.95, BOTTOM_LEFT))
    assert (np.abs(frames[-1] - BLUE) <= 3).all()


def test_what_stays_melts_into_the_next_shot_from_its_edge_as_it_flies(tmp_path):
    flying = PLAIN | {"opens": 0.5, "stays": FLOOR, "flies_from": 0.8}
    kept = drawn(flying, cache=tmp_path)
    melting = drawn(flying | {"stays_melts": 1}, cache=tmp_path)
    assert (melting[round(0.75 * FPS)] == kept[round(0.75 * FPS)]).all()

    def red_at(frames, seconds, down):
        return int(at(frames, seconds, (0.3, down))[0])

    assert red_at(kept, 1.1, 0.9) > 200
    assert red_at(melting, 1.1, 0.9) < red_at(melting, 1.1, 0.99) < 200
    half = drawn(flying | {"stays_melts": 0.5}, cache=tmp_path)
    assert (
        red_at(melting, 1.1, 0.95) + 20
        < red_at(half, 1.1, 0.95)
        < red_at(kept, 1.1, 0.95) - 20
    )


def test_no_light_shows_where_what_stays_has_melted(tmp_path):
    opening = [[0.4, 0.45], [0.6, 0.45], [0.6, 0.7], [0.4, 0.7]]
    floor = [[0.0, 0.62], [1.0, 0.62], [1.0, 1.0], [0.0, 1.0]]
    settings = PLAIN | {"lines": UP_RIGHT_DOWN_LEFT[:2], "opens": 0.5, "glow": 0}
    settings |= {"opening": opening, "stays": floor, "stays_melts": 1}
    settings |= {"lines_stay": 3, "flies_from": 0.8, "line": 0.01}
    frames = drawn(settings, size=(360, 640), cache=tmp_path)
    below_the_floors_edge = frames[round(1.2 * FPS), int(0.8 * 640) :, :, 1]
    assert below_the_floors_edge.max() < 20


def test_a_line_fades_out_softly_where_what_stays_has_melted(tmp_path):
    floor = [[0.0, 0.62], [1.0, 0.62], [1.0, 1.0], [0.0, 1.0]]
    settings = PLAIN | {"opens": 0.5, "stays": floor, "stays_melts": 1, "glow": 0}
    settings |= {"lines_stay": 3, "flies_from": 0.8, "line": 0.01}
    frames = drawn(settings, size=(360, 640), cache=tmp_path)
    down_the_line = frames[round(1.2 * FPS), 320:, 150:210, 1].max(axis=1).astype(int)
    after_its_start = down_the_line[down_the_line.argmax() :]
    assert after_its_start[0] > 100
    assert after_its_start[-1] == 0
    assert np.abs(np.diff(after_its_start)).max() < 0.1 * after_its_start[0]


def test_another_size_and_frame_rate_opens_the_same_places(tmp_path, plain):
    fps = 25
    other = drawn(PLAIN, size=(180, 320), fps=fps, cache=tmp_path)
    for seconds in (0.2, 0.8, 1.4):
        shown = other[round(seconds * fps)].astype(np.float32)
        shrunk = cv2.resize(shown, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA)
        assert np.abs(shrunk - plain[round(seconds * FPS)]).mean() < 6


@pytest.mark.parametrize(
    ("changed", "said"),
    [
        ({"opens": [0.5, 0.6]}, "4 areas.*Fix: "),
        ({"opens": 1.5}, "Fix: "),
        ({"flies_from": 1.55}, "Fix: "),
        ({"stays": [[0.3, 0.3], [0.7, 0.3], [0.7, 0.7], [0.3, 0.7]]}, "Fix: "),
    ],
    ids=["count", "too-late", "no-flight", "stays-over-centre"],
)
def test_what_cannot_be_drawn_is_refused_with_a_fix(tmp_path, changed, said):
    with pytest.raises(UserError, match=f"(?s){said}"):
        drawn(PLAIN | changed, cache=tmp_path)


def picture_with_a_line(level, width=360, height=640, across=0.5):
    grey = np.full((height, width), 128, np.uint8)
    if level is not None:
        thick = max(2, round(height * 0.004))
        x = round(across * width - thick / 2)
        grey[:, x : x + thick] = level
    return grey


ONE_PERCENT_OFF = [[0.5 + 0.01 * 16 / 9, 0.1], [0.5 + 0.01 * 16 / 9, 0.9]]


def snapped_across(grey, line=ONE_PERCENT_OFF):
    [found] = line_snapping.snapped_to_lines(grey, [line])
    return np.array([x for x, _ in found])


@pytest.mark.parametrize("level", [30, 230], ids=["dark", "bright"])
def test_snap_pulls_a_line_that_is_off_onto_a_drawn_one(level):
    across = snapped_across(picture_with_a_line(level))
    assert np.abs(across[3:-3] - 0.5).max() * 360 / 640 < 0.002


def test_snap_leaves_a_line_alone_on_a_flat_picture():
    [found] = line_snapping.snapped_to_lines(
        picture_with_a_line(None), [ONE_PERCENT_OFF]
    )
    assert found == ONE_PERCENT_OFF


def grain(spread, size=(640, 360)):
    return np.random.default_rng(7).normal(0, spread, size)


def test_snap_pulls_onto_a_faint_line_that_runs_the_whole_way():
    faint = picture_with_a_line(123) + grain(3)
    across = snapped_across(np.clip(faint, 0, 255).astype(np.uint8))
    assert np.abs(across[3:-3] - 0.5).max() * 360 / 640 < 0.003


@pytest.mark.parametrize("spread", [4, 12, 30])
def test_snap_leaves_a_line_alone_on_grain(spread):
    grainy = np.clip(128 + grain(spread), 0, 255).astype(np.uint8)
    [found] = line_snapping.snapped_to_lines(grainy, [ONE_PERCENT_OFF])
    assert found == ONE_PERCENT_OFF


def test_snap_finds_the_same_line_at_two_sizes():
    small = snapped_across(picture_with_a_line(30))
    large = snapped_across(picture_with_a_line(30, width=1080, height=1920))
    assert np.abs(small - large).max() * 9 / 16 < 0.002


def test_the_join_snaps_to_the_still_of_its_first_frame(tmp_path, monkeypatch):
    still = tmp_path / "still.mkv"
    encode_frames([picture_with_a_line(30).tobytes()], (360, 640), FPS, still)
    seen = []
    snapped = line_snapping.snapped_to_lines

    def recorded(grey, lines):
        seen.append(snapped(grey, lines))
        return seen[-1]

    monkeypatch.setattr(line_snapping, "snapped_to_lines", recorded)
    line = [[0.5 + 0.01 * 16 / 9, 0.45], [0.5 + 0.01 * 16 / 9, 0.0]]
    settings = PLAIN | {"snap": True, "lines": [line, *UP_RIGHT_DOWN_LEFT[1:]]}
    drawn(settings, size=(360, 640), cache=tmp_path, grey_first_frame=lambda _: still)
    assert abs(seen[0][0][10][0] - 0.5) < 0.004


SOURCE_LINE_ACROSS = 0.4


def clip_with_a_dark_line(path):
    line = f"drawbox=x={round(360 * SOURCE_LINE_ACROSS) - 2}:y=0:w=4:h=640:c=0x101010:t=fill"
    source = f"color=c=0x909090:s=360x640:r={FPS}:d=3,{line}"
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", path)


@pytest.fixture(scope="module")
def lined(shared_template, tmp_path_factory):
    def build(made):
        clip_with_a_dark_line(made / "lined.mp4")
        scan_with_proxies(made, tmp_path_factory.mktemp("home"))

    return shared_template("open-along-lines", build)


def moving_warnings(warnings):
    return [each for each in warnings if "open_along_lines" in each]


def planned_warnings(folder):
    cut = load_revision(folder)
    return render._reel_plan(folder, cut, "reels_vertical", final=False).warnings


def reel_of_the_lined_clip(tmp_path, monkeypatch, lined):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    folder = open_folder(shutil.copytree(lined, tmp_path / "Lined"))
    pmag("song", CLICKS)
    lengths = {file.id: file.video.duration for file in library(folder).files}
    (folder.analysis / "shots.json").write_text(
        json.dumps({"shots": [], "lengths": lengths})
    )
    pmag("set", "look.preset=null")
    return folder


def test_a_built_reel_finds_the_line_of_a_zoomed_shot_where_the_frame_has_it(
    tmp_path, monkeypatch, lined
):
    folder = reel_of_the_lined_clip(tmp_path, monkeypatch, lined)
    in_the_frame = 0.5 + (SOURCE_LINE_ACROSS - 0.5) * 1.1
    given = [[in_the_frame + 0.015, 0.45], [in_the_frame + 0.015, 0.0]]
    join = {
        "transition": "open_along_lines",
        "length": 0.8,
        "settings": {
            "centre": CENTRE,
            "lines": [given, [[0.5, 0.55], [0.5, 1.0]]],
            "opens": 0.3,
            "opens_in": 0.2,
            "lines_lit": 0.2,
        },
    }
    zoom = [{"move": "frame", "settings": {"zoom": 1.1}}]
    held = {"clip": "c001", "in": 0, "until": 1, "freeze": True, "moves": zoom}
    after = {"clip": "c001", "in": 1.5, "until": 2}
    pmag("build", json.dumps({"clips": [held | {"then": join}, after]}))
    seen = []
    snapped = line_snapping.snapped_to_lines

    def recorded(grey, lines):
        seen.append((grey, snapped(grey, lines)))
        return seen[-1][1]

    monkeypatch.setattr(transition_module.line_snapping, "snapped_to_lines", recorded)
    assert not moving_warnings(pmag("render", "--draft")["warnings"])
    grey, lines = seen[0]
    darkest = np.argmin(grey[grey.shape[0] // 4].astype(int)) / grey.shape[1]
    assert abs(darkest - in_the_frame) < 0.01
    across = [x for x, y in lines[0] if 0.1 < y < 0.4]
    assert np.abs(np.array(across) - darkest).max() < 0.006
    moving = held | {"freeze": False, "then": join}
    pmag("build", json.dumps({"clips": [moving, after]}))
    [warned] = moving_warnings(planned_warnings(folder))
    assert "Give it freeze" in warned


@pytest.mark.parametrize("behind", [0, 1])
def test_what_stays_keeps_its_light_whatever_is_dark_in_the_next_shot(tmp_path, behind):
    settings = PLAIN | {"opens": 0.3, "lines_stay": 3, "flies_from": 1.2}
    settings |= {"stays": [[0.0, 0.6], [1.0, 0.6], [1.0, 1.0], [0.0, 1.0]]}
    settings |= {"line": 0.012, "behind_dark_things": behind}
    frames = drawn(settings, cache=tmp_path, next_shot=("black", ""))
    beside_the_line_on_the_floor = (0.53, 0.85)
    assert at(frames, 1.1, beside_the_line_on_the_floor)[1] > 8


SUGGESTED = r"(?:length of at least|flies_from at most|done by) ([0-9.]+)"


def times_at(fps, length, opens=0.5, flies_from=None):
    on = Window(WIDTH, HEIGHT, fps, window_frames(length, fps), None)
    return transition_module._times(on, 4, opens, 0.2, 0.4, flies_from, 0.4, True)


def suggested(fps, length, **given):
    with pytest.raises(UserError) as refused:
        times_at(fps, length, **given)
    return [
        float(each.rstrip(".")) for each in re.findall(SUGGESTED, str(refused.value))
    ]


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
@pytest.mark.parametrize("opens", [0.7, 0.71, 1.013, 1.3333])
def test_a_suggested_length_and_latest_second_are_accepted(fps, opens):
    length, latest = suggested(fps, 0.95, opens=opens)
    times_at(fps, length, opens=opens)
    times_at(fps, 0.95, opens=latest - 0.2)


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
@pytest.mark.parametrize("length", [1.0, 1.29, 1.6])
def test_a_suggested_flies_from_and_its_length_are_accepted(fps, length):
    flies_from, longer = suggested(fps, length, flies_from=1.517)
    times_at(fps, length, flies_from=flies_from)
    times_at(fps, longer, flies_from=1.517)


@pytest.mark.parametrize("fps", [24, 30])
def test_the_suggested_length_covers_all_that_is_late(fps):
    length, _ = suggested(fps, 0.9, opens=[0.7, 0.8, 0.9, 1.1], flies_from=1.6)
    times_at(fps, length, opens=[0.7, 0.8, 0.9, 1.1], flies_from=1.6)


def test_the_core_of_a_pure_colour_burns_near_white_and_black_is_no_light(tmp_path):
    settings = PLAIN | {"line": 0.02, "colour": "#ff0000"}
    frames = drawn(settings, size=(360, 640), cache=tmp_path / "red")
    assert frames[round(0.4 * FPS), : 640 // 3, 170:190, 1].max() > 180
    unlit = drawn(PLAIN | {"colour": "#000000"}, cache=tmp_path / "black")
    assert unlit[round(0.4 * FPS), :, :, 1].max() < 8


def test_repeated_neighbouring_points_change_nothing(tmp_path):
    opening = [[0.3, 0.3], [0.7, 0.3], [0.7, 0.6], [0.3, 0.6]]
    floor = [[0.0, 0.8], [1.0, 0.8], [1.0, 1.0], [0.0, 1.0]]

    def doubled(points):
        return [point for each in points for point in (each, each)]

    once = PLAIN | {"opening": opening, "stays": floor}
    repeated = PLAIN | {
        "lines": [doubled(line) for line in UP_RIGHT_DOWN_LEFT],
        "opening": [*doubled(opening), opening[0]],
        "stays": [*doubled(floor), floor[0]],
    }
    one, other = (
        drawn(each, cache=tmp_path / name)
        for name, each in (("once", once), ("repeated", repeated))
    )
    assert (one == other).all()


@pytest.mark.parametrize(
    "changed",
    [
        {"lines": [[[0.5, 0.4], [0.5, 0.4]], *UP_RIGHT_DOWN_LEFT[1:]]},
        {"opening": [[0.3, 0.3], [0.7, 0.3], [0.3, 0.3]]},
    ],
    ids=["line", "outline"],
)
def test_too_few_different_points_are_refused_with_a_fix(tmp_path, changed):
    with pytest.raises(UserError, match="Fix: "):
        drawn(PLAIN | changed, cache=tmp_path)


@pytest.mark.parametrize(
    ("moves", "warns"),
    [
        ([{"move": "shake", "settings": {"amount": 0.02}}], True),
        ([{"move": "frame", "settings": {"zoom": [[0, 1], [1, 1.2]]}}], True),
        ([{"move": "frame", "settings": {"zoom": [[0, 1], [0.5, 1.2]]}}], False),
        ([{"move": "frame", "settings": {"zoom": 1.2}}], False),
    ],
    ids=["shake", "keys-in-the-join", "keys-before-the-join", "still-zoom"],
)
def test_a_held_shot_that_a_move_moves_in_the_join_is_warned_of(
    tmp_path, monkeypatch, lined, moves, warns
):
    folder = reel_of_the_lined_clip(tmp_path, monkeypatch, lined)
    for each in moves:
        settings = each["settings"]
        if isinstance(settings.get("zoom"), list):
            settings["zoom"] = [{"at": at, "value": to} for at, to in settings["zoom"]]
    join = {
        "transition": "open_along_lines",
        "length": 0.8,
        "align": "before",
        "settings": PLAIN | {"opens": 0.3, "lines_lit": 0.2},
    }
    held = {"clip": "c001", "in": 0, "until": 1.4, "freeze": True, "moves": moves}
    after = {"clip": "c001", "in": 1.5, "until": 2}
    pmag("build", json.dumps({"clips": [held | {"then": join}, after]}))
    warned = moving_warnings(planned_warnings(folder))
    assert [("end it before the join" in each) for each in warned] == [True] * warns
