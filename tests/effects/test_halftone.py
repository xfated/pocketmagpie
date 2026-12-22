import numpy as np
import pytest
from looks import look_frames, made_filter

MID = "#808080"


def printed(tmp_path, backdrop=MID, edge=480, **settings) -> np.ndarray:
    return look_frames(
        "halftone",
        edge,
        backdrop,
        frames=1,
        cache=tmp_path,
        **settings,
    )[0]


def inked(frame: np.ndarray) -> float:
    return float((frame[..., 1] < 127).mean())


def pitch_of(frame: np.ndarray) -> float:
    spectrum = np.abs(np.fft.fft2(frame[..., 1] - frame[..., 1].mean()))
    down, across = np.unravel_index(spectrum.argmax(), spectrum.shape)
    size = frame.shape[0]
    waves = np.hypot(*((np.array([down, across]) + size // 2) % size - size // 2))
    return float(1 / waves)


@pytest.mark.parametrize("edge", [480, 960])
def test_a_mid_grey_stays_about_as_bright(tmp_path, edge):
    frame = printed(tmp_path, edge=edge, size=0.02)
    assert frame.mean() == pytest.approx(128, rel=0.1)
    assert ((frame < 16) | (frame > 239)).mean() > 0.5


def test_dots_grow_with_darkness(tmp_path):
    shares = [
        inked(printed(tmp_path, backdrop, size=0.02))
        for backdrop in ("white", "#c0c0c0", "#404040", "black")
    ]
    assert shares[0] == 0 and shares[3] == 1
    assert shares[1] == pytest.approx(0.25, abs=0.08)
    assert shares[2] == pytest.approx(0.75, abs=0.08)


def test_the_pitch_is_a_part_of_the_height_at_two_sizes(tmp_path):
    small, large = (
        pitch_of(printed(tmp_path, edge=edge, size=0.04, angle=0))
        for edge in (250, 1000)
    )
    assert small == pytest.approx(0.04, rel=0.05)
    assert large == pytest.approx(0.04, rel=0.05)


def test_ink_and_paper_are_the_two_colours(tmp_path):
    frame = printed(tmp_path, size=0.05, ink="#200080", paper="#f0e0c0")
    flat = frame.reshape(-1, 3)
    assert (np.abs(flat - [32, 0, 128]).max(axis=1) <= 2).mean() > 0.3
    assert (np.abs(flat - [240, 224, 192]).max(axis=1) <= 2).mean() > 0.3


def test_white_is_bare_paper_and_black_solid_ink(tmp_path):
    assert printed(tmp_path, "white", size=0.02).min() >= 250
    assert printed(tmp_path, "black", size=0.02).max() <= 5


def test_each_colour_of_the_print_has_its_own_screen(tmp_path):
    frame = printed(tmp_path, size=0.04, colour=True)
    for one, other in [(0, 1), (1, 2), (0, 2)]:
        assert (np.abs(frame[..., one] - frame[..., other]) > 128).mean() > 0.2


def test_colour_keeps_the_shots_colour_in_its_dots(tmp_path):
    frame = printed(tmp_path, "#c08040", size=0.04, colour=True)
    assert frame.mean(axis=(0, 1)) == pytest.approx([192, 128, 64], abs=20)
    assert (np.abs(frame[..., 0] - frame[..., 1]) > 128).mean() > 0.1


def test_no_strength_is_the_shot_and_half_is_half(tmp_path):
    assert made_filter("halftone", 64, 64, strength=0) == "null"
    half = printed(tmp_path, size=0.02, strength=0.5)
    full = printed(tmp_path, size=0.02, strength=1)
    assert np.abs(half - (full + 128) / 2).max() <= 1
