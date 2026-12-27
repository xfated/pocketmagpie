import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import FPS, RED, STEPS, draft_frames, folder, trip

from pocketmagpie import edit, joins
from pocketmagpie.assemble import Clip, assemble_step, load_revision
from pocketmagpie.state import Busy, UserError, locked

__all__ = ["folder", "trip"]

CUT_FRAME = 15


def steps_after_red(**first):
    return {
        "clips": [
            {"clip": RED, "in": 0.5, "until": 0.5} | first,
            {"clip": STEPS, "in": 0.5, "until": 1.1},
        ]
    }


def layout(pieces, **more):
    return joins.layout(joins.Wanted(pieces, **more), 9 / 16)


def centres(found, **wanted):
    groups = joins.grouped(found, joins.Wanted("", **wanted))
    return [[piece.centre for piece in group] for group in groups]


@pytest.mark.parametrize(
    ("pieces", "count", "covers"),
    [("strips:6", 6, True), ("rows:4", 4, True), ("grid:3x5", 15, True)],
)
def test_level_pieces_fill_the_frame(pieces, count, covers):
    found = layout(pieces)
    area = sum(each.box["width"] * each.box["height"] for each in found.pieces)
    assert (len(found.pieces), found.covers_the_frame) == (count, covers)
    assert area == pytest.approx(1, abs=1e-4)


def test_blocks_fill_the_frame_and_change_with_the_seed():
    first, other = layout("blocks:8", seed=1), layout("blocks:8", seed=2)
    area = sum(each.box["width"] * each.box["height"] for each in first.pieces)
    assert area == pytest.approx(1, abs=1e-4)
    assert first.pieces != other.pieces


def test_given_boxes_and_objects_keep_their_order_and_leave_the_frame_open():
    boxes = layout("boxes", boxes=["0.7,0.5,0.2,0.2", "0.2,0.5,0.2,0.2"])
    objects = layout("objects", at=["0.7,0.5", "0.2,0.5"])
    assert centres(boxes) == centres(objects) == [[(0.7, 0.5)], [(0.2, 0.5)]]
    assert not boxes.covers_the_frame and not objects.covers_the_frame


@pytest.mark.parametrize(
    ("order", "firsts"),
    [
        ("left", [0.25, 0.25, 0.75, 0.75]),
        ("right", [0.75, 0.75, 0.25, 0.25]),
        ("snake", [0.25, 0.75, 0.75, 0.25]),
    ],
)
def test_pieces_land_in_the_chosen_order(order, firsts):
    groups = centres(layout("grid:2x2"), order=order)
    assert [group[0][0] for group in groups] == firsts


def test_a_diagonal_lands_together_and_together_counts_diagonals():
    found = layout("grid:3x3")
    assert [len(group) for group in centres(found, order="diagonal")] == [1, 2, 3, 2, 1]
    both = centres(found, order="diagonal", together=2)
    assert [len(group) for group in both] == [3, 5, 1]


def test_reverse_turns_the_order_around():
    found = layout("strips:3")
    assert centres(found, reverse=True) == centres(found)[::-1]


def span(cut, fps=30):
    return joins.Span(0, cut, cut, fps)


def frames(every, count, covers, fps=30, hits=()):
    return joins.landing_frames(
        every, count, span(60, fps), covers, lambda: list(hits), lambda beat: beat / 2
    )


@pytest.mark.parametrize(
    ("fps", "covering", "open_"),
    [
        (30, [53, 55, 58, 60], [50, 53, 55, 58]),
        (24, [54, 56, 58, 60], [52, 54, 56, 58]),
    ],
)
def test_seconds_apart_count_back_from_the_cut(fps, covering, open_):
    assert frames("0.08", 4, True, fps) == covering
    assert frames("0.08", 4, False, fps) == open_


def test_hits_give_the_last_ones_before_the_cut():
    assert frames("hits", 3, True, hits=[10, 30, 30, 50, 60, 70]) == [30, 50, 60]
    assert frames("hits", 2, False, hits=[10, 30, 50]) == [30, 50]
    with pytest.raises(UserError, match="only 1 song hits.*Fix: "):
        frames("hits", 3, True, hits=[50])


def test_hits_and_steps_before_the_shot_are_left_to_it_but_given_times_are_kept():
    inside = joins.Span(40, 60, 60, 30)

    def of(every, count):
        return joins.landing_frames(
            every, count, inside, True, lambda: [10, 30, 50], lambda beat: beat
        )

    with pytest.raises(UserError, match="only 1 song hits in the shot"):
        of("hits", 3)
    with pytest.raises(UserError, match="before the shot before the cut"):
        of("0.4", 3)
    assert of("0.5,1.0,2.0", 3) == [15, 30, 60]


def test_times_and_beats_name_each_landing():
    assert frames("0.5,2b,2.0", 3, True) == [15, 30, 60]
    with pytest.raises(UserError, match="on the cut.*Fix: "):
        frames("0.5,1.5", 2, True)


@pytest.mark.parametrize("every", ["0.01", "1"])
def test_seconds_that_share_a_frame_or_start_too_early_are_refused(every):
    with pytest.raises(UserError, match="Fix: "):
        frames(every, 5, True)


def shot(**more):
    given = {"slot": 2, "shot": STEPS, "file": "f", "in": 1, "out": 2, "why": ""}
    return Clip.model_validate(given | more)


@pytest.mark.parametrize(
    ("clip", "length", "starts"),
    [
        (shot(), 3, 0.5),
        (shot(speed=2), 3, 0),
        (shot(**{"in": 0.2}), 3, None),
        (shot(reverse=True), 3, 1.9),
        (shot(reverse=True), 2.2, None),
    ],
)
def test_the_next_clip_plays_in_so_that_it_meets_its_first_frame(clip, length, starts):
    assert joins.playing_in(clip, joins.Span(0, 15, 18, 30), length) == starts


def test_too_little_footage_freezes_the_first_frame():
    made, [warning] = joins.next_shot_inset(
        {"clip": STEPS},
        shot(**{"in": 0.2}),
        joins.Span(0, 15, 15, 30),
        {"matte": "boxes"},
        (30, 3),
        still=False,
    )
    assert (made["freeze"], made["in"]) == (True, 0.2)
    assert "too little footage" in warning


@pytest.mark.parametrize(("still", "speed"), [(True, 1), (False, 3)])
def test_a_steadied_next_shot_that_is_frozen_is_warned_about(still, speed):
    _, warnings = joins.next_shot_inset(
        {"clip": STEPS, "steady": {"hold": 1}},
        shot(speed=speed),
        joins.Span(0, 15, 15, 30),
        {"matte": "boxes"},
        (30, 3),
        still=still,
    )
    assert any("steadied" in each for each in warnings)


def brightness(frames, number, x=0.5, y=0.5):
    height, width = frames.shape[1:3]
    return int(frames[number, int(y * height), int(x * width), 1])


@pytest.mark.parametrize("still", [False, True])
def test_the_pieces_meet_the_next_shot_at_the_cut(folder, still):
    pmag("build", json.dumps(steps_after_red()))
    done = pmag(
        "edit",
        "join",
        1,
        "--pieces",
        "strips:3",
        "--every",
        0.1,
        *(["--still"] if still else []),
    )
    assert [each["at"] for each in done["landings"]] == [0.3, 0.4, 0.5]
    frames = draft_frames()
    first_strip = 1 / 6
    seen = [brightness(frames, n, first_strip) for n in range(9, CUT_FRAME + 1)]
    steps = np.diff(seen)
    if still:
        assert np.abs(steps).max() <= 3
    else:
        assert np.all(np.abs(steps - 9.3) <= 3), seen
    assert frames[8, 160, 30, 0] > 150 > frames[CUT_FRAME - 1, 160, 150, 1]


def test_a_flash_paints_only_the_box_that_landed(folder):
    pmag("build", json.dumps(steps_after_red()))
    pmag(
        "edit",
        "join",
        1,
        "--pieces",
        "boxes",
        "--box",
        "0.25,0.5,0.4,0.4",
        "--box",
        "0.75,0.5,0.4,0.4",
        "--every",
        0.2,
        "--flash",
        "#0000ff",
        "--flash-seconds",
        0.1,
    )
    frames = draft_frames()

    def blue(number, x):
        red, green, blue_ = frames[number, 160, int(x * 180)].astype(int)
        return bool(blue_ > 200 and red < 60 and green < 60)

    assert [(blue(n, 0.25), blue(n, 0.75)) for n in (3, 6, 9, 12)] == [
        (True, False),
        (False, False),
        (False, True),
        (False, False),
    ]


def test_a_covering_join_with_a_flash_runs_on_past_the_cut(folder):
    pmag("build", json.dumps(steps_after_red(then={"transition": "dip"})))
    done = pmag(
        "edit", "join", 1, "--pieces", "rows:2", "--every", 0.2, "--flash", "white"
    )
    [inset] = load_revision(folder).insets
    assert (inset.from_, inset.to) == (0.3, round((CUT_FRAME + 1) / FPS, 6))
    assert load_revision(folder).clips[0].then.transition == "cut"
    assert any("replaced by a cut" in each for each in done["warnings"])


def test_a_second_join_is_refused_until_it_replaces_the_first(folder):
    pmag("build", json.dumps(steps_after_red()))
    join = ["edit", "join", 1, "--pieces", "strips:2", "--every", 0.1]
    pmag(*join)
    assert "--replace" in fails(*join)
    again = pmag(*join, "--replace", "--order", "right")
    assert again["insets"] == [
        1,
    ]
    assert again["replaced"] == [{"inset": 1, "clip": STEPS}]
    assert len(load_revision(folder).insets) == 1


def clone(clip, **more):
    matte = {"pieces": [{"at": [0.5, 0.5], "lands": 0, "of": "people"}]}
    return {
        "clip": clip,
        "in": 2.0,
        "from": 0,
        "to": 0.5,
        "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1},
        "window": True,
        "matte": {"matte": "subject", "settings": matte},
    } | more


@pytest.mark.parametrize(
    "options",
    [
        ["--stays", "0.5,0.5"],
        ["--show", f"{RED}@0", "--show", f"{STEPS}@1"],
    ],
)
def test_replace_takes_out_the_whole_join_and_leaves_hand_made_clones(folder, options):
    clones = [clone(RED), clone(STEPS)]
    pmag("build", json.dumps(steps_after_red() | {"insets": clones}))
    join = ["edit", "join", 1, "--pieces", "rows:2", "--every", 0.1, *options]
    first = pmag(*join)

    again = pmag(*join, "--replace")

    assert [each["inset"] for each in again["replaced"]] == first["insets"]
    assert again["insets"] == first["insets"]
    assert [each.in_ for each in load_revision(folder).insets[:2]] == [2.0, 2.0]


def test_the_new_insets_take_the_old_places_and_links_follow():
    def over(number):
        matte = {"matte": "string", "settings": {"over": {"inset": number}}}
        return {"clip": RED, "matte": matte}

    laid = [{"clip": "old"}, over(3), {"clip": "other"}, over(1)]

    swap = joins.swapped(laid, {0}, [{"clip": "a"}, {"clip": "b"}], True, "join")

    assert [each["clip"] for each in swap.insets[:2]] == ["a", "b"]
    assert swap.added == [1, 2]
    assert swap.insets[2]["matte"]["settings"]["over"] == {"inset": 4}
    assert "over" not in swap.insets[4]["matte"]["settings"]
    assert "was taken out" in swap.warnings[0]


def test_frozen_pieces_that_flash_cover_the_next_shot_no_longer_than_the_flash(folder):
    pmag("build", json.dumps(steps_after_red()))
    done = pmag(
        "edit",
        "join",
        1,
        "--pieces",
        "strips:3",
        "--every",
        0.1,
        "--still",
        "--flash",
        "white",
        "--flash-seconds",
        0.2,
        "--dry-run",
    )
    [inset] = done["added"]
    boxes = inset["matte"]["settings"]["boxes"]
    assert [each.get("until") for each in boxes] == [0.5, 0.6, None]


@pytest.mark.parametrize("every", ["nan", "0.1,inf", "-1,0.5", "-1b,0.5"])
def test_times_that_are_no_time_in_the_reel_are_refused(every):
    with pytest.raises(UserError, match="Fix: "):
        frames(every, 2, True)


@pytest.mark.parametrize(
    "command",
    [
        ["edit", "join", 1, "--pieces", "rows:2", "--every", 0.1],
        ["edit", "pop", 2, "--pieces", "rows:2", "--every", 0.1],
    ],
)
def test_the_cut_is_held_from_reading_the_plan_to_writing_it(
    folder, monkeypatch, command
):
    pmag("build", json.dumps(steps_after_red()))
    show, refusals = edit.show, []

    def another_command():
        with locked(assemble_step(folder).lock, patience=0):
            pass

    def show_while_another_tries(*args, **kwargs):
        with ThreadPoolExecutor() as other:
            refusals.append(other.submit(another_command).exception())
        return show(*args, **kwargs)

    monkeypatch.setattr(edit, "show", show_while_another_tries)
    pmag(*command, "--dry-run")

    assert isinstance(refusals[0], Busy)


def test_a_dry_run_changes_nothing(folder):
    pmag("build", json.dumps(steps_after_red()))
    before = load_revision(folder).revision
    done = pmag(
        "edit",
        "join",
        1,
        "--pieces",
        "objects",
        "--at",
        "0.3,0.6",
        "--cells",
        "9x16",
        "--stays",
        "0.5,0.5",
        "--every",
        0.1,
        "--dry-run",
    )
    pieces, stays = done["added"]
    assert pieces["matte"]["cells"] == {"columns": 9, "rows": 16}
    assert (stays["clip"], stays["in"], stays["to"]) == (RED, 0.9, 0.5)
    assert {"x", "y"} <= stays["crops"]["reels_vertical"].keys()
    assert load_revision(folder).revision == before


def test_other_clips_get_one_inset_a_landing(folder):
    pmag("build", json.dumps(steps_after_red()))
    done = pmag(
        "edit",
        "join",
        1,
        "--pieces",
        "rows:3",
        "--every",
        0.1,
        "--show",
        f"{RED}@0",
        "--show",
        f"{STEPS}@1",
        "--dry-run",
    )
    assert [each["clip"] for each in done["added"]] == [RED, STEPS, RED]
    assert [each["from"] for each in done["added"]] == [0.2, 0.3, 0.4]


@pytest.mark.parametrize(
    ("options", "says"),
    [
        (["--pieces", "stripes:3"], "is not complete"),
        (["--pieces", "boxes"], "is not complete"),
        (["--pieces", "strips:3", "--at", "0.5,0.5"], "--at works only"),
        (
            ["--pieces", "strips:9", "--every", "0.1"],
            "before the shot before the cut starts",
        ),
    ],
)
def test_a_join_that_cannot_be_made_is_refused(folder, options, says):
    pmag("build", json.dumps(steps_after_red()))
    refusal = fails("edit", "join", 1, *options)
    assert says in refusal
    assert "Fix: " in refusal


def test_stays_is_refused_when_a_piece_lands_before_its_shot(folder):
    plan = steps_after_red()
    plan["clips"].insert(0, {"clip": RED, "in": 0, "until": 0.3})
    pmag("build", json.dumps(plan))
    refusal = fails(
        "edit",
        "join",
        2,
        "--pieces",
        "strips:4",
        "--every",
        "0.2,0.3,0.4,0.5",
        "--stays",
        "0.5,0.5",
        "--dry-run",
    )
    assert "inside the shot" in refusal


def retimed(folder, shot, change):
    plan = edit.show(folder, as_seconds=True)
    plan["clips"][shot] |= change
    pmag("build", json.dumps(plan))


@pytest.mark.parametrize(
    ("shot", "change"),
    [
        (0, {"until": 0.4}),
        (0, {"until": 0.6}),
        (0, {"speed": 2}),
        (1, {"until": 1.0}),
        (1, {"speed": 1.5}),
    ],
)
@pytest.mark.parametrize("stays", [(), ("--stays", "0.5,0.5")])
def test_a_join_is_still_replaced_after_either_shot_is_retimed(
    folder, shot, change, stays
):
    pmag("build", json.dumps(steps_after_red()))
    join = ["edit", "join", 1, "--pieces", "strips:3", "--every", 0.1, *stays]
    first = pmag(*join)
    retimed(folder, shot, change)

    assert "--replace" in fails(*join)
    again = pmag(*join, "--replace")

    assert [each["inset"] for each in again["replaced"]] == first["insets"]
    assert [each.made_by for each in load_revision(folder).insets] == (
        ["join"] * len(first["insets"])
    )


def test_a_hand_made_split_screen_that_ends_on_the_cut_stays(folder):
    panel = {"x": 0.25, "y": 0.5, "width": 0.5, "height": 1, "lands": 0.2}
    split = clone(STEPS, matte={"matte": "boxes", "settings": {"boxes": [panel]}})
    pmag("build", json.dumps(steps_after_red() | {"insets": [split]}))

    done = pmag("edit", "join", 1, "--pieces", "rows:2", "--every", 0.1)

    assert (done["replaced"], done["insets"]) == ([], [2])
    assert [
        each.get("made_by") for each in edit.show(folder, as_seconds=True)["insets"]
    ] == [None, "join"]
