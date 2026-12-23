import subprocess
from itertools import pairwise

import cv2
import numpy as np
import pytest

from pocketmagpie.ink import ink_of
from pocketmagpie.reference import (
    OnScreenText,
    SeenText,
    ShotSpan,
    read_texts,
    with_ink,
)
from pocketmagpie.scan import read_video
from pocketmagpie.tools import find_tool

HEIGHT, WIDTH = 200, 120
COLOUR = np.array([147, 186, 170])
WHITE = np.array([240, 240, 240])


def picture(seed: int) -> np.ndarray:
    coarse = np.random.default_rng(seed).integers(20, 236, (6, 6, 3), np.uint8)
    return cv2.resize(coarse, (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR)


def letters(first: int) -> np.ndarray:
    mask = np.zeros((HEIGHT, WIDTH), bool)
    for left in range(first, WIDTH - 10, 30):
        mask[80:120, left : left + 12] = True
    return mask


def inverted(under: np.ndarray, at: np.ndarray) -> np.ndarray:
    drawn = np.abs(under.astype(int) - COLOUR).astype(np.uint8)
    return np.where(at[..., None], drawn, under)


def solid(under: np.ndarray, at: np.ndarray) -> np.ndarray:
    return np.where(at[..., None], WHITE.astype(np.uint8), under)


def see_through(under: np.ndarray, at: np.ndarray) -> np.ndarray:
    drawn = (under * 0.5 + WHITE * 0.5).astype(np.uint8)
    return np.where(at[..., None], drawn, under)


def drawn_as(colour: tuple[int, int, int], alpha: float = 1):
    def draw(under: np.ndarray, at: np.ndarray) -> np.ndarray:
        drawn = (under * (1 - alpha) + np.array(colour) * alpha).astype(np.uint8)
        return np.where(at[..., None], drawn, under)

    return draw


def difference(colour: tuple[int, int, int]):
    def draw(under: np.ndarray, at: np.ndarray) -> np.ndarray:
        drawn = np.abs(under.astype(int) - colour).astype(np.uint8)
        return np.where(at[..., None], drawn, under)

    return draw


def word(first: int, stop: int, text: str = "WORD") -> OnScreenText:
    return OnScreenText(
        start=first / 10,
        end=stop / 10,
        text=text,
        x=0.5,
        y=0.5,
        height=0.23,
        width=0.9,
    )


def shots(length: float, cuts: tuple[float, ...] = ()) -> list[ShotSpan]:
    edges = [0, *cuts, length]
    return [ShotSpan(a, b, b - a) for a, b in pairwise(edges)]


def inked(frames: list[np.ndarray], *texts: OnScreenText, cuts=()):
    pictures = np.stack(frames)
    found = with_ink(
        texts,
        lambda wanted: pictures[wanted.start : wanted.stop],
        len(frames),
        10,
        shots(len(frames) / 10, cuts),
    )
    return [each.ink for each in found]


def shown_once(draw, under=None) -> list[np.ndarray]:
    under = picture(1) if under is None else under
    return [under, draw(under, letters(10)), draw(under, letters(10)), under]


def near(colour: str, expected: np.ndarray) -> bool:
    levels = np.array([int(colour[n : n + 2], 16) for n in (1, 3, 5)])
    return np.abs(levels - expected).max() <= 30


def test_letters_that_fall_where_the_picture_rises_invert_it():
    under = picture(1) // 2
    [ink] = inked(shown_once(inverted, under), word(1, 3))
    assert ink.kind == "inverts"
    assert near(ink.colour, COLOUR)


def test_letters_of_one_colour_over_a_changing_picture_are_solid():
    [ink] = inked(shown_once(solid), word(1, 3))
    assert ink.kind == "solid"
    assert near(ink.colour, WHITE)


def test_letters_that_follow_the_picture_let_it_through():
    [ink] = inked(shown_once(see_through), word(1, 3))
    assert (ink.kind, ink.colour) == ("see_through", None)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_letters_that_invert_only_some_colours_still_invert(seed):
    [ink] = inked(shown_once(difference((255, 60, 0)), picture(seed)), word(1, 3))
    assert ink.kind == "inverts"
    assert near(ink.colour, np.array((255, 60, 0)))


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_grey_that_inverts_is_told_as_inverting(seed):
    [ink] = inked(shown_once(difference((128, 128, 128)), picture(seed)), word(1, 3))
    assert ink.kind == "inverts"
    assert near(ink.colour, np.array((128, 128, 128)))


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize(
    ("colour", "alpha"),
    [((255, 255, 255), 0.5), ((255, 255, 255), 0.8), ((0, 0, 0), 0.7)],
    ids=["half white", "mostly white", "mostly black"],
)
def test_letters_the_picture_shows_through_are_not_solid(colour, alpha, seed):
    draw = drawn_as(colour, alpha)
    [ink] = inked(shown_once(draw, picture(seed)), word(1, 3))
    assert ink.kind == "see_through"


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_solid_letters_that_mostly_leave_are_still_solid(seed):
    draw = drawn_as((60, 145, 150))
    under = picture(seed) // 2
    long = draw(under, letters(5))
    short = draw(under, letters(50) & (np.arange(WIDTH) < 70))

    ink = ink_of(long, short, slice(60, 140))

    assert ink is not None and ink.kind == "solid"
    assert near(ink.colour, np.array((60, 145, 150)))


def test_the_ink_is_not_told_over_a_picture_that_is_all_alike():
    even = np.full((HEIGHT, WIDTH, 3), 60, np.uint8)
    assert inked(shown_once(solid, even), word(1, 3)) == [None]


def test_a_word_that_appears_on_a_cut_is_judged_by_how_it_leaves():
    before, under = picture(2), picture(1)
    frames = [before, solid(under, letters(10)), under]
    [ink] = inked(frames, word(1, 2), cuts=(0.1,))
    assert ink.kind == "solid"


def test_the_ink_is_not_told_when_a_word_comes_and_goes_on_cuts():
    frames = [picture(2), solid(picture(1), letters(10)), picture(3)]
    assert inked(frames, word(1, 2), cuts=(0.1, 0.2)) == [None]


@pytest.mark.parametrize(
    ("draw", "kind"),
    [(solid, "solid"), (inverted, "inverts")],
    ids=["solid", "inverts"],
)
def test_a_word_that_swaps_straight_to_the_next_keeps_its_kind(draw, kind):
    under = picture(1) // 2
    one, other = draw(under, letters(5)), draw(under, letters(17))
    found = inked([under, one, other, under], word(1, 2, "ONE"), word(2, 3, "TWO"))
    assert [ink.kind for ink in found] == [kind, kind]


def test_a_short_word_after_a_long_one_is_still_solid():
    under = picture(1) // 2
    long, short = (
        solid(under, letters(5)),
        solid(under, letters(50) & (np.arange(WIDTH) < 70)),
    )
    frames = [long, short, long]
    [_, ink, _] = inked(
        frames, word(0, 1, "LONG"), word(1, 2, "I"), word(2, 3, "LONG AGAIN")
    )
    assert ink.kind == "solid"


def test_words_with_no_picture_between_them_are_solid_from_the_swap_alone():
    under = picture(1) // 2
    frames = [solid(under, letters(5)), solid(under, letters(17))]
    [_, ink] = inked(frames, word(0, 1, "ONE"), word(1, 2, "TWO"))
    assert ink.kind == "solid"


def test_the_texts_read_from_a_video_carry_their_ink(tmp_path):
    frames = [picture(1)] * 10 + [solid(picture(1), letters(10))] * 10
    path = tmp_path / "words.mp4"
    command = [find_tool("ffmpeg"), "-f", "rawvideo", "-pix_fmt", "rgb24"]
    command += ["-s", f"{WIDTH}x{HEIGHT}", "-r", "10", "-i", "-"]
    command += ["-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv444p", path]
    subprocess.run(
        command, input=np.stack(frames).tobytes(), check=True, capture_output=True
    )
    video = read_video(path)
    assert video is not None

    def recognise(seen: np.ndarray) -> list[SeenText]:
        shows = (seen[letters(10)].min(axis=1) > 220).mean() > 0.9
        return [SeenText("WORD", 0.5, 0.5, 0.23, 0.9)] if shows else []

    [text] = read_texts(path, video, 0.5, shots(2), recognise=recognise)

    assert text.ink is not None and text.ink.kind == "solid"


def moving(seed: int, shift: int) -> np.ndarray:
    under = np.roll(picture(seed) // 2, shift, axis=1)
    under[70:130, shift : shift + 70] = (150, 190, 230)
    return under


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_inverting_letters_over_a_moving_picture_are_never_called_solid(seed):
    behind, after = moving(seed, 4), moving(seed, 40)

    ink = ink_of(behind, inverted(after, letters(10)), slice(60, 140))

    assert ink is None or ink.kind == "inverts"


def test_solid_letters_that_are_most_of_what_changed_on_a_moving_picture_are_solid():
    behind, after = picture(1) // 2, np.roll(picture(1) // 2, 3, axis=1)

    ink = ink_of(behind, solid(after, letters(10)), slice(60, 140))

    assert ink is not None and ink.kind == "solid"


def test_a_picture_that_changes_much_within_one_shot_still_gives_the_ink():
    under = picture(1) // 2
    after = under.copy()
    after[:60] += 90
    frames = [under, solid(after, letters(10)), solid(after, letters(10))]

    [ink] = inked(frames, word(1, 3))

    assert ink is not None and ink.kind == "solid"


def test_the_ink_is_not_told_across_a_cut_that_was_found():
    assert inked(shown_once(solid), word(1, 3), cuts=(0.1, 0.3)) == [None]
