import weakref

import cv2
import numpy as np

from pocketmagpie.steadying import steadied, unpack

SHAPE = (96, 128)
FRAMES = 9
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def textured(seed, shape=SHAPE):
    noise = np.random.default_rng(seed).integers(0, 256, shape).astype(np.uint8)
    return cv2.normalize(
        cv2.GaussianBlur(noise, (0, 0), 2), None, 0, 255, cv2.NORM_MINMAX
    )


def packed(mattes):
    return [None if each is None else np.packbits(each) for each in mattes]


def run(pictures, mattes, reach=3):
    return [
        None if each is None else unpack(each, SHAPE)
        for each in steadied(iter(pictures), packed(mattes), SHAPE, reach)
    ]


def area(top, bottom, left, right):
    matte = np.zeros(SHAPE, bool)
    matte[top:bottom, left:right] = True
    return matte


def iou(one, other):
    return (one & other).sum() / (one | other).sum()


STILL = [textured(1)] * FRAMES
BODY = area(30, 80, 40, 80)


def test_a_thin_line_that_drops_out_of_one_frame_stays():
    wire = BODY | area(20, 23, 0, 128)
    made = run(STILL, [wire] * 4 + [BODY] + [wire] * 4)
    assert iou(made[4], wire) > 0.97


def test_a_limb_missing_on_the_first_frames_comes_back():
    whole = BODY | area(40, 50, 10, 40)
    made = run(STILL, [BODY] * 2 + [whole] * 7)
    assert iou(made[0], whole) > 0.97


LARGE = (192, 256)


def moving_disc():
    ground, skin = textured(2, LARGE), textured(3, LARGE)
    pictures, mattes = [], []
    rows, columns = np.ogrid[: LARGE[0], : LARGE[1]]
    for number in range(FRAMES):
        across = 50 + 8 * number
        disc = (rows - 96) ** 2 + (columns - across) ** 2 <= 40**2
        pictures.append(np.where(disc, np.roll(skin, 8 * number, axis=1), ground))
        mattes.append(disc)
    return pictures, mattes


def test_a_moving_thing_is_followed_and_not_smeared():
    pictures, mattes = moving_disc()
    faulty = list(mattes)
    faulty[4] = mattes[4].copy()
    faulty[4][96:] = False
    made = [
        unpack(each, LARGE)
        for each in steadied(iter(pictures), packed(faulty), LARGE, 3)
    ]
    assert min(iou(*each) for each in zip(made, mattes, strict=True)) > 0.85


def test_the_edge_of_a_textured_thing_moving_over_textured_ground_is_left_alone():
    ground, skin = textured(2, LARGE), textured(102, LARGE)
    rows, columns = np.ogrid[: LARGE[0], : LARGE[1]]
    mattes = [
        (rows - 96) ** 2 + (columns - (88 + 10 * number)) ** 2 <= 30**2
        for number in range(FRAMES)
    ]
    pictures = [
        np.where(disc, np.roll(skin, 10 * number, axis=1), ground)
        for number, disc in enumerate(mattes)
    ]
    made = steadied(iter(pictures), packed(mattes), LARGE, 3)
    for number in (0, FRAMES - 1):
        assert iou(unpack(made[number], LARGE), mattes[number]) > 0.97


def test_a_neighbour_whose_picture_differs_there_does_not_vote():
    dark, light = textured(1) // 3, 170 + textured(4) // 3
    pictures = [dark] * 4 + [light] + [dark] * 4
    other = area(5, 25, 90, 120)
    made = run(pictures, [BODY] * 4 + [other] + [BODY] * 4)
    assert iou(made[4], other) > 0.9


def test_an_empty_frame_stays_empty_and_casts_no_vote():
    made = run(STILL, [BODY, None, None, None, BODY, None, None, None, None])
    assert [each is None for each in made] == [False] + [True] * 3 + [False] + [
        True
    ] * 4
    assert iou(made[0], BODY) > 0.99
    assert iou(made[4], BODY) > 0.99


def test_a_matte_the_vote_would_leave_nothing_of_is_kept():
    speck = area(2, 6, 2, 6)
    made = run(STILL, [BODY] * 4 + [speck] + [BODY] * 4)
    assert made[4].any()
    apart = [area(90, 94, left, left + 4) for left in (10, 20, 30)]
    made = run(STILL, [None] * 3 + [speck, *apart, None, None])
    assert (made[3] == speck).all()


def test_reach_nought_changes_nothing_and_reads_no_picture():
    mattes = packed([BODY, area(0, 4, 0, 4)])
    made = steadied(iter([]), mattes, SHAPE, 0)
    assert made == mattes


def test_only_a_window_of_the_pictures_is_held():
    alive: list[weakref.ref] = []
    held = []

    def pictures():
        for _ in range(30):
            picture = textured(1)
            alive.append(weakref.ref(picture))
            held.append(sum(each() is not None for each in alive))
            yield picture
            del picture

    steadied(pictures(), packed([BODY] * 30), SHAPE, 2)
    assert len(alive) == 30
    assert max(held) <= 2 * 2 + 2
