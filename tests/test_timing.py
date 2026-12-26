import subprocess

import cv2
import numpy as np
import pytest

from pocketmagpie import timing
from pocketmagpie.keys import Key
from pocketmagpie.tools import find_tool


def ramp(first, last, ease="linear", length=1):
    return [Key(at=0, value=first), Key(at=length, value=last, ease=ease)]


def test_a_plain_number_maps_time_as_it_always_did():
    assert timing.clip_time(2, 3) == 6
    assert timing.reel_time(2, 3) == 1.5
    assert timing.retime(2, 10, 30, 30) == "PTS/2"


def test_clip_time_adds_up_the_speed_and_reel_time_undoes_it():
    assert timing.clip_time(ramp(1, 3), 1) == pytest.approx(2)
    assert timing.clip_time(ramp(1, 3, "cubic-in-out", 2), 2) == pytest.approx(4)
    assert timing.clip_time(ramp(1, 3, "hold"), 2) == pytest.approx(1 + 3)
    assert timing.clip_time(ramp(1, 3), 3) == pytest.approx(2 + 2 * 3)
    assert timing.reel_time(ramp(1, 3), 2) == pytest.approx(1)
    assert timing.reel_time(ramp(1, 3), 8) == pytest.approx(3)


def test_the_slowest_speed_of_keys_is_the_lowest_key():
    assert timing.slowest(ramp(1, 3)) == 1


def test_the_expression_is_a_balanced_tree_of_straight_pieces():
    text = timing.retime(ramp(0.25, 1.75, length=4), 0, 120, 30)
    assert text.count("if(lt(T,") == 119
    open_now, deepest = 0, 0
    for letter in text:
        open_now += (letter == "(") - (letter == ")")
        deepest = max(deepest, open_now)
    assert deepest < 40


def test_reel_time_of_a_negative_footage_time_undoes_clip_time():
    speed = ramp(2, 4)
    assert timing.clip_time(speed, timing.reel_time(speed, -1)) == pytest.approx(-1)
    assert timing.reel_time(speed, -1) == pytest.approx(-0.5)


def test_only_pictures_too_large_for_minterpolate_are_made_smaller():
    def made(picture_size):
        return timing.on_reel_frames(
            "PTS/0.5", 30, making=True, picture_size=picture_size
        )

    assert "scale=" not in made((5312, 2988))
    assert "scale=3120:2080:flags=area,minterpolate" in made((6240, 4160))
    assert "scale=4096:2160:flags=area,minterpolate" in made((12288, 6480))
    assert ",scale=6240:4160:flags=lanczos," in made((6240, 4160))


FPS = 30
SIDE = 128


def pictures_on_the_reel(filmed, speed, frames, ticks=15360):
    retimed = timing.retime(speed, 0, frames, FPS)
    made = timing.on_reel_frames(retimed, FPS, making=True, picture_size=(SIDE, SIDE))
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "rawvideo"]
    command += ["-pix_fmt", "gray", "-s", f"{SIDE}x{SIDE}", "-r", str(FPS), "-i", "-"]
    command += ["-vf", f"settb=1/{ticks},{made}null", "-frames:v", str(frames)]
    command += ["-pix_fmt", "gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(
        command, input=filmed.tobytes(), check=True, capture_output=True
    )
    return np.frombuffer(raw.stdout, np.uint8).reshape(-1, SIDE, SIDE)


def moving_texture(pictures):
    noise = np.random.default_rng(1).integers(0, 255, (SIDE, 1000)).astype(np.uint8)
    blurred = cv2.GaussianBlur(noise, (0, 0), 3)
    texture = cv2.normalize(blurred, None, 0, 255, cv2.NORM_MINMAX)
    return np.stack([texture[:, 6 * n : 6 * n + SIDE] for n in range(pictures)])


def distance_to_each_filmed(shown, filmed):
    return np.abs(shown[:, None].astype(int) - filmed[None]).mean(axis=(2, 3))


@pytest.mark.parametrize("ticks", [600, 15360])
def test_the_fast_part_of_a_ramp_shows_filmed_pictures_and_the_slow_part_made_ones(
    ticks,
):
    filmed = moving_texture(120)
    speed = [
        Key(at=0, value=2.6),
        Key(at=1, value=0.5, ease="hold"),
        Key(at=2, value=2.6, ease="hold"),
    ]
    shown = pictures_on_the_reel(filmed, speed, 70, ticks)
    assert len(shown) == 70
    apart = distance_to_each_filmed(shown, filmed)
    is_filmed = apart.min(axis=1) < 1
    assert is_filmed[:29].all() and is_filmed[62:].all()
    assert not is_filmed[32:58].all()
    due = [timing.clip_time(speed, n / FPS) * FPS for n in range(29)]
    assert np.abs(apart.argmin(axis=1)[:29] - due).max() < 0.7


def test_a_ramp_back_to_normal_speed_moves_evenly():
    filmed = moving_texture(80)
    speed = [
        Key(at=0, value=0.5),
        Key(at=1.0333, value=0.5),
        Key(at=1.0667, value=1),
    ]
    shown = pictures_on_the_reel(filmed, speed, 70)[36:]
    changes = np.abs(np.diff(shown.astype(int), axis=0)).mean(axis=(1, 2))
    assert changes.max() < 1.3 * changes.min()


def test_a_fast_shot_that_brakes_at_once_never_lags_behind():
    filmed = moving_texture(120)
    speed = [Key(at=0, value=8), Key(at=0.31, value=0.5, ease="hold")]
    shown = pictures_on_the_reel(filmed, speed, 30)
    nearest = distance_to_each_filmed(shown, filmed).argmin(axis=1)
    due = np.array([timing.clip_time(speed, n / FPS) * FPS for n in range(30)])
    assert np.abs(nearest - due).max() < 1
