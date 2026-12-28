import numpy as np
import pytest

from pocketmagpie.collage import Collage
from pocketmagpie.collage_room import room_warnings

FPS = 10
HIGH, WIDE = 100, 200


def collage(*boxes, **more):
    cells = [
        {"shot": "c001", "file": "f", "in": 0, "out": 1, "lands": 0, "box": box}
        for box in boxes
    ]
    placed = {"from": 0, "to": 1, "columns": 1, "rows": 1, "cells": cells}
    return Collage.model_validate(placed | more)


def box(x, y=0.5):
    return {"x": x, "y": y, "width": 0.1, "height": 0.2}


def object_across(width, frames=10):
    mattes = np.zeros((frames, HIGH, WIDE), np.uint8)
    mattes[:, 30:70, 100 - width // 2 : 100 + width // 2] = 255
    return mattes


def warned(shown, mattes):
    return room_warnings("Collage 1", shown, mattes, range(len(mattes)), FPS)


@pytest.mark.parametrize(("width", "says"), [(40, False), (60, True)])
def test_an_object_over_a_tenth_of_the_picture_is_too_big(width, says):
    found = warned(collage(box(0.05)), object_across(width))
    assert any("covers 12% of the picture" in each for each in found) == says


def test_cells_that_touch_the_object_are_named():
    shown = collage(box(0.5), box(0.1), box(0.42))
    [said] = warned(shown, object_across(20))
    assert "cells 1 and 3 run behind" in said


def test_an_object_that_moves_onto_a_cell_is_noticed():
    mattes = object_across(20)
    mattes[7] = np.roll(mattes[7], 60, axis=1)
    assert "cell 1 runs behind" in warned(collage(box(0.8)), mattes)[0]


def test_growing_cells_are_followed_from_their_point():
    shown = collage(box(0.35), grows=1)
    assert not warned(shown, object_across(20))
    towards_it = collage(box(0.35), grows=1, around=[0, 0.5])
    assert "cell 1 runs behind" in warned(towards_it, object_across(20))[0]


def test_an_object_that_is_never_seen_gives_no_warning():
    assert not warned(collage(box(0.5)), np.zeros((4, HIGH, WIDE), np.uint8))
