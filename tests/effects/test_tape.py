import numpy as np
import pytest
from looks import look_frames, made_filter, through_effect

from pocketmagpie.colour import LUMA

NOTHING = {"bleed": 0, "wobble": 0, "lines": 0, "noise": 0, "tracking": 0}


def taped(edge: int, source: str = "testsrc2", tall: int | None = None, **amounts):
    return look_frames(
        "tape",
        edge,
        source=source,
        frames=amounts.pop("frames", 1),
        first=amounts.pop("first", 0),
        frame_height=tall,
        **NOTHING | amounts,
    )


def grey(edge: int, **amounts) -> np.ndarray:
    return look_frames(
        "tape", edge, frames=amounts.pop("frames", 1), **NOTHING | amounts
    )


def test_no_amounts_is_the_shot():
    assert made_filter("tape", 64, 64, **NOTHING) == "null"


def test_keys_at_zero_leave_the_shot_as_it_was():
    still = [{"at": 0, "value": 0}, {"at": 0.5, "value": 0}]
    plain = look_frames("tape", 128, source="testsrc2", **NOTHING)
    keyed = taped(128, frames=3, **dict.fromkeys(NOTHING, still))
    assert np.abs(keyed - plain).max() <= 1


def through_tape(clip: np.ndarray, **amounts) -> np.ndarray:
    return through_effect("tape", clip, **NOTHING | amounts)


def test_the_frames_around_the_effect_are_the_shot_to_the_level():
    clip = np.random.default_rng(1).integers(0, 256, (30, 160, 90, 3), np.uint8)
    out = through_effect("tape", clip, start=10, end=20, tracking=1)
    assert (out[:10] == clip[:10]).all() and (out[20:] == clip[20:]).all()
    assert (out[10:20] != clip[10:20]).any()


def test_bleed_smears_colour_to_the_right_and_leaves_brightness():
    clip = np.full((3, 480, 480, 3), 96, np.uint8)
    clip[:, :, 200:280] = (170, 110, 80)
    out = through_tape(clip, bleed=1)[0].astype(float)
    assert np.abs(out @ LUMA - clip[0].astype(float) @ LUMA).max() < 4
    warmth = out[240, :, 0] - out[240, :, 2]
    assert warmth[281] > 30 and warmth[281] > 3 * warmth[198]
    centre = np.average(np.arange(480), weights=np.clip(warmth, 0, None))
    assert centre > 241


@pytest.mark.parametrize("tall", [960, 1440])
def test_there_are_240_scan_lines_at_every_size(tall):
    column = white(64, tall, lines=1)[:, 0, 0]
    dark = column < (column.max() + column.min()) / 2
    assert int((dark[1:] & ~dark[:-1]).sum() + dark[0]) == 240


def test_scan_lines_too_fine_to_draw_dim_the_picture_evenly():
    column = white(64, 240, lines=1)[:, 0, 0]
    assert np.ptp(column) <= 1
    assert column.mean() == pytest.approx(white(64, 960, lines=1).mean(), abs=2)


def test_scan_lines_fade_as_they_get_under_two_pixels():
    fine, coarse = (np.ptp(white(64, tall, lines=1)[:, 0, 0]) for tall in (360, 960))
    assert 0 < fine < coarse / 3


def white(wide: int, tall: int, **amounts) -> np.ndarray:
    return look_frames(
        "tape", wide, "white", 1, frame_height=tall, **NOTHING | amounts
    )[0]


def shifts(edge: int, **amounts) -> np.ndarray:
    ramp = np.tile(np.linspace(0, 255, edge), (edge, 1))
    clip = np.repeat(ramp.astype(np.uint8)[None, :, :, None], 3, axis=3)
    out = through_tape(np.repeat(clip, 2, axis=0), **amounts).astype(float)
    inside = slice(edge // 5, -edge // 5)
    return (out - clip[0])[:, :, inside, 0].mean(axis=2) / 255


def test_wobble_shifts_lines_smoothly_and_changes_each_frame():
    small, large = shifts(240, wobble=1), shifts(480, wobble=1)
    assert np.abs(small[0]).max() > 0.002
    assert np.abs(np.diff(small[0])).max() < 0.01
    assert np.abs(small[0] - small[1]).max() > 0.002
    assert np.abs(small[0] - large[0][::2]).mean() < 0.003


def test_noise_is_new_each_frame_and_made_of_sideways_streaks():
    frames = grey(240, noise=1, frames=2)[..., 0] - 128
    assert np.abs(frames[0]).max() > 15
    assert np.abs(frames[0] - frames[1]).mean() > 3
    along = np.abs(np.diff(frames[0], axis=1)).mean()
    down = np.abs(np.diff(frames[0], axis=0)).mean()
    assert along < down


def test_noise_looks_the_same_at_two_sizes():
    small = grey(240, noise=1)[0, :, :, 0]
    large = grey(480, noise=1)[0, :, :, 0]
    halved = large.reshape(240, 2, 240, 2).mean(axis=(1, 3))
    assert np.abs(small - halved).mean() < 3


def test_a_tracking_band_drifts_up_the_frame():
    def band_at(frame: int) -> float:
        made = grey(240, tracking=1, frames=1, first=frame, seed=3)[0, :, :, 0]
        rows = np.flatnonzero(np.abs(made - 128).mean(axis=1) > 6)
        assert 0 < len(rows) < 80
        return float(np.median(rows))

    assert band_at(3) < band_at(0)


def test_the_noise_follows_the_reel_so_it_carries_on_through_a_cut():
    across = grey(128, noise=1, frames=1)
    later = look_frames("tape", 128, frames=1, first=7, **NOTHING | {"noise": 1})
    assert np.abs(across - later).mean() > 3


@pytest.mark.parametrize(
    "layer",
    [("gate", {"scale": 0.5}), ("grain", {"amount": 1})],
    ids=["gate", "grain"],
)
@pytest.mark.parametrize("end", [20, 60], ids=["effect ends", "shot ends"])
def test_a_layer_after_tape_is_on_every_frame(tmp_path, layer, end):
    clip = np.random.default_rng(1).integers(40, 200, (30, 64, 36, 3), np.uint8)
    torn = through_effect("tape", clip, end=end, tracking=1)
    both = through_effect(
        "tape", clip, end=end, tracking=1, then=(layer,), cache=tmp_path
    )
    changed = np.abs(both.astype(int) - torn)[: min(end, 30)].max(axis=(1, 2, 3))
    assert (changed > 3).all()


def test_an_eased_tracking_key_leaves_the_noise_as_it_was():
    eased = [
        {"at": 0, "value": 0},
        {"at": 0.5, "value": 0, "ease": [0.5, 0, 0.5, 1]},
    ]
    plain = grey(128, noise=0.5, frames=10)
    keyed = grey(128, noise=0.5, tracking=eased, frames=10)
    assert np.abs(keyed - plain).max() <= 1


def test_a_tall_final_tears_as_far_as_its_draft():
    def furthest_tear(tall: int) -> float:
        wide, edge = 1024, 512
        clip = np.zeros((8, tall, wide, 3), np.uint8)
        clip[:, :, edge:] = 255
        furthest = 0.0
        for seed in range(3):
            out = through_tape(clip, tracking=1, wobble=1, seed=seed)
            moved = (out[..., 1] > 127).argmax(axis=2) - edge
            furthest = max(furthest, np.abs(moved).max() / tall)
        return float(furthest)

    assert furthest_tear(3840) == pytest.approx(furthest_tear(960), abs=0.002)
