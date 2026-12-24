import numpy as np
import pytest
from looks import joined

from pocketmagpie import transitions

SIZE = (90, 160)
FRAMES = 40
BEFORE, NEXT = "color=c=gray", "color=c=#2040c0"
ARRIVED, PRINTED_UNTIL = 28, 31
MIDDLES_OF_FOUR_STRIPS = (11, 33, 56, 78)
BARE = {"print": None, "rim": 0, "shadow": 0}


def made(cache, before=BEFORE, after=NEXT, frame=SIZE, **settings) -> np.ndarray:
    return joined(
        cache, "strips", before, after, frame=frame, frames=FRAMES, **settings
    )


def shot(cache, source, frame=SIZE) -> np.ndarray:
    return joined(cache, "cut", source, source, frame=frame, frames=FRAMES)


def bluish(frames: np.ndarray) -> np.ndarray:
    return frames[..., 2] - frames[..., 0] > 80


@pytest.mark.parametrize(
    "frame", [SIZE, (160, 90), (120, 120)], ids=["portrait", "landscape", "square"]
)
@pytest.mark.parametrize(
    "settings",
    [{}, {"count": 6, "offset": 0.1, "rough": 1, "rim": 0.02, "seed": 3}, BARE],
    ids=["printed", "far-out-of-line", "bare"],
)
def test_it_starts_on_the_shot_before_and_ends_exactly_on_the_next(
    tmp_path, frame, settings
):
    moving = "testsrc2=rate=30"
    frames = made(tmp_path, after=moving, frame=frame, **settings)
    assert (frames[0] == shot(tmp_path, BEFORE, frame)[0]).all()
    assert (frames[-1] == shot(tmp_path, moving, frame)[-1]).all()


def test_strips_arrive_one_by_one_from_the_bottom_and_the_top_in_turn(tmp_path):
    covered = bluish(made(tmp_path, offset=0, rough=0, **BARE))
    arrivals = []
    for column in MIDDLES_OF_FOUR_STRIPS:
        first = int(covered[:, :, column].any(axis=1).argmax())
        arrivals.append((first, bool(covered[first, -1, column])))
    frames, from_below = zip(*sorted(arrivals), strict=True)
    assert len(set(frames)) == 4
    assert from_below == (True, False, True, False)
    assert covered[ARRIVED].all()


def test_the_print_turns_to_colour_in_one_step_as_the_strips_settle(tmp_path):
    frames = made(tmp_path, offset=0, rough=0, rim=0, shadow=0)
    assert not bluish(frames[ARRIVED : PRINTED_UNTIL + 1]).any()
    assert bluish(frames[PRINTED_UNTIL + 1]).all()


def test_a_draft_looks_like_the_final(tmp_path):
    def whitish(frames: np.ndarray) -> np.ndarray:
        return (frames.min(axis=-1) > 150).mean(axis=(1, 2))

    for rim in (0, 0.02):
        draft = made(tmp_path, rim=rim, shadow=0, print=None)
        final = made(tmp_path, frame=(360, 640), rim=rim, shadow=0, print=None)
        shrunk = final.reshape(FRAMES, SIZE[1], 4, SIZE[0], 4, 3).mean(axis=(2, 4))
        assert np.abs(whitish(shrunk) - whitish(draft)).max() < 0.03
        if not rim:
            assert np.abs(shrunk - draft).mean() < 3


def test_the_two_shots_overlap():
    assert transitions.needs_overlap("strips")
