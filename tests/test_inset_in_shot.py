import json

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import (
    BLUE,
    FPS,
    GREEN,
    RED,
    draft_frames,
    folder,
    trip,
)

from pocketmagpie.assemble import add_revision, load_revision
from pocketmagpie.windows import carrying_shot, shot_frames

__all__ = ["folder", "trip"]

SLIDE = {"transition": "slide", "length": 0.4, "settings": {"way": "out"}}
PUSH = {"transition": "push", "length": 0.4, "settings": {"blur": 0, "ease": "linear"}}
DIP = {"transition": "dip", "length": 0.4}


def green(start, stop, **more):
    box = {"x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}
    return {"clip": GREEN, "in": 0.5, "from": start, "to": stop, "box": box, **more}


def edit_text(then, *insets):
    return json.dumps(
        {
            "clips": [
                {"clip": RED, "in": 1, "until": 1, "then": then},
                {"clip": BLUE, "in": 1, "until": 2},
            ],
            "insets": list(insets),
        }
    )


def drawn(then, *insets):
    pmag("build", edit_text(then, *insets))
    return draft_frames().astype(int)


def green_middle(frame):
    columns = np.nonzero((frame[..., 1] > 90) & (frame[..., 0] < 60))[1]
    return columns.mean() / frame.shape[1] if len(columns) else None


def at(frames, second):
    return green_middle(frames[round(second * FPS)])


def test_an_inset_in_the_shot_before_leaves_with_it(folder):
    frames = drawn(PUSH, green(0, 1.2, in_shot=True))

    assert at(frames, 0.5) == pytest.approx(0.5, abs=0.02)
    assert at(frames, 1) == pytest.approx(1, abs=0.1)
    assert at(frames, 1.1) is None


def test_an_inset_in_the_next_shot_arrives_with_it(folder):
    frames = drawn(PUSH, green(0.8, 2, in_shot=True))

    assert at(frames, 0.9) is None
    assert at(frames, 1.1) == pytest.approx(0.27, abs=0.05)
    assert at(frames, 1.5) == pytest.approx(0.5, abs=0.02)


def test_an_inset_stays_over_the_transition_unless_it_is_in_the_shot(folder):
    frames = drawn(PUSH, green(0, 1.2))

    assert at(frames, 1.1) == pytest.approx(0.5, abs=0.02)


def test_both_shots_and_the_reel_can_have_insets_at_one_transition(folder):
    corner = {"x": 0.5, "y": 0.1, "width": 0.2, "height": 0.1}
    shadow = {"size": 0.01}
    frames = drawn(
        PUSH,
        green(0.8, 2, in_shot=True, shadow=shadow),
        {**green(0, 2), "box": corner},
        green(0, 1.2, in_shot=True, shadow=shadow),
    )

    middle = frames[round(1.1 * FPS)]
    assert green_middle(middle[:48]) == pytest.approx(0.5, abs=0.02)
    assert green_middle(middle[100:]) == pytest.approx(0.27, abs=0.05)


def test_an_inset_in_a_shot_fades_with_it(folder):
    frames = drawn(DIP, green(0, 1.2, in_shot=True))

    assert frames[FPS].max() < 40


def test_an_inset_in_a_shot_is_drawn_alike_before_the_transition(folder):
    inside, over = (drawn(SLIDE, green(0, 1.2, in_shot=way)) for way in (True, False))

    assert np.array_equal(inside[: round(0.7 * FPS)], over[: round(0.7 * FPS)])


def test_an_inset_that_outlasts_its_shot_is_refused(folder):
    refused = fails("build", edit_text(PUSH, green(0, 1.4, in_shot=True)))

    assert "Inset 1: in_shot makes it part of shot 1" in refused
    assert "from 0.000 to 1.200 s" in refused


def test_kept_insets_are_checked_against_new_cuts(folder):
    pmag("build", edit_text(PUSH, green(0, 1.2, in_shot=True)))
    clips = json.loads(edit_text(PUSH))["clips"]
    clips[0]["until"] = 0.7

    assert "in_shot" in fails("build", json.dumps({"clips": clips}))


def test_a_trim_that_takes_the_shot_from_under_its_inset_is_refused(folder):
    pmag("build", edit_text(PUSH, green(0, 1, in_shot=True)))

    assert "in_shot" in fails("edit", "trim", "1", "--out", "-0.6")


def test_formats_with_other_frame_rates_give_an_inset_to_the_same_shot(folder):
    pmag("build", edit_text(PUSH, green(18 / 30, 43 / 30)))
    cut = load_revision(folder)
    carrying = {
        carrying_shot(cut.insets[0], cut.clips, shot_frames(cut.clips, fps)[0], {})[0]
        for fps in (24, 30, 60)
    }

    assert carrying == {1}


def test_an_edit_whose_shots_were_picked_anew_can_still_be_changed(folder):
    pmag("build", edit_text(PUSH, green(0, 1.2, in_shot=True)))
    cut = load_revision(folder)
    first, second = cut.clips
    shorter = first.model_copy(update={"out": first.in_ + 0.7})
    add_revision(folder, cut, "assemble", [shorter, second])

    pmag("edit", "pin", "1")
    pmag("build", json.dumps({"sounds": []}))


def test_an_edit_with_a_deleted_clip_can_still_be_changed(folder):
    pmag("build", edit_text(PUSH, green(0, 1.2, in_shot=True)))
    found = folder.analysis / "shots.json"
    shots = json.loads(found.read_text())
    del shots["lengths"][load_revision(folder).clips[1].file]
    found.write_text(json.dumps(shots))

    pmag("edit", "pin", "1")
