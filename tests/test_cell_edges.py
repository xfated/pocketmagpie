import numpy as np
import pytest

from pocketmagpie.cell_edges import _object_frames


@pytest.mark.parametrize("size", [(134, 90), (133, 91)])
def test_a_thing_that_fills_a_cell_reaches_its_edges(size):
    width, height = size
    box = np.full((height, width), 255, np.uint8)
    region = (0, 0, width + width % 2, height + height % 2)
    filled = np.full((40, 60), 255, np.uint8)
    [made] = _object_frames(box, region, 0, 0, iter([filled]))
    assert np.frombuffer(made, np.uint8).min() == 255
