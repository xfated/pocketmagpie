import json
import random
import shlex
from pathlib import Path

import numpy as np
import pytest
import test_draft
import test_transitions
from helpers import build_two_shots, fails, pmag
from typer.testing import CliRunner

from pocketmagpie import draft, sheets
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.cutout_checks import set_check
from pocketmagpie.hard_moves import (
    Stretch,
    drawing_commands,
    hard_moves,
    note_viewed,
    shows,
    stretches_of,
)
from pocketmagpie.presets import change_folder
from pocketmagpie.render import Still

trip = test_transitions.trip
folder = test_transitions.folder
finder = test_draft.finder


@pytest.fixture(autouse=True)
def quick_stills(request, monkeypatch):
    if request.node.get_closest_marker("real_stills"):
        return
    monkeypatch.setattr(
        sheets,
        "reel_frames_shared_with_drafts",
        lambda folder, cut, name, frames: {
            f: Still(Path("made.mp4"), f) for f in frames
        },
    )
    monkeypatch.setattr(sheets, "_sheet", lambda *_: np.zeros((8, 8, 3), np.uint8))


def check_first_draft_is_let_through(folder):
    draft._require_hard_moves_viewed_before_a_first_draft(folder)


def check_that_drawing_and_viewing_lets_the_draft_through(folder):
    run_the_printed_commands(refused())
    note_viewed(folder)
    check_first_draft_is_let_through(folder)


DROPS = {"transition": "drops", "length": 0.2}


def white_box(start, end, **settings):
    wipe = {"matte": "wipe", "settings": {"angle": 0.0}}
    box = {"colour": "white", "x": 0.5, "y": 0.5, "width": 0.3, "height": 0.2}
    settings = box | {"mask": wipe} | settings
    return {"effect": "flat", "from": start, "to": end, "settings": settings}


def shots(folder, monkeypatch, *, first=0.4, then=DROPS, effects=(), insets=()):
    build_two_shots(folder, monkeypatch)
    plan = [
        {"clip": "c001", "in": 0, "until": first},
        {"clip": "c001", "in": 1.0, "until": first + 0.5, "then": then},
        {"clip": "c002", "in": 0.5, "until": first + 1.1},
    ]
    edit = {"clips": plan, "effects": list(effects), "insets": list(insets)}
    return pmag("build", json.dumps(edit))


def moves(folder):
    return hard_moves(folder, load_revision(folder))


def whats(folder):
    return [each.place.what for each in moves(folder)]


def refused(*args):
    result = CliRunner().invoke(app, ["draft", *args])
    assert result.exit_code == 1, result.stdout
    return result.stderr


def printed_commands(refusal):
    [line] = [line for line in refusal.splitlines() if line.startswith("Fix: ")]
    return [shlex.split(each) for each in line.removeprefix("Fix: ").split("; ")]


def run_the_printed_commands(refusal):
    for command in printed_commands(refusal):
        assert command[0] == "pmag" and command[-1] == "--json"
        pmag(*command[1:-1])


FOUND = json.dumps(
    [{"time": "0.90", "worst": "a flat patch", "where": "middle", "rating": 3}]
)


def draw_and_view():
    run_the_printed_commands(refused())
    return pmag("draft", "--viewed", FOUND)


def sheets_of(refusal):
    return [Path(line) for line in refusal.splitlines() if line.endswith(".jpg")]


def keys(folder):
    return {stretch.key for move in moves(folder) for stretch in move.stretches}


def blur(start, end, amount=0.02):
    settings = {"amount": amount}
    return {"effect": "blur", "from": start, "to": end, "settings": settings}


def joined_by_hand(folder, monkeypatch, *effects, first=0.4):
    cut = {"transition": "cut"}
    return shots(folder, monkeypatch, first=first, then=cut, effects=effects)


def test_the_hard_moves_of_an_edit(folder, monkeypatch):
    box = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}
    inset = {"clip": "c002", "in": 0.5, "from": 0, "to": 0.3, "box": box}
    wipe = {"matte": "wipe", "settings": {"angle": 0.0}}
    shots(
        folder,
        monkeypatch,
        effects=[white_box(0.6, 0.8), white_box(0.6, 0.8, mask=None)],
        insets=[
            inset,
            inset | {"matte": wipe},
            inset | {"matte": wipe, "within": wipe},
        ],
    )

    assert sorted(whats(folder)) == [
        "drops of 6 frames",
        "effect flat with mask",
        "inset c002 with a wipe matte",
        "inset c002 with a wipe matte within a wipe matte",
    ]


@pytest.mark.parametrize("name", ["mix", "dip", "cut"])
def test_a_plain_join_is_no_hard_move(folder, monkeypatch, name):
    shots(folder, monkeypatch, then={"transition": name})

    assert moves(folder) == []
    check_first_draft_is_let_through(folder)


@pytest.mark.parametrize(
    ("span", "stretches"),
    [
        (range(30, 40), {"": range(27, 43)}),
        (range(36), {"": range(39)}),
        (range(30, 67), {":lands": range(27, 48), ":leaves": range(49, 70)}),
        (range(60, 100), {":lands": range(57, 78), ":leaves": range(82, 100)}),
    ],
)
def test_a_long_move_is_looked_at_where_it_lands_and_leaves(span, stretches):
    found = stretches_of("", span, 30, 100)
    assert {each.key: each.around for each in found} == stretches


@pytest.mark.parametrize(
    ("frames", "enough"),
    [
        ([11, 13, 15, 17, 19], True),
        ([10, 12, 16, 18, 19], False),
        ([13, 15, 17, 19], False),
        ([10, 12, 14, 16], False),
        ([0, 1, 2, 3, 4, 5], False),
    ],
)
def test_what_counts_as_drawn(frames, enough):
    assert shows(frames, range(10, 20), 40) is enough


@pytest.mark.parametrize("fps", [8, 23.976, 24, 25, 29.97, 30, 36, 50, 59.94, 60, 120])
def test_the_commands_draw_every_stretch_they_were_made_for(folder, fps):
    chance = random.Random(int(fps * 1000))
    for _ in range(300):
        total = chance.randint(1, int(40 * fps))
        spans = []
        for _ in range(chance.randint(1, 5)):
            first = chance.randrange(total)
            longest = chance.choice([2, int(fps), int(3 * fps)])
            spans.append(range(first, min(first + chance.randint(1, longest), total)))
        stretches = [
            stretch
            for number, span in enumerate(spans)
            for stretch in stretches_of(str(number), span, fps, total)
        ]

        drawn = []
        for command in drawing_commands(stretches, fps):
            words = shlex.split(command)
            options = dict(zip(words[3:-1:2], words[4:-1:2], strict=True))
            made = sheets._stills(
                "The edit",
                fps,
                total / fps,
                float(options["--start"]),
                float(options["--end"]),
                int(options["--count"]),
            )
            assert 1 <= int(options["--count"]) <= sheets.MAX_STILLS
            drawn.append([int(frame) for frame in made.frames])

        for stretch in stretches:
            assert any(shows(frames, stretch.move, fps) for frames in drawn), stretch


def test_stills_of_a_command_are_close_together(folder):
    [command] = drawing_commands([Stretch("a", range(36, 64), range(30, 70))], 60)

    assert command == ("pmag frames --edit --start 0.5 --end 1.166 --count 14 --json")


@pytest.mark.real_stills
def test_running_the_printed_commands_lets_the_first_draft_through(folder, monkeypatch):
    shots(
        folder,
        monkeypatch,
        effects=[white_box(0, 0.04), white_box(0.2, 1.45), white_box(1.46, 1.5)],
    )
    sixty = {"presets": {"formats": {"reels_vertical": {"fps": 60}}}}
    change_folder(folder, sixty)

    refusal = refused()

    assert "drops of" in refusal and "effect flat with mask" in refusal
    assert "one new viewer (build-edit)" in refusal
    assert "not in one line with pmag draft" in refusal
    assert "--rough is only for the rough drafts of explore" in refusal
    assert "--viewed" not in refusal
    run_the_printed_commands(refusal)

    unseen = refused()

    assert "drops of" in unseen and "effect flat with mask" in unseen
    assert "start one new viewer with only these files" in unseen
    assert "pmag draft --viewed '<the last viewer's JSON list>'" in unseen
    assert "pmag frames" not in unseen
    sheets = sheets_of(unseen)
    assert sheets and len(set(sheets)) == len(sheets)
    assert all(sheet.exists() for sheet in sheets)
    assert pmag("draft", "--viewed", FOUND)["review"]["revision"]


def test_a_changed_move_after_a_draft_is_not_refused(folder, monkeypatch):
    shots(folder, monkeypatch)
    draw_and_view()

    shots(folder, monkeypatch, then={"transition": "planet", "length": 0.2})

    check_first_draft_is_let_through(folder)


def test_a_move_that_only_shifts_in_time_stays_drawn(folder, monkeypatch):
    wipe = {"matte": "wipe", "settings": {"angle": 0.0}}
    box = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}

    def placed(first):
        inset = {"clip": "c002", "in": 0.5, "from": first + 0.6, "to": first + 0.9}
        shots(
            folder,
            monkeypatch,
            first=first,
            effects=[white_box(first + 0.6, first + 0.9)],
            insets=[inset | {"box": box, "matte": wipe}],
        )

    placed(0.4)
    run_the_printed_commands(refused())
    before = keys(folder)

    placed(0.7)

    assert keys(folder) == before
    assert "start one new viewer" in refused()
    note_viewed(folder)
    check_first_draft_is_let_through(folder)


def test_a_viewed_move_that_changes_is_drawn_and_viewed_again(folder, monkeypatch):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())
    changes = json.dumps([{"set": "clips/2/then/transition", "to": "planet"}])

    refusal = refused("--viewed", "[]", "--changes", changes)

    assert "planet of" in refusal and "no stills that show them" in refusal
    run_the_printed_commands(refusal)
    assert "start one new viewer" in refused()


def test_only_the_undrawn_moves_are_told_while_some_are_undrawn(folder, monkeypatch):
    box = white_box(0.1, 0.3)
    shots(folder, monkeypatch, effects=[box])
    drops = printed_commands(refused())[-1]
    pmag(*drops[1:-1])

    refusal = refused()

    assert "effect flat with mask" in refusal and "drops of" not in refusal
    assert "--viewed" not in refusal


def test_a_move_whose_sheet_is_gone_is_not_drawn(folder, monkeypatch):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())
    for sheet in sheets_of(refused()):
        sheet.unlink()

    assert "no stills that show them" in refused("--viewed", "[]")


@pytest.mark.parametrize(
    "answer",
    [
        "looks fine",
        "{}",
        '[{"time": "0.00"}]',
        '[{"time": "0", "worst": "x", "where": "y", "rating": 11}]',
    ],
)
def test_viewed_takes_only_the_list_of_a_viewer(folder, monkeypatch, answer):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())

    refusal = fails("draft", "--viewed", answer)

    assert '"rating"' in refusal
    assert "start one new viewer" in refused()


@pytest.mark.parametrize("other", [["--page", "2"], ["--rough"]])
def test_viewed_goes_with_neither_a_later_page_nor_rough(folder, monkeypatch, other):
    shots(folder, monkeypatch)

    assert "--viewed" in fails("draft", "--viewed", "[]", *other)


def test_a_cut_with_short_effects_at_it_is_a_hard_move(folder, monkeypatch):
    flat = white_box(0.8, 0.9, mask=None)
    joined_by_hand(folder, monkeypatch, flat, blur(0.93, 1.1))

    [move] = moves(folder)

    assert move.place.what == "cut from shot 2 to shot 3 with flat, blur"
    assert move.place.span == range(24, 33)
    assert "with flat, blur" in refused()
    check_that_drawing_and_viewing_lets_the_draft_through(folder)


@pytest.mark.parametrize(
    "effect",
    [blur(0.2, 1.5), blur(1.1, 1.3), blur(0.4, 0.9), white_box(0.8, 0.9)],
    ids=["long", "away from the cut", "fills one shot", "masked"],
)
def test_what_is_no_join_by_hand(folder, monkeypatch, effect):
    joined_by_hand(folder, monkeypatch, effect)

    assert [each for each in whats(folder) if each.startswith("cut")] == []


def test_the_same_join_by_hand_at_every_cut_is_looked_at_once(folder, monkeypatch):
    joined_by_hand(folder, monkeypatch, blur(0.3, 0.5), blur(0.8, 1.0))
    assert whats(folder) == ["cut from shot 1 to shot 2 with blur"]

    joined_by_hand(folder, monkeypatch, blur(0.3, 0.5), blur(0.8, 1.1))
    assert len(whats(folder)) == 2


def test_words_at_a_cut_are_no_join_by_hand(folder, monkeypatch):
    monkeypatch.setattr(
        "pocketmagpie.layers.text.installed_font", lambda name: (name, name)
    )
    settings = {"words": "Hi", "font": "Helvetica", "size": 0.1, "colour": "white"}
    words = {"effect": "text", "from": 0.8, "to": 1.0, "settings": settings}

    joined_by_hand(folder, monkeypatch, words)

    assert moves(folder) == []


def test_a_join_by_hand_keeps_its_key_only_while_it_looks_the_same(folder, monkeypatch):
    def key(first=0.4, amount=0.02, then_in=0.5):
        effect = blur(first + 0.4, first + 0.6, amount)
        joined_by_hand(folder, monkeypatch, effect, first=first)
        if then_in != 0.5:
            changes = [{"set": "clips/3/in", "to": then_in}]
            pmag("build", "--changes", json.dumps(changes))
        [found] = keys(folder)
        return found

    made = key()

    assert key(first=0.7) == made
    assert key(amount=0.05) != made
    assert key(then_in=0.6) != made


def test_the_cut_of_a_long_join_by_hand_is_drawn_too(folder, monkeypatch):
    joined_by_hand(folder, monkeypatch, blur(0.2, 0.9), blur(0.9, 1.45))

    [move] = [each for each in moves(folder) if "to shot 3" in each.place.what]

    assert any(26 in each.move and 27 in each.move for each in move.stretches)
    check_that_drawing_and_viewing_lets_the_draft_through(folder)


def test_a_changed_move_has_to_be_drawn_again(folder, monkeypatch):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())

    shots(folder, monkeypatch, then={"transition": "planet", "length": 0.2})

    assert "planet of" in refused()


def test_too_few_stills_do_not_count_as_drawn(folder, monkeypatch):
    shots(folder, monkeypatch)

    pmag("frames", "--edit", "--count", "12")

    assert "drops of 6 frames: its stills were too few or too far apart" in refused()


def test_a_drawn_move_says_it_changed_after_the_edit_did(folder, monkeypatch):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())

    pmag("edit", "grade", "--contrast", 0.2)

    assert "an earlier one was drawn, but the move, the shots under it" in refused()


def test_a_new_move_beside_an_unchanged_one_is_not_called_changed(folder, monkeypatch):
    shots(folder, monkeypatch, effects=[white_box(0.1, 0.3)])
    run_the_printed_commands(refused())

    shots(folder, monkeypatch, effects=[white_box(0.1, 0.3), white_box(1.1, 1.3)])

    refusal = refused()
    assert "effect flat with mask" in refusal
    assert "changed since" not in refusal


def test_a_changed_move_beside_one_like_it_is_called_changed(folder, monkeypatch):
    unchanged = white_box(1.1, 1.3)
    shots(folder, monkeypatch, effects=[white_box(0.1, 0.3), unchanged])
    run_the_printed_commands(refused())

    shots(folder, monkeypatch, effects=[white_box(0.1, 0.3, x=0.4), unchanged])

    assert "changed since" in refused()


def test_a_new_move_like_one_that_was_drawn_again_is_not_called_changed(
    folder, monkeypatch
):
    changed = white_box(0.1, 0.3, x=0.4)
    for box in (white_box(0.1, 0.3), changed):
        shots(folder, monkeypatch, effects=[box])
        run_the_printed_commands(refused())

    shots(folder, monkeypatch, effects=[changed, white_box(1.1, 1.3)])

    assert "changed since" not in refused()


@pytest.mark.parametrize("viewed", [False, True])
def test_a_copied_workflow_keeps_what_was_drawn_and_viewed(folder, monkeypatch, viewed):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())
    if viewed:
        note_viewed(folder)

    pmag("workflow", "new", "Two", "--copy")

    if viewed:
        check_first_draft_is_let_through(folder)
    else:
        assert "start one new viewer" in refused()


def test_a_draft_of_render_is_not_one_that_was_looked_at(folder, monkeypatch):
    shots(folder, monkeypatch)
    pmag("render", "--draft")

    assert "drops of" in refused()


def test_a_rough_draft_skips_the_check_and_does_not_open_the_gate(folder, monkeypatch):
    shots(folder, monkeypatch)

    rough = pmag("draft", "--rough")

    assert "next" not in rough
    assert "drops of" in refused()


def test_a_rough_draft_after_a_real_one_does_not_close_the_gate(folder, monkeypatch):
    shots(folder, monkeypatch, then={"transition": "cut"})
    pmag("draft")
    shots(folder, monkeypatch)
    pmag("draft", "--rough")

    check_first_draft_is_let_through(folder)


def test_a_draft_says_to_send_all_of_it_to_a_viewer(folder, monkeypatch):
    shots(folder, monkeypatch, then={"transition": "cut"})

    drafted = pmag("draft")
    printed = CliRunner().invoke(app, ["draft"]).stdout

    assert "pmag frames --draft --whole --json" in drafted["next"]
    assert "one new viewer" in drafted["next"]
    assert drafted["next"] in printed


@pytest.mark.real_stills
def test_stills_of_the_edit_make_the_cut_outs_and_list_them(
    folder, monkeypatch, finder
):
    build_two_shots(folder, monkeypatch)
    pmag("build", test_draft.edit_with_a_new_cut_out())

    drawn = pmag("frames", "--edit")
    result = CliRunner().invoke(app, ["frames", "--edit"])

    [cutout] = drawn["cutouts"]
    assert cutout["clip"] == "c002" and cutout["of"] == "people"
    assert "Cut-out of c002" in result.stdout
    assert f"pmag check-cutout {cutout['id']} " in result.stdout
    set_check(folder, cutout["id"], True, "the box", "all of it")
    assert "cutouts" not in pmag("frames", "--edit")


def test_a_refused_draft_that_built_nothing_says_no_revision(folder, monkeypatch):
    shots(folder, monkeypatch)
    changes = '[{"set": "clips/3/until", "to": 1.4}]'

    assert "Revision" not in refused()
    assert "isn't finished" in fails("draft", "--changes", changes)
