import json
import math
import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import reference, sheets
from pocketmagpie.captions import Segment
from pocketmagpie.cli import _print_reading, app
from pocketmagpie.hard_moves import evenly_drawn
from pocketmagpie.reference import (
    CutOut,
    HeardSound,
    Look,
    Motion,
    OnScreenText,
    PacePart,
    Reading,
    ReferenceShot,
    Rhythm,
    Run,
    SameSong,
    SeenText,
    Transition,
    find_transitions,
    heard_sounds,
    measure,
    pace,
    rhythm,
    shots_between,
)
from pocketmagpie.scan import read_video
from pocketmagpie.song import RATE, song_path
from pocketmagpie.song_place import SongPlace
from pocketmagpie.sound import onsets
from pocketmagpie.sound.onsets import Onset, find_onsets
from pocketmagpie.state import ReferenceSettings, UserError, Word, open_folder
from pocketmagpie.tools import find_tool, one_of_the_frames

FIXTURES = Path(__file__).parent / "synthetic"
FPS = 30
ON_BEAT = ReferenceSettings().on_beat
PLAIN = Look(light=0, contrast=0, saturation=0, warmth=0)


def texture(seed: int, tint: tuple[float, float, float], shift: int = 0) -> np.ndarray:
    grain = np.random.default_rng(seed).integers(40, 215, (9, 40), np.uint8)
    wall = np.kron(grain, np.ones((6, 6), np.uint8))[:, shift : shift + 96]
    return (np.stack([wall] * 3, -1) * np.array(tint)).astype(np.uint8)


def shot(
    seed: int, tint: tuple[float, float, float], frames: int, every: int = 4
) -> list[np.ndarray]:
    return [texture(seed, tint, shift=n // every) for n in range(frames)]


def shots_of(pictures: list[np.ndarray]) -> list[ReferenceShot]:
    stacked = np.stack(pictures)
    measures = measure(stacked)
    made = find_transitions(measures, FPS, ReferenceSettings())
    return shots_between(made, len(pictures) / FPS, stacked, FPS, measures)


def found(pictures: list[np.ndarray]) -> list[tuple[str, float, float]]:
    made = find_transitions(measure(np.stack(pictures)), FPS, ReferenceSettings())
    return [(each.kind, each.start, each.end) for each in made]


WARM, COOL, GREEN = (1, 0.7, 0.4), (0.4, 0.7, 1), (0.5, 1, 0.5)


def test_cuts_mixes_dips_and_flashes_are_told_apart():
    a, d, e = shot(1, WARM, 20), shot(4, WARM, 20), shot(5, COOL, 20)
    b, c = shot(2, COOL, 40, every=20), shot(3, GREEN, 40, every=20)
    mix = [
        ((1 - (k + 1) / 11) * b[30 + k] + (k + 1) / 11 * c[k]).astype(np.uint8)
        for k in range(10)
    ]
    dip = [(c[-1] * level).astype(np.uint8) for level in (0.5, 0.2, 0, 0, 0.2, 0.5)]
    flash = [np.full_like(a[0], 255)] * 2
    pictures = [*a, *b[:30], *mix, *c[10:], *dip, *d, *flash, *e]
    [cut, mix_, dip_, flash_] = found(pictures)
    assert cut == ("cut", 0.667, 0.667)
    assert mix_[0] == "mix" and 1.6 <= mix_[1] < mix_[2] <= 2.0
    assert dip_ == ("dip", 3.0, 3.2)
    assert flash_ == ("flash", 3.867, 3.933)


def test_a_pan_or_a_flash_inside_one_shot_is_no_transition():
    panned = shot(1, WARM, 60, every=1)
    lit = [(frame * 1.6).clip(0, 255).astype(np.uint8) for frame in panned[30:32]]
    assert found(panned) == []
    assert found([*panned[:30], *lit, *panned[32:]]) == []


def test_a_cut_between_shots_of_the_same_colours_is_found():
    assert found([*shot(1, WARM, 20), *shot(2, WARM, 20)]) == [("cut", 0.667, 0.667)]


def test_a_cut_between_still_pictures_is_found():
    for second in (COOL, WARM):
        stills = [texture(1, WARM)] * 20 + [texture(2, second)] * 20
        assert found(stills) == [("cut", 0.667, 0.667)]


def test_windows_over_a_change_come_farthest_first_and_only_when_far_enough():
    one, other = np.float32([1, 0, 0, 0]), np.float32([0, 0, 0, 1])
    between = np.float32([0.5, 0, 0, 0.5])
    histograms = [one] * 10 + [between] * 2 + [other] * 10
    measures = reference.Measures(
        histograms,
        np.zeros(22),
        np.zeros((22, 2, 2)),
        (slice(None), slice(None)),
        np.zeros(22),
    )
    farthest = reference.distance(one, other)
    assert reference.far_windows(measures, 4, farthest) == [range(8, 13), range(9, 14)]
    assert reference.far_windows(measures, 4, 0.3) == [
        range(8, 13),
        range(9, 14),
        range(6, 11),
        range(7, 12),
        range(10, 15),
        range(11, 16),
    ]


def test_black_bars_around_a_moving_picture_are_left_out_and_light_is_0_to_1():
    noise = np.random.default_rng(2)
    pictures = np.zeros((8, 20, 30, 3), np.uint8)
    pictures[:, 2:17, 4:25] = noise.integers(40, 215, (8, 15, 21, 3))
    pictures[:, 2:17, 4:9] = 200
    assert measure(pictures).box == (slice(2, 17), slice(4, 25))
    white = measure(np.full((2, 4, 4, 3), 255, np.uint8))
    assert white.light.tolist() == pytest.approx([1, 1])


def test_a_plane_fits_the_times_a_wipe_switched_and_flat_times_fit_nothing():
    x, y = np.float64([0, 1, 0, 1]), np.float64([0, 0, 1, 1])
    assert reference.plane_fit(x, y, np.float64([0, 0, 0, 1])) == pytest.approx(2 / 3)
    assert reference.plane_fit(x, y, np.float64([2, 2, 2, 2])) == 0.0


TILE_HEIGHT, TILE_WIDTH = 18, 32
BEFORE_TILES, AFTER_TILES = texture(1, WARM), texture(2, COOL)


def tile_steps(
    switch_frames: list[int],
    before: np.ndarray = BEFORE_TILES,
    after: np.ndarray = AFTER_TILES,
) -> list[np.ndarray]:
    steps = []
    for frame in range(12):
        picture = before.copy()
        for tile, switched_at in enumerate(switch_frames):
            top, left = tile // 3 * TILE_HEIGHT, tile % 3 * TILE_WIDTH
            if switched_at <= frame:
                tile_rows = slice(top, top + TILE_HEIGHT)
                tile_columns = slice(left, left + TILE_WIDTH)
                picture[tile_rows, tile_columns] = after[tile_rows, tile_columns]
        steps.append(picture)
    return steps


def test_tiles_that_switch_in_a_random_order_are_one_tile_change():
    order = np.random.default_rng(3).permutation(9).tolist()
    pictures = [
        *[texture(1, WARM)] * 20,
        *tile_steps(order),
        *[texture(2, COOL)] * 20,
    ]
    assert found(pictures) == [("tiles", 0.667, 0.933)]


@pytest.mark.parametrize(
    ("switch_frames", "cuts"),
    [([3] * 9, [0.767]), ([3] * 5 + [6] * 4, [0.767, 0.867])],
    ids=["all at once", "in two steps"],
)
def test_tiles_that_switch_in_fewer_than_three_steps_are_cuts(switch_frames, cuts):
    pictures = [
        *[texture(1, WARM)] * 20,
        *tile_steps(switch_frames),
        *[texture(2, COOL)] * 20,
    ]
    assert found(pictures) == [("cut", at, at) for at in cuts]


def mix_steps(before: np.ndarray, after: np.ndarray) -> list[np.ndarray]:
    return [
        ((1 - (k + 1) / 11) * before + (k + 1) / 11 * after).astype(np.uint8)
        for k in range(10)
    ]


def test_mixes_and_tile_changes_in_a_row_are_all_found_and_cut_the_reel_in_shots():
    first, second, third = texture(1, WARM), texture(2, COOL), texture(3, WARM)
    fourth, fifth = texture(4, COOL), texture(5, WARM)
    order, other = [7, 0, 2, 1, 4, 6, 5, 3, 8], [1, 4, 2, 3, 0, 7, 5, 6, 8]
    hold = 36
    pictures = [
        *[first] * hold,
        *mix_steps(first, second),
        *[second] * hold,
        *tile_steps(order, second, third),
        *[third] * hold,
        *mix_steps(third, fourth),
        *[fourth] * hold,
        *tile_steps(other, fourth, fifth),
        *[fifth] * hold,
    ]
    stacked = np.stack(pictures)
    measures = measure(stacked)
    made = find_transitions(measures, FPS, ReferenceSettings())
    assert [(t.kind, t.start, t.end, t.sure) for t in made] == [
        ("mix", 1.233, 1.5, 1.0),
        ("tiles", 2.733, 3.0, 1.0),
        ("mix", 4.367, 4.633, 1.0),
        ("tiles", 5.867, 6.133, 1.0),
    ]
    shots = shots_between(made, len(pictures) / FPS, stacked, FPS, measures)
    assert [(s.shot, s.start, s.end, s.length) for s in shots] == [
        (1, 0.0, 1.233, 1.233),
        (2, 1.5, 2.733, 1.233),
        (3, 3.0, 4.367, 1.367),
        (4, 4.633, 5.867, 1.234),
        (5, 6.133, 7.467, 1.334),
    ]


def wipe_steps(before_frames, after_frames):
    steps = []
    for frame, (before, after) in enumerate(zip(before_frames, after_frames)):
        picture = before.copy()
        edge = 96 * (frame + 1) // 10
        picture[:, :edge] = after[:, :edge]
        steps.append(picture)
    return steps


def test_a_wipe_across_the_picture_is_one_wipe():
    before, after = texture(1, WARM), texture(2, COOL)
    steps = wipe_steps([before] * 10, [after] * 10)
    assert found([*[before] * 20, *steps, *[after] * 20]) == [("wipe", 0.667, 0.967)]


def test_a_wipe_between_slowly_panning_shots_is_found():
    wide_before = np.concatenate([texture(1, WARM), texture(3, WARM)], 1)
    wide_after = np.concatenate([texture(2, COOL), texture(4, COOL)], 1)
    pan = 6
    before = [wide_before[:, k // pan : k // pan + 96] for k in range(60)]
    after = [wide_after[:, k // pan : k // pan + 96] for k in range(60)]
    steps = wipe_steps(before[30:40], after[:10])
    assert found([*before[:30], *steps, *after[10:]]) == [("wipe", 1.0, 1.3)]


def zoom_blur(picture: np.ndarray) -> np.ndarray:
    height, width = picture.shape[:2]
    scaled = []
    for step in np.linspace(1.0, 1.4, 5):
        big = cv2.resize(picture, None, fx=step, fy=step)
        top, left = (big.shape[0] - height) // 2, (big.shape[1] - width) // 2
        scaled.append(big[top : top + height, left : left + width].astype(float))
    return np.mean(scaled, axis=0).astype(np.uint8)


def side_blur(picture: np.ndarray) -> np.ndarray:
    return cv2.blur(picture, (61, 1))


@pytest.mark.parametrize(("blur", "kind"), [(zoom_blur, "zoom"), (side_blur, "whip")])
@pytest.mark.parametrize(
    ("before_frames", "after_frames", "at"),
    [(2, 2, 1.4), (2, 0, 1.4), (0, 2, 1.333)],
    ids=["both sides", "before the cut", "after the cut"],
)
def test_a_cut_hidden_in_heavy_blur_is_a_zoom_or_a_whip(
    blur, kind, before_frames, after_frames, at
):
    before, after = shot(1, WARM, 40, every=1000), shot(2, COOL, 40, every=1000)
    blurred = [blur(before[-1])] * before_frames + [blur(after[0])] * after_frames
    assert found([*before, *blurred, *after]) == [(kind, at, at)]


def test_an_object_moving_before_a_cut_leaves_the_cut_a_cut():
    background = texture(1, WARM)
    moving = []
    for step in range(20):
        picture = background.copy()
        picture[15:40, 10 + step : 30 + step] = 30
        moving.append(picture)
    assert found([*moving, *[texture(2, COOL)] * 30]) == [("cut", 0.667, 0.667)]


def test_a_cut_into_a_slow_push_in_stays_a_cut():
    before, after = texture(1, WARM), texture(2, COOL)
    pushed = []
    for step in range(40):
        big = cv2.resize(after, None, fx=1 + 0.005 * step, fy=1 + 0.005 * step)
        top, left = (big.shape[0] - 54) // 2, (big.shape[1] - 96) // 2
        pushed.append(big[top : top + 54, left : left + 96])
    assert found([*[before] * 40, *pushed]) == [("cut", 1.333, 1.333)]


def test_an_object_sliding_across_a_still_shot_and_out_is_no_transition():
    background, thing = texture(1, WARM), texture(7, GREEN)
    sliding = []
    for step in range(40):
        picture = background.copy()
        left, right = max(0, step * 5 - 60), min(96, step * 5)
        picture[:, left:right] = thing[:, left:right]
        sliding.append(picture)
    assert found([*[background] * 20, *sliding, *[background] * 20]) == []


def test_a_cut_between_a_texture_and_a_smooth_sky_stays_a_cut():
    sky = np.linspace(200, 120, 54)[:, None].repeat(96, 1)
    smooth = np.stack([sky * 0.6, sky * 0.8, sky], -1).astype(np.uint8)
    assert found([*shot(1, WARM, 30), *[smooth] * 30]) == [("cut", 1.0, 1.0)]
    assert found([*[smooth] * 30, *shot(1, WARM, 30)]) == [("cut", 1.0, 1.0)]


def test_a_cut_to_a_plain_colour_card_stays_a_cut():
    card = np.full((54, 96, 3), (200, 30, 30), np.uint8)
    pictures = [*shot(1, WARM, 40), *[card] * 30, *shot(2, COOL, 40)]
    assert found(pictures) == [("cut", 1.333, 1.333), ("cut", 2.333, 2.333)]


def test_two_blurred_cuts_close_together_leave_no_negative_shot():
    first, middle, last = texture(1, WARM), texture(3, GREEN), texture(2, COOL)
    pictures = [
        *[first] * 40,
        *[side_blur(first)] * 6,
        *[side_blur(middle)] * 8,
        *[side_blur(last)] * 6,
        *[last] * 40,
    ]
    shots = shots_of(pictures)
    assert len(shots) == 5
    assert all(each.length > 0 for each in shots)


def test_cuts_around_a_short_soft_shot_stay_cuts():
    noise = np.random.default_rng(3)
    rows = 128 + 60 * np.sin(np.arange(54) / 3.0)
    soft = [
        np.roll(rows, k % 3)[:, None, None] + noise.normal(0, 2, (54, 96, 3))
        for k in range(6)
    ]
    soft = [np.clip(each, 0, 255).astype(np.uint8) for each in soft]
    pictures = [*[texture(1, (1, 1, 1))] * 30, *soft, *[texture(2, COOL)] * 30]
    assert [kind for kind, _, _ in found(pictures)] == ["cut", "cut"]


def cut_out_of(pictures: list[np.ndarray]):
    stacked = np.stack(pictures)
    measures = measure(stacked)
    return shots_between([], len(pictures) / FPS, stacked, FPS, measures)[0].cut_out


def test_a_flat_colour_behind_an_irregular_subject_is_a_cut_out():
    picture = np.full((54, 96, 3), (200, 30, 30), np.uint8)
    mask = np.zeros((54, 96), np.uint8)
    cv2.circle(mask, (30, 20), 12, 1, -1)
    cv2.fillPoly(mask, [np.array([[36, 30], [75, 52], [20, 52]])], 1)
    picture[mask == 1] = texture(7, (1, 1, 1))[mask == 1]
    the_cut_out = cut_out_of([picture] * 5)
    assert the_cut_out is not None
    assert the_cut_out.colour == "#c81e1e"
    assert the_cut_out.share == pytest.approx(0.75, abs=0.05)
    assert the_cut_out.start == 0
    assert the_cut_out.end == pytest.approx(5 / FPS, abs=0.001)


def test_black_bars_merged_with_a_dark_shadow_are_no_cut_out():
    pictures = []
    for seed in range(8):
        picture = np.zeros((96, 54, 3), np.uint8)
        picture[33:63] = texture(seed, (1, 1, 1))[:30, :54] // 2 + 60
        rows, columns = np.mgrid[:30, :54]
        shadow = (rows > 12) & ((columns - 14) ** 2 / 300 + (rows - 30) ** 2 / 300 < 1)
        picture[33:63][shadow] = 0
        pictures.append(picture)
    assert cut_out_of(pictures) is None


def test_a_cut_with_black_bars_into_a_blur_is_still_a_zoom():
    def barred(picture: np.ndarray) -> np.ndarray:
        picture = picture.copy()
        picture[:9] = 0
        picture[-9:] = 0
        return picture

    before, after = shot(1, WARM, 40, every=1000), shot(2, COOL, 40, every=1000)
    blurred = [zoom_blur(before[-1]), zoom_blur(before[-1])]
    blurred += [zoom_blur(after[0]), zoom_blur(after[0])]
    pictures = [barred(each) for each in [*before, *blurred, *after]]
    assert found(pictures) == [("zoom", 1.4, 1.4)]


def test_a_rise_in_radial_sharpness_is_no_zoom():
    sharp = texture(1, WARM)[:, :, 0].astype(np.float64) / 255
    blurred = cv2.GaussianBlur(sharp, (0, 0), 3)
    assert reference.blur_kind(sharp[None], blurred[None]) is None


def test_boxes_on_black_are_no_cut_out():
    grid = np.zeros((54, 96, 3), np.uint8)
    for row in range(3):
        for column in range(3):
            top, left = 3 + row * 18, 4 + column * 32
            grid[top : top + 12, left : left + 24] = texture(5, (1, 1, 1))[
                top : top + 12, left : left + 24
            ]
    assert cut_out_of([grid] * 5) is None


def test_a_plain_texture_is_no_cut_out():
    assert cut_out_of(shot(1, WARM, 5)) is None


def quiet() -> np.ndarray:
    hiss = np.random.default_rng(9).normal(size=8 * RATE) * 1e-3
    return hiss.astype(np.float32)


def place(samples: np.ndarray, at: float, sound: np.ndarray) -> None:
    first = round(at * RATE)
    samples[first : first + len(sound)] += sound[: len(samples) - first]


def band_noise(seconds: float, low: float, high: float, seed: int) -> np.ndarray:
    spectrum = np.fft.rfft(
        np.random.default_rng(seed).normal(size=round(seconds * RATE))
    )
    freqs = np.fft.rfftfreq(round(seconds * RATE), 1 / RATE)
    spectrum[(freqs < low) | (freqs > high)] = 0
    heard = np.fft.irfft(spectrum)
    return (heard / np.abs(heard).max()).astype(np.float32)


def thump(seconds: float, pitch: float) -> np.ndarray:
    times = np.arange(round(seconds * RATE)) / RATE
    return (np.sin(2 * np.pi * pitch * times) * np.exp(-times * 60)).astype(np.float32)


@pytest.fixture
def song():
    samples = quiet()
    for beat in np.arange(0.5, 8, 0.5):
        place(samples, beat, thump(0.15, 55) * 0.2)
    place(samples, 2.27, band_noise(0.03, 5000, 9000, 1) * 0.1)
    place(samples, 3.27, band_noise(0.03, 5000, 9000, 2) * 0.6)
    place(samples, 5.2, thump(0.2, 70))
    place(samples, 4.1, band_noise(0.05, 20, 10000, 4) * 0.1)
    swell = band_noise(0.25, 800, 3000, 3) * np.linspace(0, 0.8, round(0.25 * RATE))
    place(samples, 6.8, swell.astype(np.float32))
    return samples


def test_onsets_are_found_with_their_band_strength_and_how_long_they_swell(song):
    onsets = {round(each.at, 1): each for each in find_onsets(song)}
    assert [onsets[at].band for at in (2.3, 3.3, 5.2)] == ["high", "high", "low"]
    assert onsets[4.1].band == "high"
    assert onsets[4.1].at == pytest.approx(4.1, abs=0.003)
    assert onsets[2.3].at == pytest.approx(2.27, abs=0.003)
    assert onsets[3.3].at == pytest.approx(3.27, abs=0.003)
    assert onsets[3.3].strength == pytest.approx(41.6, abs=0.3)
    assert onsets[5.2].strength == pytest.approx(48.9, abs=0.3)
    assert onsets[6.8].band == "mid"
    assert onsets[6.8].rise == pytest.approx(0.186, abs=0.012)
    assert all(onsets[at].rise < 0.12 for at in (2.3, 3.3, 4.1, 5.2))


def test_sounds_off_the_beat_that_line_up_with_a_change_get_a_role(song):
    shots = [
        a_shot(1, 0, 1.0, "cut"),
        a_shot(2, 1.0, 2.28, "cut"),
        a_shot(3, 2.28, 3.3, "cut"),
        a_shot(4, 3.3, 5.22, "cut"),
        a_shot(5, 5.22, 7.05, "cut"),
        a_shot(6, 7.05, 8, None),
    ]
    heard = heard_sounds(find_onsets(song), shots, BEATS, ON_BEAT)
    assert [(h.role, h.shot, h.change) for h in heard] == [
        ("tick", 4, "cut"),
        ("hit", 5, "cut"),
        ("whoosh", 6, "cut"),
    ]
    assert heard[0].from_beat == pytest.approx(-0.23, abs=0.05)


def test_digital_silence_and_a_sound_shorter_than_a_window_have_no_onsets():
    assert find_onsets(np.zeros(2 * RATE, np.float32)) == []
    assert find_onsets(np.ones(100, np.float32)) == []


def at_a_cut(start: float) -> Transition:
    return Transition(kind="cut", start=start, end=start, sure=1)


@pytest.mark.parametrize(("near", "far"), [(3.04, 2.92), (2.97, 3.06)])
def test_a_sound_goes_with_the_nearest_change_that_reaches_it(near, far):
    sound = Onset(at=3.0, band="low", rise=0, strength=1)
    for starts in ([near, far], [far, near]):
        changes = [(at_a_cut(start), number) for number, start in enumerate(starts)]
        assert reference._nearest_change(sound, changes) == changes[starts.index(near)]


def test_a_swelling_sound_is_heard_further_ahead_of_a_change_than_a_sharp_one():
    ahead = [(at_a_cut(3.25), 1)]
    sharp = Onset(at=3.0, band="low", rise=0.0, strength=1)
    swelling = Onset(at=3.0, band="mid", rise=0.2, strength=1)
    assert reference._nearest_change(sharp, ahead) is None
    assert reference._nearest_change(swelling, ahead) == ahead[0]


def test_a_sound_stands_out_over_the_music_near_it_or_else_over_all_of_it():
    def music(at: float, strength: float) -> Onset:
        return Onset(at=at, band="high", rise=0, strength=strength)

    sound = music(100, 0)
    close, far = [music(at, 20) for at in (98, 99, 100)], [music(1, 40)] * 6
    assert reference._standout_level(sound, [*close, *far]) == 26
    assert reference._standout_level(sound, far) == 46
    assert reference._standout_level(sound, []) == -math.inf


def test_without_beats_every_standing_out_sound_that_lines_up_with_a_change_is_kept(
    song,
):
    shots = [
        a_shot(1, 0, 3.35, "cut"),
        a_shot(2, 3.35, 5.25, "cut"),
        a_shot(3, 5.25, 8, None),
    ]
    heard = heard_sounds(find_onsets(song), shots, None, ON_BEAT)
    assert [(h.role, h.shot, h.from_beat) for h in heard] == [
        ("tick", 2, None),
        ("hit", 3, None),
    ]


@pytest.mark.parametrize(
    ("bed_gain", "bed_pitch", "click_gain", "at", "tolerance"),
    [
        (0.1, 220, 0.3, 1.5, 0.01),
        (0.4, 55, 0.2, 1.5, 0.015),
        (0.6, 55, 0.05, 0.1, 0.01),
    ],
    ids=["music bed", "loud bass bed", "quiet click at the start"],
)
def test_a_click_over_a_bed_starts_where_it_is_heard(
    bed_gain, bed_pitch, click_gain, at, tolerance
):
    times = np.arange(4 * RATE) / RATE
    samples = (bed_gain * np.sin(2 * np.pi * bed_pitch * times)).astype(np.float32)
    place(samples, at, band_noise(0.03, 1000, 3000, 6) * click_gain)
    [click] = [each for each in find_onsets(samples) if abs(each.at - at) < 0.05]
    assert click.at == pytest.approx(at, abs=tolerance)


def test_a_burst_has_the_same_strength_wherever_it_falls_between_hops():
    burst = band_noise(0.03, 5000, 9000, 7) * 0.3
    strengths = []
    for offset in range(0, 512, 64):
        samples = quiet()
        place(samples, 2 + offset / RATE, burst)
        [each] = [x for x in find_onsets(samples) if abs(x.at - 2) < 0.05]
        strengths.append(each.strength)
    assert max(strengths) - min(strengths) < 2


def test_hats_in_the_loud_part_of_a_building_song_give_no_sound_at_cuts():
    samples = np.concatenate([quiet(), quiet(), quiet()])
    for beat in np.arange(0.5, 24, 0.5):
        gain = 0.1 if beat < 12 else 0.8
        place(samples, beat, thump(0.15, 55) * gain)
        hat = band_noise(0.03, 5000, 9000, int(beat * 10)) * gain * 0.2
        place(samples, beat + 0.25, hat)
    shots = shots_cut_at([16.76, 18.26, 20.76], length=24)
    beats = [round(n * 0.5, 3) for n in range(1, 48)]
    assert heard_sounds(find_onsets(samples), shots, beats, ON_BEAT) == []


def test_an_empty_beat_list_counts_as_no_beats(song):
    shots = [a_shot(1, 0, 3.35, "cut"), a_shot(2, 3.35, 8, None)]
    with_none = heard_sounds(find_onsets(song), shots, None, ON_BEAT)
    assert heard_sounds(find_onsets(song), shots, [], ON_BEAT) == with_none


def test_a_band_keeps_only_its_pitches_and_a_sound_keeps_its_length():
    times = np.arange(RATE) / RATE
    tones = [
        np.sin(2 * np.pi * hz * times).astype(np.float32) for hz in (200, 1000, 5000)
    ]
    assert onsets._in_band(sum(tones), "mid") == pytest.approx(tones[1], abs=1e-3)
    padded = onsets._zero_filled(np.float32([1, 2, 3]), -2, 5)
    assert padded.tolist() == [0, 0, 1, 2, 3, 0, 0]
    assert len(onsets._envelope(np.ones(1000, np.float32))) == 1000


def test_onsets_do_not_depend_on_how_the_sound_is_processed_in_chunks(
    song, monkeypatch
):
    whole = find_onsets(song)
    monkeypatch.setattr(onsets, "ONSET_CHUNK_FRAMES", 100)
    assert find_onsets(song) == whole


def test_busy_off_beat_hats_give_no_sound_at_cuts():
    samples = quiet()
    for beat in np.arange(0.5, 8, 0.5):
        place(samples, beat, thump(0.15, 55) * 0.5)
        place(samples, beat + 0.25, band_noise(0.03, 5000, 9000, int(beat * 10)) * 0.1)
    shots = shots_cut_at([1.26, 2.76, 4.26, 5.76])
    assert len(find_onsets(samples)) > 15
    assert heard_sounds(find_onsets(samples), shots, BEATS, ON_BEAT) == []


def test_a_steady_kick_under_quiet_noise_gives_no_sound_off_the_beat():
    samples = quiet()
    for beat in np.arange(0.5, 8, 0.5):
        place(samples, beat, thump(0.15, 55) * 0.8)
    shots = shots_cut_at([1.23, 2.37, 3.61, 4.82, 6.13, 7.29])
    assert heard_sounds(find_onsets(samples), shots, BEATS, ON_BEAT) == []


def a_shot(number: int, start: float, end: float, then: str | None) -> ReferenceShot:
    into = then and Transition(kind=then, start=end, end=end, sure=1)
    return ReferenceShot(
        shot=number,
        start=start,
        end=end,
        length=end - start,
        clip=number,
        look=PLAIN,
        then=into or None,
    )


def shots_cut_at(cuts: list[float], length: float = 8) -> list[ReferenceShot]:
    edges = [0, *cuts, length]
    return [
        a_shot(number, start, end, "cut" if number <= len(cuts) else None)
        for number, (start, end) in enumerate(pairwise(edges), 1)
    ]


BEATS = [round(n * 0.5, 3) for n in range(1, 16)]


SHOTS = [
    a_shot(1, 0, 4, "cut"),
    a_shot(2, 4, 4.5, "cut"),
    a_shot(3, 4.5, 5, "cut"),
    a_shot(4, 5, 7, None),
]


def test_the_pace_counts_cuts_and_averages_shots_in_each_part():
    parts = pace(SHOTS, 7, 5)
    assert [(p.start, p.end, p.cuts, p.average_shot) for p in parts] == [
        (0, 5, 2, pytest.approx(1.667, abs=0.001)),
        (5, 7, 1, 2),
    ]


def test_each_cut_is_measured_from_the_nearest_beat():
    found = rhythm(SHOTS, [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.1], 0.07)
    assert found is not None
    assert found.tempo == 120
    assert [(c.shot, c.at, c.from_beat, c.on_beat) for c in found.cuts] == [
        (2, 4, 0, True),
        (3, 4.5, 0, True),
        (4, 5, -0.1, False),
    ]
    assert found.on_beat == 0.67 and found.beats == 10
    assert rhythm(SHOTS, [1.0], 0.07) is None


def seen(text: str, x: float = 0.5, y: float = 0.5) -> SeenText:
    return SeenText(text, x, y, 0.1, 0.3)


def shown(*samples: list[str]) -> list[list[SeenText]]:
    return [[seen(text) for text in texts] for texts in samples]


def spans_of(samples: list[list[SeenText]]) -> list[reference.OnScreenText]:
    pictures = np.arange(len(samples), dtype=np.uint8)[:, None, None, None]
    return reference.find_texts(
        range(len(samples)),
        lambda wanted: pictures[wanted.start : wanted.stop],
        len(samples),
        2,
        lambda picture: samples[picture[0, 0, 0]],
    )


def test_text_is_kept_while_it_shows_and_a_location_is_hidden():
    samples = shown(["HELLO"], ["HELLO", "1.2345, 103.8765"], [], [], ["HELLO"])
    spans = spans_of(samples)
    assert [(s.start, s.end, s.text) for s in spans] == [
        (0, 1.0, "HELLO"),
        (0.5, 1.0, reference.HIDDEN_PLACE),
        (2.0, 2.5, "HELLO"),
    ]


def test_read_text_is_cleaned_and_capped():
    spans = spans_of(shown(["SAY\u202e this\nnow", "x" * 2000]))
    assert [span.text for span in spans] == [
        "SAY this now",
        "x" * reference.LONGEST_READ_TEXT,
    ]


def test_a_location_that_crosses_the_cut_is_still_hidden():
    [span] = spans_of(shown(["x" * 286 + "37.774929, -122.419416"]))
    assert span.text == reference.HIDDEN_PLACE


def test_readings_that_differ_only_in_punctuation_are_one_text_at_its_first_place():
    samples = [[seen("WHEN.", 0.2, 0.3)], [seen("when", 0.9, 0.9)], [seen("!")]]
    spans = spans_of(samples)
    assert [(s.start, s.end, s.text, s.x, s.y, s.height) for s in spans] == [
        (0, 1.0, "WHEN.", 0.2, 0.3, 0.1),
        (1.0, 1.5, "!", 0.5, 0.5, 0.1),
    ]


def test_each_start_and_end_of_a_text_is_found_to_the_frame():
    showing = {"FIRST": range(9), "WHEN": range(13, 47), "YOU": range(13, 47)}
    showing["LAST"] = range(80, 90)
    pictures = np.arange(90, dtype=np.uint8)[:, None, None, None]
    read_frames: list[int] = []
    windows: list[range] = []

    def recognise(picture):
        number = int(picture[0, 0, 0])
        read_frames.append(number)
        return [seen(text) for text, frames in showing.items() if number in frames]

    def frames(wanted):
        windows.append(wanted)
        return pictures[wanted.start : wanted.stop]

    spans = reference.find_texts(range(0, 90, 6), frames, 90, 30, recognise)

    assert [(s.text, s.start, s.end) for s in spans] == [
        ("FIRST", 0, 0.3),
        ("WHEN", 0.433, 1.567),
        ("YOU", 0.433, 1.567),
        ("LAST", 2.667, 3.0),
    ]
    assert len(read_frames) == len(set(read_frames))
    assert len(windows) == len(set(windows))
    assert max(map(len, windows)) <= 30


def test_a_text_that_one_sample_misses_stays_one_text():
    pictures = np.arange(90, dtype=np.uint8)[:, None, None, None]

    def recognise(picture):
        number = int(picture[0, 0, 0])
        return [seen("OLDER")] if 13 <= number < 60 and number != 30 else []

    [span] = reference.find_texts(
        range(0, 90, 6),
        lambda wanted: pictures[wanted.start : wanted.stop],
        90,
        30,
        recognise,
    )

    assert (span.start, span.end) == (0.433, 2.0)


def test_a_text_that_wanders_over_the_picture_is_told_from_a_caption():
    pictures = np.arange(90, dtype=np.uint8)[:, None, None, None]
    read_frames: list[int] = []

    def recognise(picture):
        number = int(picture[0, 0, 0])
        read_frames.append(number)
        sign = seen("FINISH")._replace(x=0.3 + (number // 6 % 2) * 0.02)
        caption = seen("RUN")._replace(x=0.5 + number % 2 * 0.001)
        return [sign, caption] if 13 <= number < 60 else []

    samples = range(0, 90, 6)
    run, finish = reference.find_texts(
        samples,
        lambda wanted: pictures[wanted.start : wanted.stop],
        90,
        30,
        recognise,
    )

    assert (finish.text, finish.moves, finish.start, finish.end) == (
        "FINISH",
        True,
        0.6,
        2.0,
    )
    assert (run.text, run.moves, run.start, run.end) == ("RUN", False, 0.433, 2.0)


@pytest.mark.parametrize("speed", [0, 0.006, 0.05])
def test_a_title_that_drifts_evenly_is_a_caption(speed):
    readings = [
        (n, seen("RUN")._replace(x=round(0.2 + n * speed, 3))) for n in range(6)
    ]

    assert not reference._moves(readings)


@pytest.mark.parametrize("places", [[0.2, 0.22, 0.22], [0.1, 0.2, 0.2, 0.2, 0.2, 0.3]])
def test_a_caption_that_slides_in_or_out_is_no_sign(places):
    readings = [(n, seen("RUN")._replace(x=x)) for n, x in enumerate(places)]

    assert not reference._moves(readings)


def test_the_silence_before_a_late_sound_track_is_kept(tmp_path):
    video = tmp_path / "late.mp4"
    tone = "aevalsrc=sin(2000*t):s=44100:d=1"
    subprocess.run(
        [
            find_tool("ffmpeg"),
            *("-v", "error", "-f", "lavfi", "-i", "color=s=96x54:d=2"),
            *("-itsoffset", "0.5", "-f", "lavfi", "-i", tone),
            *("-c:a", "aac", "-pix_fmt", "yuv420p", video),
        ],
        check=True,
    )
    parts = reference.Parts(open_folder(tmp_path), video)

    loud = np.argmax(np.abs(parts._samples()) > 0.2) / RATE

    assert loud == pytest.approx(0.5, abs=0.05)


def test_text_is_read_from_the_very_frames_of_the_video():
    video = read_video(FIXTURES / "two_scenes.mp4")
    assert video is not None
    scenes = reference.small_pictures(FIXTURES / "two_scenes.mp4", video)
    first_light = scenes[0].mean()

    def recognise(picture):
        same = abs(picture.mean() - first_light) < abs(
            picture.mean() - scenes[-1].mean()
        )
        return [seen("ONE" if same else "TWO")]

    spans = reference.read_texts(
        FIXTURES / "two_scenes.mp4", video, 0.7, [], recognise=recognise
    )

    assert [(s.text, s.start, s.end) for s in spans] == [
        ("ONE", 0, 3.0),
        ("TWO", 3.0, 6.0),
    ]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


@pytest.fixture
def reel(tmp_path):
    made = tmp_path / "My Reel.mov"
    tags = ["-metadata", "location=+12.3456+103.8765/"]
    tags += ["-metadata:s:v", "location=+12.3456+103.8765/"]
    subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", "-i", FIXTURES / "two_scenes.mp4"]
        + ["-f", "lavfi", "-i", "sine=f=440:r=48000:d=6", "-c:v", "copy"]
        + ["-c:a", "aac", *tags, made],
        check=True,
    )
    assert b"12.3456" in made.read_bytes()
    return made


class Fake:
    name = "fake"
    model = Path("/nowhere/model.bin")

    def __init__(self) -> None:
        self.calls = 0
        self.ends = []

    def check_ready(self):
        pass

    def transcribe(self, audio_source, start, end, language, scratch):
        self.calls += 1
        self.ends.append(end)
        return [
            Segment(start=1, end=2, text="hi"),
            Segment(
                start=2,
                end=3,
                text="at 1.2345, 103.8765",
                words=[Word(start=2, text="1.2345,")],
            ),
        ]


def pmag(*args):
    return CliRunner().invoke(app, args)


def test_a_reference_is_kept_without_its_location_and_read(folder, reel, monkeypatch):
    heard = Fake()
    beats = []
    monkeypatch.setattr(reference, "chosen_transcriber", lambda: heard)
    decoded = []
    monkeypatch.setattr(
        reference,
        "find_beats",
        lambda samples: decoded.append(samples) or beats.append(1) or ([1, 2, 3], [1]),
    )
    on_the_cut = Onset(at=3.0, band="low", rise=0, strength=20)
    monkeypatch.setattr(
        reference,
        "find_onsets",
        lambda samples: decoded.append(samples) or [on_the_cut],
    )
    assert pmag("reference", "add", str(reel)).output.endswith(
        "Added my_reel. To read it: pmag reference my_reel\n"
    )
    [copy] = (folder.state / "references").iterdir()
    assert b"12.3456" not in copy.read_bytes()
    assert "is used" in pmag("reference", "add", str(reel)).output
    assert "not allowed" in pmag("reference", "add", str(reel), "--name", "add").output
    listed = json.loads(pmag("reference", "--json").output)
    assert listed["references"][0]["name"] == "my_reel"

    for _ in range(2):
        read = json.loads(pmag("reference", "my_reel", "--json").output)
    assert [(s["start"], s["end"]) for s in read["shots"]] == [(0, 3), (3, 6)]
    assert read["shots"][0]["then"]["kind"] == "cut"
    assert read["rhythm"]["cuts"] == [
        {"shot": 2, "at": 3, "from_beat": 0, "on_beat": True}
    ]
    assert [line["text"] for line in read["speech"]] == ["hi", reference.HIDDEN_PLACE]
    assert "1.2345" not in json.dumps(read["speech"])
    assert len(read["loudness"]) == 6
    assert read["length"] == 6 and read["fps"] == 30
    [board] = read["storyboards"]
    assert read["stills"] == 2 and Path(board).is_file()
    assert "reference-my_reel" in board
    assert heard.calls == 1 and heard.ends == [6] and beats == [1]
    assert len(decoded) == 2 and decoded[0] is decoded[1] and len(decoded[0]) > 0
    assert read["sounds"] == []
    assert "text" in read["missing"] or read["text"] is not None
    assert read["song"] is None
    assert read["missing"]["song"] == "The project has no song."
    monkeypatch.setattr(reference, "READING_VERSION", reference.READING_VERSION + 1)
    pmag("reference", "my_reel", "--json")
    assert heard.calls == 2 and beats == [1, 1]


def test_a_reference_without_sound_has_no_rhythm_sounds_or_speech(folder):
    pmag("reference", "add", str(FIXTURES / "two_scenes.mp4"))
    read = json.loads(pmag("reference", "two_scenes", "--json").output)
    assert read["rhythm"] is None and read["sounds"] is None
    assert read["speech"] is None and read["loudness"] == []
    silent = "The reference has no sound."
    assert [read["missing"][part] for part in ("rhythm", "sounds", "loudness")] == [
        silent
    ] * 3 and read["missing"]["speech"] == silent


def test_sounds_that_cannot_be_read_are_reported_as_missing(folder, reel, monkeypatch):
    def refuse(samples):
        raise UserError("The sound cannot be decoded.")

    monkeypatch.setattr(reference, "find_onsets", refuse)
    parts = reference.Parts(folder, reel)
    assert parts.onsets() is None
    assert parts.missing == {"sounds": "The sound cannot be decoded."}


def test_only_the_user_adds_a_reference(folder, reel, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    refused = pmag("reference", "add", str(reel)).output
    assert "Only the user adds a reference" in refused
    assert "type /reference add <file> in the pmag pane beside the chat" in refused
    assert "or run pmag reference add <file> in their own terminal" in " ".join(
        refused.split()
    )
    assert not (folder.state / "references").exists()


def test_an_unknown_reference_is_refused_with_the_names_to_choose_from(folder):
    shown = pmag("reference", "nothing").output
    assert "There is no reference called nothing" in shown and "none yet" in shown
    assert "There is no reference" in pmag("brief", "set", "--reference", "x").output


def test_the_brief_keeps_the_reference_and_what_to_take(folder, reel):
    pmag("reference", "add", str(reel), "--name", "liked")
    pmag("brief", "set", "--reference", "liked", "--from-reference", "its pacing")
    shown = json.loads(pmag("brief", "--json").output)
    assert shown["reference"] == "liked" and shown["from_reference"] == "its pacing"


def test_a_stretch_of_a_reference_is_shown_frame_by_frame(folder, reel):
    pmag("reference", "add", str(reel), "--name", "liked")
    stretch = ["--start", "0.5", "--end", "0.7"]
    shown = json.loads(
        pmag("frames", "--reference", "liked", *stretch, "--json").output
    )
    assert np.diff(shown["times"]).max() < 0.05
    assert shown["times"][0] == 0.5 and shown["times"][-1] < 0.7
    assert Path(shown["file"]).is_file()


@pytest.mark.parametrize(
    "asked", [[], ["c001", "--draft"], ["--draft", "--reference", "liked"]]
)
def test_frames_shows_one_video_at_a_time(folder, asked):
    assert "give one of a clip, --edit, --draft and --reference" in " ".join(
        pmag("frames", *asked).output.replace("│", " ").split()
    )


@pytest.mark.parametrize(
    "setting",
    [
        {"text_every": 0.000001},
        {"pace_seconds": 0.000001},
        {"longest_transition": 1e9},
        {"on_beat": 1e9},
    ],
)
def test_reference_settings_that_would_never_finish_are_refused(setting):
    with pytest.raises(ValueError):
        ReferenceSettings.model_validate(setting)


def test_the_printed_reading_names_each_part_of_the_reading(capsys):
    shot_with_cut_out = a_shot(1, 0, 2, "mix").model_copy(
        update={
            "cut_out": CutOut(start=0, end=2, colour="#c81e1e", share=0.6),
            "look": Look(light=0.5, contrast=0.25, saturation=0.1, warmth=-0.2),
        }
    )
    shot_with_cut_out.then.sure = 0.75
    reading = Reading(
        name="reel",
        length=2,
        width=96,
        height=54,
        fps=FPS,
        stills=1,
        motion=Motion(sheets=["motion.jpg"], every=0.5),
        storyboards=["board.jpg", "board-2.jpg"],
        runs=[
            Run(
                start=0,
                end=2,
                first_shot=1,
                shots=1,
                length=2,
                beats=4,
                clips=[1],
            )
        ],
        missing={"loudness": "The reference has no sound."},
        shots=[shot_with_cut_out],
        pace=[
            PacePart(start=0, end=1, cuts=1, average_shot=0.5),
            PacePart(start=1, end=2, cuts=0, average_shot=None),
        ],
        rhythm=Rhythm(tempo=120, beats=4, on_beat=0.5, cuts=[]),
        sounds=[
            HeardSound(at=1.5, role="whoosh", change="zoom", shot=2, from_beat=None)
        ],
        text=[
            OnScreenText(
                start=0, end=1, text="HELLO", x=0.5, y=0.5, height=0.1, width=0.3
            ),
            OnScreenText(
                start=1,
                end=2,
                text="WORLD",
                x=0.5,
                y=0.5,
                height=0.1,
                width=0.3,
                reel=0.75,
                reel_end=1.75,
            ),
        ],
        song=SameSong(at=10, start=0, end=2, reel=-0.25),
        speech=[Segment(start=1, end=2, text="hi")],
        loudness=[],
    )
    _print_reading(reading, as_json=False)
    assert capsys.readouterr().out.splitlines() == [
        "board.jpg",
        "board-2.jpg",
        "motion.jpg",
        "Run 0-2 s: 1 shots from shot 1 of 2 s (4 beats), clips 1",
        (
            "1  0-2 s  light 0.5 contrast 0.25 saturation 0.1 warmth -0.2"
            "  then mix (0.75)  cut out on #c81e1e"
        ),
        "Pace 0-1 s: 1 cuts, shots 0.5 s",
        "Pace 1-2 s: 0 cuts, shots -",
        "Rhythm: 120 beats a minute, 50% of cuts on a beat",
        "Sound 1.5 s: whoosh into shot 2 (zoom)",
        "Song: the reference starts 10 s into the song (reel -0.25 s), same from 0 to 2 s",
        "Text 0-1 s: HELLO",
        "Text 1-2 s (reel 0.75-1.75 s): WORLD",
        "Said 1-2 s: hi",
        "No loudness: The reference has no sound.",
    ]
    _print_reading(reading, as_json=True)
    assert json.loads(capsys.readouterr().out)["storyboards"][0] == "board.jpg"


def test_the_place_in_the_song_is_given_on_the_reel(tmp_path, monkeypatch):
    folder = open_folder(tmp_path)
    path = song_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"song")
    places = [SongPlace(at=at, start=0, end=4) for at in (8, 30)]
    monkeypatch.setattr(reference, "same_song", lambda ours, theirs: places)
    monkeypatch.setattr(reference, "decode_song", lambda path: None)
    monkeypatch.setattr(reference.Parts, "_samples", lambda self: None)
    parts = reference.Parts(folder, FIXTURES / "two_scenes.mp4")
    parts.track = object()

    found = parts.song(folder, 29, 4)

    assert found == SameSong(at=30, start=0, end=4, reel=1)


def test_a_reading_places_its_texts_by_the_song(folder, reel, monkeypatch):
    pmag("reference", "add", str(reel))
    text = OnScreenText(start=1, end=2, text="HI", x=0.5, y=0.5, height=0.1, width=0.3)
    place = SameSong(at=1, start=0, end=4, reel=1)
    monkeypatch.setattr(
        reference.Parts, "text", lambda self, video, every, shots: [text]
    )
    monkeypatch.setattr(reference.Parts, "song", lambda self, *given: place)
    monkeypatch.setattr(reference, "chosen_transcriber", Fake)
    monkeypatch.setattr(reference.Parts, "beats", lambda self: None)
    monkeypatch.setattr(reference.Parts, "onsets", lambda self: None)

    read = json.loads(pmag("reference", "my_reel", "--json").output)

    assert (read["text"][0]["reel"], read["text"][0]["reel_end"]) == (2, 3)


def test_a_mac_hears_a_reference_again_that_was_heard_with_the_shorter_window(
    folder, monkeypatch
):
    heard = Fake()
    monkeypatch.setattr(reference, "chosen_transcriber", lambda: heard)
    parts = reference.Parts(folder, FIXTURES / "two_scenes.mp4")
    parts.track = object()
    for platform in ("linux", "linux", "darwin"):
        monkeypatch.setattr(sys, "platform", platform)
        parts.speech(4)
    assert heard.calls == 2


def test_a_text_of_the_song_has_its_start_and_end_on_the_reel():
    text = OnScreenText(
        start=1, end=2.5, text="HI", x=0.5, y=0.5, height=0.1, width=0.3
    )
    song = SameSong(at=10, start=0, end=3, reel=-0.25)

    [placed] = reference.with_reel_times([text], song)

    assert (placed.reel, placed.reel_end) == (0.75, 2.25)


def test_a_reading_is_printed_whole_where_other_answers_are_cut(capsys):
    lines = [
        OnScreenText(
            start=n, end=n + 1, text=f"LINE {n}", x=0.5, y=0.5, height=0.1, width=0.3
        )
        for n in range(120)
    ]
    reading = Reading(
        name="reel",
        length=120,
        width=96,
        height=54,
        fps=FPS,
        stills=0,
        motion=Motion(sheets=[], every=0.5),
        storyboards=["board.jpg"],
        runs=[],
        missing={},
        shots=[],
        pace=[],
        rhythm=None,
        sounds=None,
        text=lines,
        speech=None,
        loudness=[],
    )
    _print_reading(reading, as_json=True)
    printed = json.loads(capsys.readouterr().out)
    assert len(printed["text"]) == 120 and "left_out" not in printed


def with_patch(picture: np.ndarray, rows: int) -> np.ndarray:
    changed = picture.copy()
    changed[:rows] = 255
    return changed


def test_a_caption_that_swaps_over_a_picture_is_no_cut():
    under = texture(1, WARM)
    swapped = with_patch(under, under.shape[0] // 8)

    assert found([under] * 30 + [swapped] * 30) == []
    assert len(found([under] * 30 + [with_patch(under, under.shape[0] // 3)] * 30)) == 1


def test_shots_that_show_one_clip_have_one_clip_number():
    first, second = shot(1, WARM, 30), shot(2, COOL, 30)

    shots = shots_of([*first, *second, *first, *second[::-1]])

    assert [each.clip for each in shots] == [1, 2, 1, 2]


def test_a_flat_picture_is_the_clip_of_no_other_shot():
    black = np.zeros((60, 8, 8))

    with np.errstate(all="raise"):
        assert reference.clip_numbers(black, [(0, 30), (30, 60)]) == [1, 2]


def shots_lasting(*lengths: float) -> list[ReferenceShot]:
    starts = np.cumsum([0, *lengths]).round(3).tolist()
    return [
        a_shot(number, start, end, "cut")
        for number, (start, end) in enumerate(pairwise(starts), 1)
    ]


def test_shots_of_about_one_length_are_one_run():
    shots = shots_lasting(1, 1.14, 0.133, 0.167, 0.133, 2)

    runs = reference.runs(shots, FPS, 0.5)

    assert [(r.first_shot, r.shots, r.length, r.beats, r.clips) for r in runs] == [
        (1, 2, 1.07, 2.14, [1, 2]),
        (3, 3, 0.133, 0.27, [3, 4, 5]),
        (6, 1, 2.0, 4.0, [6]),
    ]
    assert [(r.start, r.end) for r in runs] == [
        (0, 2.14),
        (2.14, 2.573),
        (2.573, 4.573),
    ]
    assert reference.runs(shots, FPS, None)[0].beats is None


def test_the_storyboard_has_each_clip_once_on_as_many_sheets_as_needed(
    folder, monkeypatch
):
    monkeypatch.setattr(sheets, "MAX_STILLS", 2)
    shots = [
        each.model_copy(update={"clip": clip})
        for each, clip in zip(
            shots_lasting(1, 1, 1, 1, 1), [1, 2, 1, 3, 2], strict=True
        )
    ]

    files, stills = sheets.reference_sheet(
        folder, "liked", FIXTURES / "two_scenes.mp4", (96, 54), shots
    )

    assert stills == 3
    assert [Path(each).name for each in files] == [
        "reference-liked.jpg",
        "reference-liked-2.jpg",
    ]


def test_a_handle_on_screen_is_no_text():
    assert [each.text for each in spans_of(shown(["@someone", "HI"]))] == ["HI"]


def on_screen(start: float, text: str, x: float = 0.5) -> OnScreenText:
    return OnScreenText(
        start=start, end=start + 0.3, text=text, x=x, y=0.5, height=0.1, width=0.3
    )


def merged(*texts: OnScreenText) -> list[tuple[str, float, float]]:
    found = reference.merged_titles(list(texts), 0.2)
    return [(each.text, each.start, round(each.end, 3)) for each in found]


def test_a_title_read_differently_at_each_cut_is_one_text():
    found = merged(
        on_screen(1.0, "HAMICIA"),
        on_screen(1.3, "NAMIBIA"),
        on_screen(1.6, "NAMBIA"),
        on_screen(1.9, "NAMIBIA"),
    )

    assert found == [("NAMIBIA", 1.0, 2.2)]


@pytest.mark.parametrize(
    "texts",
    [
        [on_screen(1.0, "NAMIBIA"), on_screen(1.3, "NAMBIA")],
        [on_screen(1.0, "WHEN"), on_screen(1.3, "WHEN"), on_screen(1.6, "WHEN")],
        [
            on_screen(1.0, "OUTSIDE"),
            on_screen(1.3, "OUTSIDE NOW"),
            on_screen(1.6, "OUTSIDE NOW GO"),
        ],
        [on_screen(n, "NAMIBIA") for n in (1, 3, 5)],
        [on_screen(1 + n * 0.3, "NAMIBIA", x=0.2 * n) for n in range(3)],
        [on_screen(1.0, "NAMIBIA"), on_screen(1.3, "OUTSIDE"), on_screen(1.6, "FLAGS")],
        [on_screen(1.0, "DAY 10"), on_screen(1.3, "DAY 11"), on_screen(1.6, "DAY 10")],
        [on_screen(n, "SUNSHINE") for n in (1.0, 1.7, 2.4)],
        [
            on_screen(1.0, "shaking"),
            on_screen(1.3, "making"),
            on_screen(1.6, "taking"),
            on_screen(1.9, "baking"),
        ],
    ],
    ids=[
        "two",
        "short",
        "building up",
        "apart",
        "elsewhere",
        "other words",
        "numbered",
        "sung again",
        "rhyming",
    ],
)
def test_texts_that_are_no_title_stay_apart(texts):
    assert len(merged(*texts)) == len(texts)


def test_a_title_is_not_carried_over_a_gap_to_the_same_reading():
    found = merged(
        on_screen(1.0, "NAMIBIA"),
        on_screen(1.3, "NAMBIA"),
        on_screen(1.6, "NAMIBIA"),
        on_screen(2.3, "NAMIBIA"),
    )

    assert found == [("NAMIBIA", 1.0, 1.9), ("NAMIBIA", 2.3, 2.6)]


def smooth(seed: int, height: int, width: int, levels: int = 255) -> np.ndarray:
    coarse = np.random.default_rng(seed).random((8, 6, 3)).astype(np.float32)
    grown = cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC)
    return (grown.clip(0, 1) * levels).astype(np.uint8)


def on_plain_ground(seed: int) -> np.ndarray:
    picture = np.full((96, 54, 3), 240, np.uint8)
    picture[35:65, 18:36] = smooth(seed, 30, 18)
    return picture


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (smooth(1, 96, 54, 14), smooth(2, 96, 54, 14)),
        (on_plain_ground(1), on_plain_ground(2)),
    ],
    ids=["two dim shots", "two things on one plain ground"],
)
def test_a_cut_that_changes_few_levels_or_few_pixels_is_kept(one, other):
    pictures = np.stack([one] * 30 + [other] * 30)

    found = reference.find_transitions(
        reference.measure(pictures), 30, ReferenceSettings()
    )

    assert [(each.kind, each.start) for each in found] == [("cut", 1.0)]


def test_a_caption_that_swaps_over_a_slightly_moving_picture_is_no_cut():
    before = smooth(1, 96, 54) // 2 + 30
    after = before.copy()
    after[40:56, 6:48] = 255
    specks = np.random.default_rng(2).random((96, 54)) < 0.012
    specks[40:56] = False
    after[specks] = before[specks] + 60
    pictures = np.stack([before] * 30 + [after] * 30)

    found = reference.find_transitions(
        reference.measure(pictures), 30, ReferenceSettings()
    )

    assert found == []


def test_many_shots_come_in_few_pages_each_within_the_limit(capsys):
    shots = shots_cut_at(list(range(1, 600)), 600)
    reading = Reading(
        name="reel",
        length=600,
        width=96,
        height=54,
        fps=FPS,
        stills=0,
        motion=Motion(sheets=[], every=0.5),
        storyboards=["board.jpg"],
        runs=reference.runs(shots, FPS, 0.5),
        missing={},
        shots=shots,
        pace=reference.pace(shots, 600, 5),
        rhythm=reference.rhythm(shots, [n / 2 for n in range(1200)], 0.05),
        sounds=None,
        text=None,
        speech=None,
        loudness=[-14.2] * 600,
    )
    pages = []
    while not pages or len(pages) < pages[0]["pages"]:
        _print_reading(reading, as_json=True, page=len(pages) + 1)
        printed = capsys.readouterr().out
        assert len(printed) <= 28_000
        pages.append(json.loads(printed))

    assert len(pages) <= 12
    assert pages[0]["runs"] and sum(len(each["runs"]) for each in pages) == 1
    for name, count in (("shots", 600), ("pace", 120), ("loudness", 600)):
        assert sum(len(each[name]) for each in pages) == count
    assert sum(len(each["rhythm"]["cuts"]) for each in pages) == 599


def test_a_long_reading_comes_in_pages_with_nothing_left_out(capsys):
    lines = [
        OnScreenText(
            start=n, end=n + 1, text=f"LINE {n}", x=0.5, y=0.5, height=0.1, width=0.3
        )
        for n in range(700)
    ]
    reading = Reading(
        name="reel",
        length=700,
        width=96,
        height=54,
        fps=FPS,
        stills=0,
        motion=Motion(sheets=[], every=0.5),
        storyboards=["board.jpg"],
        runs=[],
        missing={},
        shots=shots_cut_at([1, 2]),
        pace=[PacePart(start=0, end=5, cuts=1, average_shot=1)],
        rhythm=None,
        sounds=None,
        text=lines,
        speech=None,
        loudness=[],
    )
    pages = []
    for page in (1, 2, 3, 4):
        _print_reading(reading, as_json=True, page=page)
        printed = capsys.readouterr().out
        assert len(printed) <= 28_000
        pages.append(json.loads(printed))
        if page == pages[0]["pages"]:
            break

    assert len(pages) > 1
    assert sum(len(each["text"]) for each in pages) == 700
    assert sum(len(each["shots"]) for each in pages) == 3
    assert sum(len(each["pace"]) for each in pages) == 1
    assert all(each["sounds"] is None for each in pages)


def on_bars(colour: int, seed: int) -> np.ndarray:
    frames = np.full((4, 96, 54, 3), colour, np.uint8)
    frames[:, 33:63] = smooth(seed, 30, 54)
    return frames


@pytest.mark.parametrize("colour", [0, 128, 255])
def test_still_even_bars_of_any_colour_are_left_out(colour):
    rows, columns = reference.active_box(on_bars(colour, 1))

    assert (rows, columns) == (slice(33, 63), slice(0, 54))


def test_a_title_on_a_bar_ends_the_bar():
    pictures = on_bars(255, 1)
    pictures[:, 10:14, 10:30] = 0

    rows, _ = reference.active_box(pictures)

    assert rows == slice(10, 63)


def test_a_still_background_behind_a_moving_subject_is_no_bar():
    pictures = np.stack([smooth(5, 96, 54)] * 4)
    for number, frame in enumerate(pictures):
        frame[40:56, 6 + number * 8 : 22 + number * 8] = 255

    assert reference.active_box(pictures) == (slice(0, 96), slice(0, 54))


def test_two_even_halves_are_no_bars():
    pictures = np.zeros((4, 96, 54, 3), np.uint8)
    pictures[:, 48:] = 255

    assert reference.active_box(pictures) == (slice(0, 96), slice(0, 54))


def test_a_caption_jump_is_not_found_again_as_a_mix():
    shown = np.full((96, 54, 3), 40, np.uint8)
    shown[:, ::9] = 70
    frames = [shown] * 40
    for line in range(4):
        shown = shown.copy()
        shown[4 + 10 * line : 10 + 10 * line] = 255
        frames += [shown] * 8

    assert found(frames + [shown] * 40) == []


@pytest.mark.skipif(sys.platform == "darwin", reason="a Mac reads with Apple Vision")
def test_rapidocr_reads_a_drawn_word_and_says_where_it_is():
    picture = np.zeros((360, 640, 3), np.uint8)
    cv2.putText(
        picture, "MAGPIE", (60, 120), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (255, 255, 255), 6
    )

    [found] = reference.recognise_text(picture)

    assert found.text == "MAGPIE"
    assert 0.2 < found.x < 0.5 and 0.15 < found.y < 0.35
    assert 0.3 < found.width < 0.6 and 0.1 < found.height < 0.3


def test_a_mac_reads_text_with_vision_and_never_looks_for_rapidocr(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(reference, "find_spec", lambda name: None)
    monkeypatch.setattr(reference, "_vision_text", lambda picture: ["from Vision"])
    monkeypatch.setattr(reference, "_rapidocr_text", lambda picture: ["from RapidOCR"])

    assert reference.can_read_text()
    assert reference.recognise_text(np.zeros((2, 2, 3), np.uint8)) == ["from Vision"]


def test_off_a_mac_text_can_be_read_only_with_rapidocr_installed(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(reference, "find_spec", lambda name: None)

    assert not reference.can_read_text()


def test_text_read_with_rapidocr_is_kept_under_a_name_a_mac_never_reads(
    monkeypatch, tmp_path
):
    parts = object.__new__(reference.Parts)
    parts.cache, parts.path, parts.key = tmp_path, tmp_path / "reel.mp4", "k"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert parts._read_part("text-1") == "text-1"
    monkeypatch.setattr(sys, "platform", "linux")
    assert parts._read_part("text-1") == "text-1-rapidocr"
    (tmp_path / "reel-k-text-1.json").touch()
    assert parts._read_part("text-1") == "text-1"


def counting_video(tmp_path, width, height, frames):
    path = tmp_path / "counting.mp4"
    source = (
        f"color=s={width}x{height}:r={FPS}:d={frames / FPS},geq=lum='N*2':cb=128:cr=128"
    )
    subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", source]
        + ["-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", path],
        check=True,
    )
    return path


def test_motion_stills_are_even_from_the_first_frame_to_the_last():
    assert sheets.motion_frames(3, FPS, 0.5) == [0, 15, 30, 44, 59, 74, 89]


def test_a_long_video_has_wider_spacing_and_never_more_than_144_stills():
    frames = sheets.motion_frames(100, FPS, 1 / 6)
    assert len(frames) == 144 and frames[0] == 0 and frames[-1] == 2999
    assert {b - a for a, b in pairwise(frames)} <= {20, 21}


@pytest.mark.parametrize(
    ("width", "height", "least_cell"), [(720, 404, 300), (404, 720, 150)]
)
def test_36_motion_stills_fit_a_sheet_of_2000_pixels(width, height, least_cell):
    per_sheet, columns, (wide, high) = sheets.motion_grid(width, height, 36)
    rows = math.ceil(per_sheet / columns)
    assert per_sheet == 36 and wide >= least_cell
    assert columns * (wide + sheets.GAP_PIXELS) <= 2000
    assert rows * (sheets.CAPTION_PIXELS + high) <= 2000


def test_a_very_tall_video_has_fewer_stills_on_a_sheet_to_stay_readable():
    per_sheet, _, (wide, _) = sheets.motion_grid(200, 1000, 36)
    assert per_sheet < 36 and wide >= 150


def test_the_stills_decoded_in_one_pass_are_the_wanted_frames(tmp_path):
    path = counting_video(tmp_path, 64, 64, 100)
    wanted = evenly_drawn(10, 90, 12)
    pictures = sheets.decoded_stills(path, read_video(path), wanted, (64, 64))
    shown = [round(float(each.mean()) * 219 / 255 + 16) / 2 for each in pictures]
    assert shown == pytest.approx(wanted, abs=1)


def test_a_long_choice_of_frames_is_a_shallow_sum():
    assert one_of_the_frames([7]) == "eq(n,7)"
    assert one_of_the_frames([1, 4, 6, 9]) == "((eq(n,1)+eq(n,4))+(eq(n,6)+eq(n,9)))"


def test_as_many_stills_as_a_long_reference_has_are_decoded(tmp_path):
    path = counting_video(tmp_path, 64, 64, 150)
    wanted = evenly_drawn(0, 149, sheets.MOTION_MOST_STILLS)
    assert len(sheets.decoded_stills(path, read_video(path), wanted, (64, 64))) == 144


def test_a_reading_has_motion_sheets_of_all_of_the_video(folder):
    pmag("reference", "add", str(FIXTURES / "two_scenes.mp4"))
    read = json.loads(pmag("reference", "two_scenes", "--json").output)
    assert read["motion"]["every"] == pytest.approx(1 / 6, abs=0.01)
    first, second = read["motion"]["sheets"]
    assert "reference-two_scenes-motion-1" in first
    assert max(cv2.imread(first).shape[:2]) <= 2000
    assert second in pmag("reference", "two_scenes").output


def test_a_reference_named_like_a_new_command_can_still_be_read(folder):
    pmag("reference", "add", str(FIXTURES / "two_scenes.mp4"))
    kept = folder.state / "references"
    (kept / "two_scenes.mp4").rename(kept / "parts.mp4")
    assert "pmag reference list parts" in pmag("reference").output
    assert json.loads(pmag("reference", "list", "parts", "--json").output)["shots"]
    refused = pmag(
        "reference", "add", str(FIXTURES / "two_scenes.mp4"), "--name", "keep"
    )
    assert "not allowed" in refused.output
