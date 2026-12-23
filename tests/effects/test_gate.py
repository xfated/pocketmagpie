import numpy as np
import pytest
from looks import look_frames

from pocketmagpie import effects
from pocketmagpie.effects.gate import gate_mask, gate_opening

SIZES = [(90, 160), (540, 960), (320, 180)]


def covered(wide: int, tall: int, cache, **settings) -> np.ndarray:
    frames = look_frames(
        "gate",
        wide,
        backdrop="white",
        frames=30,
        frame_height=tall,
        cache=cache,
        **settings,
    )
    return frames[..., 0] < 128


def window_size(frame: np.ndarray) -> tuple[int, int]:
    open_ = ~frame
    return int(open_.any(axis=0).sum()), int(open_.any(axis=1).sum())


@pytest.mark.parametrize(("wide", "tall"), SIZES)
@pytest.mark.parametrize("ratio", [0.5, 1.33, 2.39])
def test_the_window_has_the_ratio_and_is_the_largest_that_fits(
    wide, tall, ratio, tmp_path
):
    width, height = window_size(covered(wide, tall, tmp_path, ratio=ratio)[0])
    assert width == pytest.approx(min(wide, ratio * tall), abs=1)
    assert height == pytest.approx(min(tall, wide / ratio), abs=1)


def test_scale_and_place_move_the_window(tmp_path):
    frame = covered(100, 100, tmp_path, ratio=1, scale=0.5, x=0.25, y=0.75)[0]
    rows, columns = np.where(~frame)
    assert (columns.min(), columns.max(), rows.min(), rows.max()) == (0, 49, 50, 99)


@pytest.mark.parametrize("softness", [0, 0.05])
def test_the_frames_own_ratio_covers_nothing(softness, tmp_path):
    settings = {"ratio": 90 / 160, "softness": softness, "colour": "black"}
    frames = look_frames(
        "gate", 90, backdrop="white", frame_height=160, cache=tmp_path, **settings
    )
    assert (frames == 255).all()


def test_no_opacity_leaves_the_shot(tmp_path):
    frames = look_frames(
        "gate", 64, source="testsrc2", cache=tmp_path, ratio=3, opacity=0
    )
    plain = look_frames("gate", 64, source="testsrc2", cache=tmp_path, opacity=0)
    assert (frames == plain).all()


def test_a_keyed_ratio_closes_the_window_frame_by_frame(tmp_path):
    keys = [{"at": 0, "value": 1}, {"at": 0.5, "value": 2}]
    frames = covered(100, 100, tmp_path, ratio=keys)
    heights = [window_size(frames[n])[1] for n in (0, 5, 10, 15, 29)]
    assert heights == pytest.approx([100, 75, 60, 50, 50], abs=1)


def test_round_cuts_the_corners_and_not_the_middle_of_the_sides(tmp_path):
    frame = covered(100, 100, tmp_path, ratio=1, scale=0.8, round=1)[0]
    assert frame[11, 11] and not frame[11, 50] and not frame[50, 11]


def test_softness_blurs_the_edge_by_a_part_of_the_height(tmp_path):
    def blurred(edge: int) -> float:
        frame = look_frames(
            "gate",
            edge,
            backdrop="white",
            cache=tmp_path,
            ratio=1,
            scale=0.5,
            softness=0.1,
        )[0, :, :, 0]
        row = frame[edge // 2]
        return ((row > 10) & (row < 245)).sum() / 2 / edge

    assert blurred(100) == pytest.approx(0.1, abs=0.02)
    assert blurred(400) == pytest.approx(0.1, abs=0.02)


def test_the_colour_and_opacity(tmp_path):
    frame = look_frames(
        "gate",
        64,
        backdrop="white",
        cache=tmp_path,
        ratio=2,
        colour="#ff0000",
        opacity=0.5,
    )[0]
    assert frame[0, 0] == pytest.approx([255, 127, 127], abs=2)
    assert (frame[32, 32] == 255).all()


@pytest.mark.parametrize(("wide", "tall"), [(160, 90), (90, 160)])
def test_pair_opens_a_second_window_beside_the_first(wide, tall, tmp_path):
    settings = {"ratio": 1, "scale": 0.4, "round": 1, "pair": 0.8}
    frame = covered(wide, tall, tmp_path, **settings)[0]
    side = 0.4 * min(wide, tall)
    width, height = window_size(frame)
    assert width == pytest.approx(1.8 * side, abs=2)
    assert height == pytest.approx(side, abs=1)
    row = ~frame[tall // 2]
    assert row[wide // 2] and row.sum() == pytest.approx(1.8 * side, abs=2)
    columns = np.where(row)[0]
    assert (columns.min() + columns.max() + 1) / 2 == pytest.approx(wide / 2, abs=1)


def test_a_pair_apart_by_a_whole_window_shows_two_of_them(tmp_path):
    frame = covered(200, 100, tmp_path, ratio=1, scale=0.4, round=1, pair=1)[0]
    assert (~frame)[50, 80] and (~frame)[50, 120] and frame[35, 100]


def test_no_pair_keeps_the_cached_file_of_before(tmp_path):
    def made(**settings) -> str:
        tool = effects.EFFECTS["gate"]
        on = effects.Canvas(64, 64, 30, 0, 1, tmp_path, 0, 30, "gate")
        return tool.make(on, **dict(tool.settings.model_validate(settings)))

    # The name that gate gave this layer before it had pair.
    assert "gate-57725a15915113985a84817f.mkv" in made(ratio=2)
    assert made(ratio=2) == made(ratio=2, pair=0)


def test_a_pair_that_runs_off_the_sides_stays_two_whole_circles():
    size = (1080, 1920)
    wide = 0.87 * 1080
    opening = gate_opening(size, 1, 0.87, (0.5, 0.5), 1, 0, 1, 0.425)
    rows, columns = np.mgrid[0:1920, 0:1080] + 0.5

    def outside(centre: float) -> np.ndarray:
        return np.clip(0.5 + np.hypot(columns - centre, rows - 960) - wide / 2, 0, 1)

    apart = 0.425 * wide / 2
    circles = np.minimum(outside(540 - apart), outside(540 + apart)) * 255
    assert np.abs(gate_mask(opening, size) - circles).max() <= 1
