import json
import shutil

import cv2
import numpy as np
import pytest
from contracts.checks import rgb_frames
from helpers import CLICKS, ffmpeg, pmag
from test_steady import scan_with_proxies

from pocketmagpie.layers import line_snapping
from pocketmagpie.scan import library
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import encode_frames
from pocketmagpie.transitions import Then, Window, graph
from pocketmagpie.transitions import open_along_lines as transition_module

FPS = 30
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


def drawn(settings, size=(WIDTH, HEIGHT), fps=FPS, cache=None, **window):
    width, height = size
    frames = round(LENGTH * fps)
    on = Window(width, height, fps, frames, cache, **window)
    then = Then(transition="open_along_lines", length=LENGTH, settings=settings)
    chains = [
        f"color=c={colour}:s={width}x{height}:r={fps},format=gbrp,"
        f"trim=end_frame={frames}[{name}]"
        for name, colour in (("a", "red"), ("b", "blue"))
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


@pytest.mark.parametrize(
    ("size", "fps"), [((180, 320), FPS), ((90, 160), 25), ((90, 160), 60)]
)
def test_another_size_or_frame_rate_opens_the_same_places(tmp_path, plain, size, fps):
    other = drawn(PLAIN, size=size, fps=fps, cache=tmp_path)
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


def moving_warnings(rendered):
    return [each for each in rendered["warnings"] if "open_along_lines" in each]


def test_a_built_reel_finds_the_line_of_a_zoomed_shot_where_the_frame_has_it(
    tmp_path, monkeypatch, lined
):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    folder = open_folder(shutil.copytree(lined, tmp_path / "Lined"))
    pmag("song", CLICKS)
    lengths = {file.id: file.video.duration for file in library(folder).files}
    (folder.analysis / "shots.json").write_text(
        json.dumps({"shots": [], "lengths": lengths})
    )
    pmag("set", "look.preset=null")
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
    assert not moving_warnings(pmag("render", "--draft"))
    grey, lines = seen[0]
    darkest = np.argmin(grey[grey.shape[0] // 4].astype(int)) / grey.shape[1]
    assert abs(darkest - in_the_frame) < 0.01
    across = [x for x, y in lines[0] if 0.1 < y < 0.4]
    assert np.abs(np.array(across) - darkest).max() < 0.006
    moving = held | {"freeze": False, "then": join}
    pmag("build", json.dumps({"clips": [moving, after]}))
    [warned] = moving_warnings(pmag("render", "--draft"))
    assert "Give it freeze" in warned
