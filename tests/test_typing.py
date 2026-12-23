import json
import shutil
import subprocess
from itertools import pairwise

import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, song_and_lengths

from pocketmagpie.assemble import load_revision, revision_path
from pocketmagpie.insets import Rest
from pocketmagpie.sound import Placed
from pocketmagpie.sound.library import add_sound
from pocketmagpie.state import open_folder
from pocketmagpie.tools import find_tool
from pocketmagpie.typing_camera import (
    TypedBurst,
    camera,
    grown,
    keyed_columns,
    taps,
    zoomed,
)
from pocketmagpie.typing_edit import without_earlier
from pocketmagpie.typing_seen import KeyPress, find_bursts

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
        ffmpeg("-f", "lavfi", "-i", "color=s=640x360:d=5:r=30", made / "zz_other.mp4")
        open_folder(made)
        pmag("scan")
        pmag("proxies")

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


def test_typing_in_a_wide_low_window_is_found():
    low = (picture[LINE - 40 : LINE + 60] for picture in recording(keys=10))
    [burst] = bursts(low)
    assert [key.frame for key in burst.keys] == key_frames(10)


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


def typed(first, *places, sent=None, every=6):
    keys = [
        KeyPress(first + number * every, x, y) for number, (x, y) in enumerate(places)
    ]
    return TypedBurst(keys, sent)


def along(y=0.5, first=30, start=0.2, **more):
    return typed(first, *((start + 0.05 * number, y) for number in range(10)), **more)


def test_the_camera_is_there_on_the_first_key_and_back_after_the_hold():
    share = camera([along()], 150, RATE, 0.6)[:, 0]
    last = 30 + 9 * 6
    assert not share[: 30 - 18 + 1].any() and share[30] == 1
    assert share[21] == pytest.approx(0.5, abs=0.01)
    assert (share[30 : last + 12 + 1] == 1).all()
    assert not share[last + 12 + 18 :].any()


def test_the_camera_follows_the_caret():
    track = camera([along()], 150, RATE, 0.6)
    assert (np.diff(track[30:85, 1]) >= 0).all()
    assert track[60, 1] == pytest.approx(0.45, abs=0.02)


def test_the_camera_holds_until_the_line_is_sent():
    share = camera([along(sent=120)], 200, RATE, 0.6)[:, 0]
    assert share[120] == 1 and share[125] < 1


def test_bursts_close_together_are_glided_across_and_far_ones_are_not():
    near = camera([along(), along(y=0.7, first=130)], 300, RATE, 0.6)
    assert (near[84:130, 0] == 1).all()
    assert (np.diff(near[84:140, 2]) >= 0).all() and near[140, 2] == pytest.approx(0.7)
    far = camera([along(), along(first=200)], 300, RATE, 0.6)
    assert far[150, 0] == 0


def test_a_zoomed_shot_never_shows_past_its_picture():
    corner = typed(30, *[(1.0, 0.0)] * 6)
    zoom, x, y = zoomed(camera([corner], 120, RATE, 0.6), 2).T
    assert (zoom[0], x[0], y[0]) == (1, 0.5, 0.5)
    assert (zoom[40], x[40], y[40]) == (2, 0.75, 0.25)
    assert (np.abs(x - 0.5) <= 0.5 - 0.5 / zoom + 1e-9).all()


def test_a_grown_inset_covers_the_width_and_floats_its_caret_to_the_middle():
    edge = typed(30, *[(1.0, 0.0)] * 6)
    rest = Rest(x=0.5, y=0.4, scale=1)
    x, y, scale = grown(camera([edge], 120, RATE, 0.6), rest, (0.9, 0.4), 2).T
    assert (x[0], y[0], scale[0]) == (0.5, 0.4, 1)
    assert scale[40] == 2
    assert x[40] == pytest.approx(1 - 0.9)
    assert y[40] == pytest.approx(0.9)
    tall = grown(camera([edge], 120, RATE, 0.6), rest, (0.9, 1), 2)
    assert tall[40, 1] == pytest.approx(1)


def test_a_track_becomes_few_keys_that_stay_on_it():
    track = zoomed(camera([along()], 150, RATE, 0.6), 2)
    zoom, _, _ = keyed_columns(track, 30, RATE)
    assert len(zoom) < 50
    assert (zoom[0].at, zoom[-1].at) == (1, round(179 / RATE, 6))
    times, amounts = [key.at for key in zoom], [key.value for key in zoom]
    on_frames = np.interp((30 + np.arange(150)) / RATE, times, amounts)
    assert np.abs(on_frames - track[:, 0]).max() < 0.01


def test_taps_are_one_a_frame_never_the_same_twice_and_a_little_uneven():
    found = taps([10, 14, 14, 20, 26, 32], ["a", "b", "c"], -6, RATE)
    assert [use.at for use in found] == [
        round(frame / RATE, 6) for frame in (10, 14, 20, 26, 32)
    ]
    assert all(one.sound != next_.sound for one, next_ in pairwise(found))
    assert all(-10 <= use.volume <= -6 and use.align == "peak" for use in found)
    assert len({use.volume for use in found}) > 1
    assert taps([10, 14, 14, 20, 26, 32], ["a", "b", "c"], -6, RATE) == found


def build(folder, monkeypatch, **more):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    song_and_lengths(folder)
    shot = {"clip": "c001", "in": 0, "until": 4}
    pmag("build", json.dumps({"clips": [shot | more.pop("shot", {})]} | more))


@pytest.fixture
def library_of_taps(tmp_path):
    for name in ("tap_a", "tap_b", "bell"):
        source = tmp_path / f"{name}.wav"
        ffmpeg("-f", "lavfi", "-i", "sine=d=0.05", source)
        add_sound(source, name, licence=None, credit=None, cleared=True)


LEFT_OF_THE_PICTURE = {"reels_vertical": {"x": 0, "y": 0.5}}
TYPED_ALONE = [round(at / RATE, 6) for at in key_frames(10)]


def test_a_clip_is_zoomed_on_its_typing_with_a_tap_for_each_key(
    screen_clip, library_of_taps, monkeypatch
):
    build(screen_clip, monkeypatch, shot={"crops": LEFT_OF_THE_PICTURE})
    arguments = ["edit", "typing", 1, "--taps", "tap_a,,tap_b,", "--volume", -6]
    pmag(*arguments)
    done = pmag(*arguments)
    assert done["taps"] == 10
    assert done["bursts"] == [{"from": 1, "to": 2.2, "sent": None}]
    cut = load_revision(screen_clip)
    [frame] = cut.clips[0].moves
    assert frame.move == "frame"
    assert max(key["value"] for key in frame.settings["zoom"]) == 2
    assert [use.at for use in cut.sounds] == [
        round(at / RATE, 6) for at in key_frames(10)
    ]


BOX = {"width": 0.9, "height": 0.3, "y": 0.4}


def screen_inset(start=0, **more):
    times = {"clip": "c001", "in": 0, "from": start, "to": 4}
    return times | {"box": BOX} | more


def over_another_clip(folder, monkeypatch, **more):
    build(folder, monkeypatch, shot={"clip": "c002"}, **more)


@pytest.mark.parametrize("first", [{}, {"in": 1, "from": 1}], ids=["before", "on_key"])
def test_an_inset_grows_on_its_typing_the_same_every_time(
    screen_clip, monkeypatch, first
):
    over_another_clip(screen_clip, monkeypatch, insets=[screen_inset() | first])
    boxes = []
    for _ in range(3):
        pmag("edit", "typing", 1, "--inset")
        boxes.append(load_revision(screen_clip).insets[0].box)
    assert boxes[0] == boxes[1] == boxes[2]
    scale = [key.value for key in boxes[0].scale]
    assert (max(scale), scale[-1]) == (2, 1)
    assert boxes[0].rest == Rest(x=0.5, y=0.4, scale=1)
    printed = pmag("build")
    assert printed["insets"][0]["box"]["rest"] == {"x": 0.5, "y": 0.4, "scale": 1}
    pmag("build", json.dumps(printed))
    assert load_revision(screen_clip).insets[0].box == boxes[0]
    cut = load_revision(screen_clip)
    assert cut.clips[0].moves == [] and cut.sounds == []


def test_an_inset_that_already_moves_is_refused(screen_clip, monkeypatch):
    keys = [{"at": 0, "value": 0.5}, {"at": 0.5, "value": 1}]
    moving = screen_inset(box=BOX | {"scale": keys})
    over_another_clip(screen_clip, monkeypatch, insets=[moving])
    refused = fails("edit", "typing", 1, "--inset")
    assert "Fix: give the entrance an inset of its own" in refused


def test_an_inset_that_is_turned_is_refused(screen_clip, monkeypatch):
    turned = screen_inset(box=BOX | {"rotation": 10})
    over_another_clip(screen_clip, monkeypatch, insets=[turned])
    assert "has rotation" in fails("edit", "typing", 1, "--inset")


def test_an_inset_whose_matte_lies_over_the_frame_is_refused(screen_clip, monkeypatch):
    matted = screen_inset(matte={"matte": "string"}, matte_over="frame")
    over_another_clip(screen_clip, monkeypatch, insets=[matted])
    assert "has matte_over frame" in fails("edit", "typing", 1, "--inset")


def test_taps_of_an_earlier_run_go_and_a_hand_placed_sound_stays(
    screen_clip, library_of_taps, monkeypatch
):
    by_hand = {"sound": "tap_a", "at": 1.5}
    over_another_clip(
        screen_clip, monkeypatch, insets=[screen_inset()], sounds=[by_hand]
    )
    pmag("edit", "typing", 1, "--inset", "--taps", "tap_a,tap_b")
    pmag("edit", "typing", 1, "--inset", "--taps", "bell")
    heard = pmag("build")["sounds"]
    assert [use for use in heard if "typing_of" not in use] == [by_hand]
    assert {use["sound"] for use in heard if use.get("typing_of") == "c001"} == {"bell"}
    assert len(heard) == 11
    pmag("build", json.dumps({"insets": [screen_inset(1.5)]}))
    pmag("edit", "typing", 1, "--inset", "--taps", "bell")
    sounds = load_revision(screen_clip).sounds
    assert len(sounds) == 11
    assert all(use.at >= 2.5 for use in sounds if use.typing_of)


def test_only_taps_of_another_use_or_clip_in_the_cut_are_left():
    def tap(at, of="c001"):
        return Placed(sound="bell", at=at, typing_of=of)

    here, elsewhere, nowhere = tap(1), tap(3), tap(5)
    others = [tap(5, "c002"), tap(5, None)]
    placed = [here, elsewhere, nowhere, *others, tap(5, "c009")]
    spans = [range(60), range(60, 120)]
    kept = without_earlier(placed, "c001", range(60), spans, {"c001", "c002"}, RATE)
    assert kept == [elsewhere, *others]


def test_taps_of_an_assembled_shot_stay_when_another_clip_is_zoomed(
    screen_clip, library_of_taps, monkeypatch
):
    other = {"sound": "tap_a", "at": 0.5, "typing_of": "c002"}
    over_another_clip(screen_clip, monkeypatch, insets=[screen_inset()], sounds=[other])
    cut = load_revision(screen_clip)
    cut.clips[0].shot = "c002_w01"
    cut.save(revision_path(screen_clip, cut))
    pmag("edit", "typing", 1, "--inset", "--taps", "bell")
    assert other in pmag("build")["sounds"]


def test_no_taps_stay_in_an_entrance_that_shows_no_typing(
    screen_clip, library_of_taps, monkeypatch
):
    def entrance_and_window(later):
        window = screen_inset(later)
        entrance = {**window, "to": window["from"]}
        entrance["from"] = window["from"] - 0.6
        return [entrance, window]

    over_another_clip(screen_clip, monkeypatch, insets=entrance_and_window(1))
    pmag("edit", "typing", 2, "--inset", "--taps", "bell")
    pmag("build", json.dumps({"insets": entrance_and_window(2.6)}))
    pmag("edit", "typing", 2, "--inset", "--taps", "bell", "--enter", "")
    assert all(use.at > 2.6 for use in load_revision(screen_clip).sounds)


@pytest.mark.parametrize("volume", [25, "nan"])
def test_a_volume_out_of_range_is_refused(screen_clip, monkeypatch, volume):
    build(screen_clip, monkeypatch)
    refused = fails("edit", "typing", 1, "--volume", volume)
    assert f"--volume {volume} can't be used. Fix:" in refused


def test_only_the_typing_in_the_shown_part_is_followed(
    screen_clip, library_of_taps, monkeypatch
):
    build(screen_clip, monkeypatch, shot={"crops": {"reels_vertical": {"x": 0.35}}})
    assert pmag("edit", "typing", 1, "--taps", "bell")["taps"] == 5


def test_typing_outside_the_shown_part_is_refused(screen_clip, monkeypatch):
    build(screen_clip, monkeypatch)
    refused = fails("edit", "typing", 1)
    assert "No typing" in refused and "crop" in refused and "--inset" in refused


def test_what_typing_cannot_follow_is_refused_with_a_fix(screen_clip, monkeypatch):
    build(screen_clip, monkeypatch)
    assert "--zoom 1 can't be used. Fix:" in fails("edit", "typing", 1, "--zoom", 1)
    pmag("set", "formats=reels_vertical,landscape_1080")
    assert "one format" in fails("edit", "typing", 1)


@pytest.mark.parametrize(
    "shot, said",
    [({"freeze": True}, "is frozen"), ({"in": 3.5, "until": 1}, "No typing")],
)
def test_a_clip_without_typing_to_follow_is_refused(
    screen_clip, monkeypatch, shot, said
):
    build(screen_clip, monkeypatch, shot=shot)
    refused = fails("edit", "typing", 1)
    assert said in refused and "Fix:" in refused
