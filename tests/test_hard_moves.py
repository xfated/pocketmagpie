import json
import random
import shlex

import pytest
import test_draft
import test_transitions
from helpers import build_two_shots, fails, pmag
from typer.testing import CliRunner

from pocketmagpie import sheets
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.cutout_checks import set_check
from pocketmagpie.hard_moves import (
    Stretch,
    drawing_commands,
    hard_moves,
    shows,
    stretches_of,
)
from pocketmagpie.presets import change_folder

trip = test_transitions.trip
folder = test_transitions.folder
finder = test_draft.finder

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
    assert pmag("draft")["review"]["revision"]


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


@pytest.mark.parametrize("fps", [24, 30, 60])
def test_running_the_printed_commands_lets_the_first_draft_through(
    folder, monkeypatch, fps
):
    change_folder(folder, {"presets": {"formats": {"reels_vertical": {"fps": fps}}}})
    shots(
        folder,
        monkeypatch,
        effects=[white_box(0, 0.04), white_box(0.2, 1.45), white_box(1.46, 1.5)],
    )

    refusal = refused()

    assert "drops of" in refusal and "effect flat with mask" in refusal
    assert "one new viewer (build-edit)" in refusal
    assert "--rough is only for the rough drafts of explore" in refusal
    run_the_printed_commands(refusal)
    assert pmag("draft")["review"]["revision"]


def test_a_changed_move_after_a_draft_is_not_refused(folder, monkeypatch):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())
    pmag("draft")

    shots(folder, monkeypatch, then={"transition": "planet", "length": 0.2})

    assert pmag("draft")["review"]["revision"]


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
    before = {key.key for move in moves(folder) for key in move.stretches}

    placed(0.7)

    assert {key.key for move in moves(folder) for key in move.stretches} == before
    assert pmag("draft")["review"]["revision"]


def test_a_changed_move_has_to_be_drawn_again(folder, monkeypatch):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())

    shots(folder, monkeypatch, then={"transition": "planet", "length": 0.2})

    assert "planet of" in refused()


def test_too_few_stills_do_not_count_as_drawn(folder, monkeypatch):
    shots(folder, monkeypatch)

    pmag("frames", "--edit", "--count", "12")

    assert "drops of" in refused()


def test_a_copied_workflow_keeps_what_was_drawn(folder, monkeypatch):
    shots(folder, monkeypatch)
    run_the_printed_commands(refused())

    pmag("workflow", "new", "Two", "--copy")

    assert pmag("draft")["review"]["revision"]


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

    assert pmag("draft")["review"]["revision"]


def test_a_draft_says_to_send_all_of_it_to_a_viewer(folder, monkeypatch):
    shots(folder, monkeypatch, then={"transition": "cut"})

    drafted = pmag("draft")
    printed = CliRunner().invoke(app, ["draft"]).stdout

    assert "pmag frames --draft --whole --json" in drafted["next"]
    assert "one new viewer" in drafted["next"]
    assert drafted["next"] in printed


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
