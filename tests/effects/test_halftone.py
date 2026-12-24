import numpy as np
import pytest
from contracts.checks import FPS, rgb_frames
from looks import TO_RGB, look_frames, made_filter, through_effect

from pocketmagpie import effects
from pocketmagpie.effects.halftone import Print, print_filters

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


def clip_of(value: int, frames: int = 30) -> np.ndarray:
    return np.full((frames, 64, 64, 3), value, np.uint8)


def test_the_first_frame_of_a_later_shot_is_printed_like_the_next(tmp_path):
    out = through_effect(
        "halftone", clip_of(128, 4), start=100, first=100, cache=tmp_path, size=0.1
    )
    assert (out[0] == out[1]).all()


@pytest.mark.parametrize("strength", [0.1, 0.8])
def test_the_frames_around_the_print_are_the_shot_to_the_level(tmp_path, strength):
    clip = np.random.default_rng(1).integers(0, 256, (30, 64, 64, 3), np.uint8)
    out = through_effect(
        "halftone", clip, start=10, end=20, cache=tmp_path, strength=strength, size=0.1
    )
    assert (out[:10] == clip[:10]).all() and (out[20:] == clip[20:]).all()
    assert all((out[n] != clip[n]).mean() > 0.05 for n in range(10, 20))


def test_grey_keeps_the_smooth_picture_under_the_dots(tmp_path):
    dots, mixed, smooth = (
        printed(tmp_path, "#606060", size=0.05, grey=grey) for grey in (0, 0.4, 1)
    )
    assert smooth.std() < 1 and smooth.mean() == pytest.approx(96, abs=4)
    assert np.abs(mixed - (0.6 * dots + 0.4 * smooth)).max() <= 2


def test_no_grey_is_not_saved():
    assert "grey" not in effects.check("halftone", {"grey": 0})
    assert effects.check("halftone", {"grey": 0.4})["grey"] == 0.4


def test_a_print_is_the_effect_as_a_chain_for_any_picture(tmp_path):
    made = Print(size=0.05)
    chain = print_filters(made, (96, 64), 64, FPS, tmp_path, "one")
    look = f"testsrc2=s=96x64:r={FPS}:d=1"
    arguments = ["-f", "lavfi", "-i", look, "-vf", f"{TO_RGB},{chain}"]
    [by_print] = rgb_frames(arguments, 96, 64, 1)
    [by_effect] = look_frames(
        "halftone",
        96,
        frame_height=64,
        frames=1,
        source="testsrc2",
        cache=tmp_path,
        **made.model_dump(),
    )
    assert (by_print == by_effect).all()


def test_detail_brings_up_fine_texture_and_leaves_flat_tones(tmp_path):
    def tones(detail, painted="null"):
        return look_frames(
            "halftone",
            480,
            "#606060",
            frames=1,
            painted=painted,
            cache=tmp_path,
            grey=1,
            detail=detail,
        )[0]

    faint = "geq=r='96+16*sin(X)':g='96+16*sin(X)':b='96+16*sin(X)'"
    assert tones(0.7, faint).std() > 1.5 * tones(0, faint).std()
    assert np.abs(tones(0.7) - tones(0)).max() <= 2
    assert "detail" not in effects.check("halftone", {"detail": 0})


def square(inside: int, outside: int, half: int) -> str:
    level = f"'if(lt(max(abs(X-W/2),abs(Y-H/2)),{half}),{inside},{outside})'"
    return f"geq=r={level}:g={level}:b={level}"


def smooth_tones(tmp_path, painted: str, contrast: float) -> np.ndarray:
    return look_frames(
        "halftone",
        480,
        frames=1,
        painted=painted,
        cache=tmp_path,
        grey=1,
        contrast=contrast,
    )[0][..., 1].astype(int)


def test_contrast_pushes_a_tone_away_from_what_is_round_it(tmp_path):
    painted = square(128, 96, 8)
    plain, pushed = (smooth_tones(tmp_path, painted, each) for each in (0, 0.6))
    assert plain[240, 240] - plain[20, 20] == pytest.approx(32, abs=3)
    assert pushed[240, 240] - pushed[20, 20] == pytest.approx(61, abs=6)
    assert "contrast" not in effects.check("halftone", {"contrast": 0})


def test_contrast_keeps_a_bright_speck_in_the_dark_white(tmp_path):
    assert smooth_tones(tmp_path, square(255, 0, 3), 0.1)[240, 240] > 250
