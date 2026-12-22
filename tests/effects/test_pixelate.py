import numpy as np
from looks import look_frames, made_filter

from pocketmagpie import effects


def made(edge=120, frames=1, **settings) -> np.ndarray:
    return look_frames("pixelate", edge, source="testsrc2", frames=frames, **settings)


def is_blocks(frame: np.ndarray, side: int) -> bool:
    height, width = frame.shape[:2]
    corners = frame[::side, ::side]
    grown = corners.repeat(side, 0).repeat(side, 1)[:height, :width]
    return bool((grown == frame).all())


def test_blocks_are_square_and_the_size_of_the_part_of_the_height():
    frame = made(size=0.1)[0]
    assert is_blocks(frame, 12)
    assert not is_blocks(frame, 24)
    assert not is_blocks(made(size=0.002)[0], 12)


def test_two_sizes_have_the_same_blocks_down_the_frame():
    assert is_blocks(made(120, size=0.1)[0], 12)
    assert is_blocks(made(480, size=0.1)[0], 48)


def test_keyed_blocks_change_with_their_frames():
    keys = [{"at": 0, "value": 0.2}, {"at": 2 / 30, "value": 0.05}]
    frames = made(frames=3, size=keys)
    assert is_blocks(frames[0], 24)
    assert is_blocks(frames[1], 15)
    assert is_blocks(frames[2], 6)


def test_blocks_larger_than_ffmpeg_takes_are_held_at_its_largest():
    tool = effects.EFFECTS["pixelate"]
    on = effects.Canvas(2160, 4320, 30, 0, 1, None, 0, 30, "n")
    assert "w=1024:h=1024" in tool.make(on, size=0.26)


def test_a_mask_hides_only_a_part(tmp_path):
    mask = {"matte": "shape", "settings": {"shape": "circle", "to": 0.4}}
    plain = made(64, frames=30, size=0.002, cache=tmp_path)[29]
    hidden = made(64, frames=30, size=0.25, mask=mask, cache=tmp_path)[29]
    assert (hidden[:8, :8] == plain[:8, :8]).all()
    assert np.abs(hidden[24:40, 24:40] - plain[24:40, 24:40]).mean() > 10


def test_the_largest_size_is_not_capped_on_a_final():
    most = effects.EFFECTS["pixelate"].settings.model_json_schema()
    largest = most["properties"]["size"]["maximum"]
    assert made_filter("pixelate", 2160, 3840, size=largest).startswith(
        f"pixelize@pixelate=w={round(largest * 3840)}:"
    )
