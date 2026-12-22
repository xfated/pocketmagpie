import shutil
import subprocess

import numpy as np
import pytest
from helpers import pmag

from pocketmagpie.state import open_folder
from pocketmagpie.tools import find_tool
from pocketmagpie.typing_seen import find_bursts

RATE = 30
WIDE, HIGH = 640, 360
CELL_WIDE, CELL_HIGH = 12, 24
LEFT, LINE = 40, 200
BACKGROUND, INK, CURSOR = 20, 220, 180
FIRST_KEY, KEY_EVERY, BLINK = 30, 4, 15


def screen():
    return np.full((HIGH, WIDE), BACKGROUND, np.uint8)


def glyph(picture, column, top=LINE, left=LEFT):
    x = left + column * CELL_WIDE
    picture[top + 5 : top + 20, x + 2 : x + 10] = INK
    picture[top + 9 : top + 14, x + 4 : x + 7 + column % 3] = BACKGROUND


def cursor(picture, column, top=LINE):
    x = LEFT + column * CELL_WIDE
    picture[top : top + CELL_HIGH, x : x + CELL_WIDE] = CURSOR


def typed_by(frame, keys):
    return min(max(0, (frame - FIRST_KEY) // KEY_EVERY + 1), keys)


def blinks(frame, keys):
    typing = FIRST_KEY <= frame < FIRST_KEY + keys * KEY_EVERY
    return typing or frame // BLINK % 2 == 0


def recording(
    keys=10, frames=150, *, cleared=None, per_line=99, steady=False, more=None
):
    for frame in range(frames):
        picture = screen()
        typed = 0 if cleared is not None and frame >= cleared else typed_by(frame, keys)
        for number in range(typed):
            glyph(picture, number % per_line, LINE + number // per_line * 30)
        if steady or blinks(frame, keys):
            cursor(picture, typed % per_line, LINE + typed // per_line * 30)
        if more:
            more(picture, frame)
        yield picture


def bursts(pictures):
    return find_bursts(pictures, RATE)


def key_frames(keys):
    return [FIRST_KEY + number * KEY_EVERY for number in range(keys)]


def film(path, pictures):
    raw = ["-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{WIDE}x{HIGH}"]
    command = [find_tool("ffmpeg"), "-v", "error", *raw, "-r", str(RATE), "-i", "-"]
    data = b"".join(picture.tobytes() for picture in pictures)
    subprocess.run([*command, "-pix_fmt", "yuv420p", path], input=data, check=True)


@pytest.fixture(scope="module")
def filmed(shared_template):
    def build(made):
        film(made / "screen.mp4", recording(keys=10))
        folder = open_folder(made)
        pmag("scan")
        pmag("proxies")
        assert folder

    return shared_template("typing", build)


@pytest.fixture
def screen_clip(tmp_path, filmed):
    return open_folder(shutil.copytree(filmed, tmp_path / "Screen"))


def test_typing_is_one_burst_with_a_key_on_the_frame_each_character_appears():
    [burst] = bursts(recording(keys=10))
    assert [key.frame for key in burst.keys] == key_frames(10)
    assert [key.x for key in burst.keys] == [
        LEFT + (column + 2) * CELL_WIDE for column in range(10)
    ]
    assert {key.y for key in burst.keys} == {LINE + CELL_HIGH / 2}
    assert burst.sent is None


def test_a_cursor_that_does_not_blink_loses_no_key():
    [burst] = bursts(recording(keys=8, steady=True))
    assert [key.frame for key in burst.keys] == key_frames(8)


def test_a_wrapped_line_carries_the_burst_on():
    [burst] = bursts(recording(keys=14, per_line=8))
    assert [key.frame for key in burst.keys] == key_frames(14)
    assert burst.keys[-1].y == LINE + 30 + CELL_HIGH / 2


def test_sent_is_the_frame_the_typed_line_is_cleared():
    [burst] = bursts(recording(keys=10, cleared=90))
    assert burst.sent == 90
    assert len(burst.keys) == 10


def test_a_reply_that_streams_in_words_is_not_typing():
    def words(frame):
        picture = screen()
        for number in range(min(frame // 5, 10)):
            for column in range(number * 4, number * 4 + 3):
                glyph(picture, column)
        return picture

    assert bursts(map(words, range(90))) == []


def test_a_scrolling_page_is_not_typing():
    def page(frame):
        picture = screen()
        for row in range(12):
            for column in range((row * 7 + 5) % 30):
                glyph(picture, column, row * 30)
        return np.roll(picture, -frame * 6, axis=0)

    assert bursts(map(page, range(60))) == []


def test_a_spinner_and_a_counter_next_to_the_typing_add_no_keys():
    def spinner(picture, frame):
        picture[100:116, 40:56] = 60 + 30 * (frame // 3 % 5)
        glyph(picture, 3 + frame // 30 % 2, 100, 80)

    [burst] = bursts(recording(keys=10, more=spinner))
    assert [key.frame for key in burst.keys] == key_frames(10)


def test_the_command_prints_the_keys_in_seconds_of_the_clip(screen_clip):
    found = pmag("typing", "c001", "--start", 0.5)
    [burst] = found["typing"]
    assert [key["at"] for key in burst["keys"]] == [
        round(frame / RATE, 6) for frame in key_frames(10)
    ]
    assert burst["keys"][0]["x"] == pytest.approx((LEFT + 2 * CELL_WIDE) / WIDE, 0.02)
    assert (burst["from"], burst["to"]) == (1, 2.2)
