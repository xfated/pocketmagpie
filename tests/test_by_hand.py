import json
import shutil
import threading

import numpy as np
import pytest
import test_server
import test_transitions
from helpers import build_two_shots, fails, ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie import by_hand, render, tools
from pocketmagpie.analyse import load_shots
from pocketmagpie.assemble import (
    BY_HAND_REASON,
    load_revision,
    used_parts,
)
from pocketmagpie.by_hand import changeable
from pocketmagpie.cli import app
from pocketmagpie.comments import add_comment, comments, describe, finish_comment
from pocketmagpie.picks import pick_gaps
from pocketmagpie.project import change_settings, project_settings
from pocketmagpie.proxies import clips
from pocketmagpie.render import Rendered, rendered
from pocketmagpie.state import UserError, activities, fingerprint, locked
from pocketmagpie.tools import run_tool

trip = test_transitions.trip
folder = test_transitions.folder
address = test_server.address
post = test_server.post

TITLE = {"words": "DAY ONE", "font": "DejaVu Sans", "size": 0.05, "colour": "white"}
SMOOTHED = {"smoothing": 1, "edges": "zoom"}
SLIDE = {"transition": "slide", "length": 0.2}
DIP = {"transition": "dip", "length": 0.2}
WARM = {"warmth": 0.2}


@pytest.fixture
def three_shots(folder, monkeypatch, drawn):
    build_two_shots(folder, monkeypatch)
    return folder


@pytest.fixture
def drawn_at_once(monkeypatch):
    def draw(folder, *, final):
        return Rendered(files=[], revision=load_revision(folder).revision, warnings=[])

    monkeypatch.setattr(by_hand, "render", draw)


def shot(clip="c001", start=1.5, **more):
    return {"clip": clip, "in": start} | more


def build(middle=None, first=None, last=None, **parts):
    shots = [first or shot(start=0), middle or shot(), last or shot("c002", 0.5)]
    placed = [{"until": n * 0.5} | each for n, each in enumerate(shots, 1)]
    return pmag("build", json.dumps({"clips": placed} | parts))


def zoom(*values):
    keys = [{"at": 0.5 + n * 0.2, "value": value} for n, value in enumerate(values)]
    return {"move": "frame", "settings": {"zoom": keys}}


def effect(name, start, end, **settings):
    return {"effect": name, "from": start, "to": end, "settings": settings}


def text(start=0, end=1.5, **settings):
    return effect("text", start, end, **TITLE | settings)


def inset(start, end, clip="c002"):
    box = {"width": 0.5, "height": 0.5}
    return {"clip": clip, "in": 0, "box": box, "from": start, "to": end}


def collage_that_opens(start, end, clip):
    cells = [{"clip": each, "in": 0} for each in ("c002", clip)]
    opens = {"cell": 2, "from": start + 0.2}
    placed = {"from": start, "to": end, "columns": 2, "spacing": 0.1}
    return placed | {"cells": cells, "opens": opens}


def printed():
    return json.loads(CliRunner().invoke(app, ["build"]).stdout)


def reasons(rows):
    return {row.part: row.reason for row in rows if row.reason}


def swap(part, clip, at):
    return {"part": part, "clip": clip, "at": at}


def reword(part, words):
    return {"part": part, "words": words}


def change(*changes, **options):
    given = [word for name, value in options.items() for word in (f"--{name}", value)]
    return pmag("by-hand", json.dumps(changes), *given)


def refused(*changes, **options):
    given = [word for name, value in options.items() for word in (f"--{name}", value)]
    return fails("by-hand", json.dumps(changes), *given)


@pytest.mark.parametrize(
    ("shots", "expected"),
    [
        ({}, {}),
        (
            {"middle": shot(moves=[zoom(1, 1.3)], speed=0.5, steady=SMOOTHED)},
            {},
        ),
        ({"middle": shot(moves=[{"move": "frame", "settings": {"zoom": 1.2}}])}, {}),
        ({"middle": shot(moves=[{"move": "frame"}])}, {}),
        ({"last": shot("c002", 0.5, then=DIP)}, {}),
        ({"middle": shot(then=SLIDE)}, {2: by_hand.FLOWS, 3: by_hand.FLOWS}),
        ({"middle": shot(then=DIP)}, {2: by_hand.FLOWS, 3: by_hand.FLOWS}),
        (
            {"middle": shot(start=0.54)},
            {1: by_hand.ONE_MOVEMENT, 2: by_hand.ONE_MOVEMENT},
        ),
        (
            {"middle": shot(start=0, reverse=True)},
            {1: by_hand.ONE_MOVEMENT, 2: by_hand.ONE_MOVEMENT},
        ),
        (
            {"middle": shot(speed=[{"at": 0.5, "value": 1}, {"at": 1, "value": 2}])},
            {1: by_hand.ONE_MOVEMENT, 2: by_hand.ONE_MOVEMENT},
        ),
        (
            {"middle": shot(zones=[{"key": {"light": [0, 0.5]}, "grade": WARM}])},
            {2: by_hand.WORKED_ON},
        ),
        (
            {"middle": shot(steady={"hold": 1.6})},
            {2: by_hand.WORKED_ON},
        ),
        (
            {"middle": shot(soft=[{"at": 0.5, "value": 0}, {"at": 1, "value": 0.1}])},
            {2: by_hand.WORKED_ON},
        ),
        ({"middle": shot(moves=[zoom(1, 1.4)])}, {2: by_hand.WORKED_ON}),
        ({"middle": shot(moves=[{"move": "shake"}])}, {2: by_hand.WORKED_ON}),
        (
            {"middle": shot(moves=[{"move": "frame", "settings": {"x": 0.4}}])},
            {2: by_hand.WORKED_ON},
        ),
        ({"middle": shot(freeze=True)}, {2: by_hand.PLAYS_ANOTHER_WAY}),
        (
            {"middle": shot(start=2, reverse=True)},
            {2: by_hand.PLAYS_ANOTHER_WAY},
        ),
        (
            {"last": shot("c002", 0.5, speed=[{"at": 1, "value": 1}])},
            {3: by_hand.PLAYS_ANOTHER_WAY},
        ),
        ({"insets": [inset(0.5, 1)]}, {2: by_hand.COVERED, 3: by_hand.FLOWS}),
        ({"insets": [inset(0.7, 0.9)]}, {2: by_hand.COVERED}),
        (
            {"insets": [inset(0.51, 0.8, "c001")]},
            {1: by_hand.FLOWS, 2: by_hand.COVERED},
        ),
        (
            {"collages": [collage_that_opens(0.6, 1, "c001")]},
            {2: by_hand.COVERED, 3: by_hand.FLOWS},
        ),
        (
            {"collages": [collage_that_opens(0.1, 0.5, "c001")]},
            {1: by_hand.COVERED, 2: by_hand.FLOWS},
        ),
        ({"middle": shot(moves=[zoom(1, 0.9)])}, {2: by_hand.WORKED_ON}),
        (
            {"middle": shot(grade=WARM, making_of={"steps": True, "start": 0})},
            {2: by_hand.WORKED_ON},
        ),
        ({"effects": [effect("grain", 0, 0.8)]}, {}),
        ({"effects": [text(0.5, 1)]}, {}),
        ({"effects": [effect("grain", 0, 1.5)]}, {}),
        ({"effects": [effect("magpie", 0.5, 1)]}, {}),
        ({"effects": [effect("grain", 0.5, 1)]}, {2: by_hand.EFFECT_FOR_IT}),
        (
            {
                "effects": [effect("trace", 0, 1.5, around={"at": [0.5, 0.5]})],
            },
            dict.fromkeys((1, 2, 3), by_hand.EFFECT_FOR_IT),
        ),
        (
            {
                "first": shot(start=0, until=0.3),
                "middle": shot(until=1.2),
                "effects": [effect("erase", 0.3, 1.2, object={"at": [0.5, 0.5]})],
            },
            {2: by_hand.EFFECT_FOR_IT},
        ),
        (
            {"effects": [text(0.5, 1, mask={"matte": "wipe"})]},
            {2: by_hand.EFFECT_FOR_IT},
        ),
        (
            {"effects": [effect("grain", 0, 1.5, mask={"matte": "wipe"})]},
            dict.fromkeys((1, 2, 3), by_hand.EFFECT_FOR_IT),
        ),
    ],
)
def test_a_shot_that_was_made_to_fit_its_moment_says_why_it_cannot_be_swapped(
    three_shots, shots, expected
):
    build(**shots)

    assert reasons(changeable(three_shots).shots) == {
        f"clips/{number}": reason for number, reason in expected.items()
    }


def test_a_hidden_magpie_that_is_turned_on_keeps_its_shot(three_shots):
    build(effects=[effect("magpie", 0.5, 1)])
    pmag("magpie", "--hide")
    assert reasons(changeable(three_shots).shots) == {"clips/2": by_hand.EFFECT_FOR_IT}


def test_a_sound_of_typing_keeps_its_clip_and_a_clip_that_is_gone_says_so(three_shots):
    pmag("sounds", "make", "whoosh", "--name", "key", "--length", 1)
    build(sounds=[{"sound": "key", "at": 0.1, "typing_of": "c001"}])
    timed = dict.fromkeys(("clips/1", "clips/2"), by_hand.SOUND_FOR_IT)
    assert reasons(changeable(three_shots).shots) == timed

    (three_shots.root / "b.mov").unlink()
    pmag("scan")

    gone = timed | {"clips/3": by_hand.GONE}
    assert reasons(changeable(three_shots).shots) == gone


def test_the_same_words_are_one_row_and_words_that_count_or_belong_to_a_picture_stay(
    three_shots,
):
    build(
        effects=[
            text(0, 0.5),
            effect("grain", 0, 1.5),
            text(words="{number} km", number=5),
            text(words="12", piece="letter", roll={"through": "digits"}),
            text(words="behind", mask={"matte": "wipe"}),
            text(1, 1.5),
            text(1, 1.5, words="under"),
        ],
        insets=[inset(1.2, 1.5)],
    )

    [same, count, rolls, behind, under] = changeable(three_shots).words

    assert (same.part, same.words, same.start) == ("effects/1", "DAY ONE", 0)
    assert same.parts == ["effects/1", "effects/6"]
    assert same.reason == by_hand.PLACED_AROUND
    assert count.reason == rolls.reason == by_hand.COUNTS
    assert behind.reason == under.reason == by_hand.PLACED_AROUND


def test_another_moment_keeps_what_was_not_made_for_the_old_picture(
    three_shots, drawn_at_once
):
    pmag("set", "formats=reels_vertical,square")
    kept = {"speed": 0.5, "grade": WARM, "moves": [zoom(1, 1.2)], "steady": SMOOTHED}
    crops = {
        "square": {"mode": "fit", "behind": "blur"},
        "reels_vertical": {"x": 0.2, "zoom": 1.5},
    }
    build(shot(**kept, crops=crops, why="The best smile"))
    before = printed()
    row = changeable(three_shots).shots[1]
    assert (row.start, row.seconds, row.footage_seconds) == (0.5, 0.5, 0.25)

    change(swap("clips/2", "c001", 0.5), revision=load_revision(three_shots).revision)

    assert reasons(changeable(three_shots).shots) == {}
    after = printed()
    [new] = [clip for clip in after["clips"] if clip.get("by_hand")]
    assert new == before["clips"][1] | {
        "in": 0.5,
        "crops": {"square": crops["square"]},
        "why": BY_HAND_REASON,
        "by_hand": True,
    }
    after["clips"][1] = before["clips"][1]
    assert after == before


def test_another_clip_keeps_the_place_the_cut_a_small_zoom_and_the_level_of_its_sound(
    three_shots, drawn_at_once
):
    old = shot(
        *("c002", 0.5),
        speed=0.5,
        sound=-6,
        low_cut=80,
        sound_before=0.1,
        moves=[{"move": "frame", "settings": {"zoom": 1.2}}],
        crops={"reels_vertical": {"x": 0.2}},
        grade=WARM,
        then=DIP,
    )
    build(last=old | {"soft": 0.01})

    change(swap("clips/3", "c001", 99))

    assert printed()["clips"][2] == {
        "clip": "c001",
        "in": 2.5,
        "until": 1.5,
        "sound": -6,
        "moves": old["moves"],
        "then": printed()["clips"][2]["then"],
        "why": BY_HAND_REASON,
        "by_hand": True,
    }
    assert printed()["clips"][2]["then"]["transition"] == "dip"


@pytest.mark.parametrize(
    ("more", "earliest", "kept_after"),
    [
        ({"sound_before": 0.2, "speed": 0.5}, 0.1, 0.25),
        ({"sound_after": 0.2, "speed": 0.5}, 0, 0.35),
    ],
)
def test_a_start_leaves_room_for_the_footage_and_for_sound_that_leads_or_lags(
    three_shots, drawn_at_once, more, earliest, kept_after
):
    build(shot("c002", 0.5, sound=-6, **more), last=shot(start=2))
    c002 = next(file for file in clips(three_shots) if file.clip == "c002")
    latest = load_shots(three_shots).lengths[c002.id] - kept_after
    listed = changeable(three_shots).shots[1]
    assert (listed.earliest, listed.latest) == pytest.approx((earliest, latest))

    change(swap("clips/2", "c002", 0))
    first = printed()["clips"][1]["in"]
    change(swap("clips/2", "c002", 99))
    last = printed()["clips"][1]["in"]

    assert (first, last) == (listed.earliest, listed.latest)


def test_a_photo_takes_the_place_of_a_shot_and_a_shot_that_of_a_photo(
    three_shots, drawn_at_once
):
    ffmpeg("-f", "lavfi", "-i", "color=red:s=90x160", "-frames:v", 1, "p.jpg")
    shutil.move("p.jpg", three_shots.root / "p.jpg")
    pmag("scan")
    pmag("proxies")
    build(shot("c002", 0.5, sound=-6))
    assert changeable(three_shots).clips == ["c001", "c002"]
    assert "p.jpg isn't ready yet" in refused(swap("clips/2", "c003", 0))
    pmag("analyse")
    assert changeable(three_shots).clips == ["c001", "c002", "c003"]

    change(swap("clips/2", "c003", 7))
    photo = printed()["clips"][1]
    tick = pmag("picks", "list")["picks"][2]
    change(swap("clips/2", "c002", 1))
    back = printed()["clips"][1]

    assert (photo["clip"], photo["in"], photo["freeze"]) == ("c003", 0, True)
    assert "sound" not in photo
    assert tick["ticked"] and "parts" not in tick
    assert (back["clip"], back["in"], back["until"]) == ("c002", 1, photo["until"])
    assert "freeze" not in back


@pytest.mark.parametrize(
    ("pieces", "words", "still_in_pieces"),
    [
        ({"piece": "word", "gap": 0.3}, "ONE MORE DAY", True),
        ({"piece": "word", "gap": 0.2}, "ONE MORE VERY LONG DAY", False),
        ({"piece": "line", "gap": 0.3}, "ONE MORE VERY LONG DAY HERE", True),
        ({"piece": "word", "times": [0, 0.4]}, "DAY TWO", True),
        ({"piece": "word", "times": [0, 0.4]}, "DAY NUMBER TWO", False),
        (
            {"piece": "word", "one_at_a_time": True, "gap": 0.7},
            "HELLO",
            False,
        ),
    ],
)
def test_words_arrive_in_pieces_only_while_there_is_time_for_them(
    three_shots, drawn_at_once, pieces, words, still_in_pieces
):
    quick = {"in_time": 0.2, "out_time": 0.2}
    build(effects=[text(0, 0.2, words="HI"), text(0.4, 1.5, **quick, **pieces)])
    [_, before] = printed()["effects"]

    change(reword("effects/2", words))

    [_, after] = printed()["effects"]
    kept = before["settings"] | {"words": words}
    if not still_in_pieces:
        kept = {name: kept[name] for name in kept if name not in pieces}
    assert after == before | {"settings": kept, "by_hand": True}


def test_words_change_or_go_everywhere_they_stand_and_a_build_that_brings_them_back_warns(
    three_shots, drawn_at_once, monkeypatch
):
    build(effects=[text(0, 0.5), text(0.5, 1, words="HI"), text(1, 1.5, size=0.1)])

    change(reword("effects/3", "DAY\nTWO"))
    changed = [each["settings"]["words"] for each in printed()["effects"]]
    change(reword("effects/1", " "), swap("clips/1", "c002", 1))

    assert changed == ["DAY\nTWO", "HI", "DAY\nTWO"]
    assert [each["settings"]["words"] for each in printed()["effects"]] == ["HI"]
    assert printed()["clips"][0]["clip"] == "c002"

    monkeypatch.setenv("PMAG_ACTOR", "claude")
    back = [text(words=words) for words in ("DAY\nTWO", "HI", "NEW")]
    changes = ("build", "--changes", json.dumps([{"set": "effects", "to": back}]))
    for fix, options in (("leave it out", ["--dry-run"]), ("pmag edit undo", [])):
        [warning] = pmag(*changes, *options)["warnings"]
        assert 'The user took away "DAY\\nTWO" by hand' in warning
        assert warning.endswith(fix)
    assert pmag(*changes)["warnings"] == []


def test_a_draft_whose_notes_could_not_follow_is_still_given_with_a_warning(
    three_shots, drawn_at_once, monkeypatch
):
    def disk_is_full(*_):
        raise OSError("No space left")

    build()
    monkeypatch.setattr(by_hand, "close_replaced", disk_is_full)

    made = change(swap("clips/2", "c002", 1))

    assert "couldn't follow it: No space left" in made["warnings"][-1]
    assert printed()["clips"][1]["clip"] == "c002"


def test_what_cannot_be_changed_is_refused_before_anything_changes(
    three_shots, drawn_at_once, monkeypatch
):
    build(shot(freeze=True), effects=[text(0, 0.5), text(1, 1.5)])
    head = load_revision(three_shots)
    first = swap("clips/1", "c002", 0)

    assert by_hand.PLAYS_ANOTHER_WAY in refused(first, swap("clips/2", "c001", 0))
    assert "given twice" in refused(first, first)
    twice = [reword("effects/1", "A"), reword("effects/2", "B")]
    assert "given twice" in refused(*twice)
    assert "no shot clips/9" in refused(swap("clips/9", "c001", 0))
    assert "no text clips/1" in refused(reword("clips/1", "A"))
    assert "no clip c009" in refused(swap("clips/1", "c009", 0))
    assert "isn't a list of changes" in refused(first | {"speed": 2})
    assert "isn't a list of changes" in refused()
    assert "changed since you opened" in refused(first, revision=head.revision - 1)
    assert load_revision(three_shots) == head
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert "Only the user" in refused(first)
    assert CliRunner().invoke(app, ["by-hand"]).stdout.splitlines()[-3:] == [
        f"clips/2  0.5-1 s  c001 from 1.5 s  {by_hand.PLAYS_ANOTHER_WAY}",
        "clips/3  1-1.5 s  c002 from 0.5 s",
        'effects/1  0 s  "DAY ONE"',
    ]


def test_a_clip_that_is_too_short_for_the_shot_is_refused(three_shots, drawn_at_once):
    long = {"clip": "c001", "in": 0, "until": 2.8}
    pmag("build", json.dumps({"clips": [long]}))

    assert "too short for this shot, which needs 2.80 s" in refused(
        swap("clips/1", "c002", 0)
    )


def middles(folder):
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", video, "-pix_fmt", "gray", "-f", "rawvideo")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, test_transitions.SIZE)
    return frames.mean(axis=1)


def state(folder):
    shown = {path.name for path in rendered(folder, None)}
    files = ("edits/head.json", "project.json", "picks.json", "comments.json")
    return shown, *((folder.artifacts / name).read_bytes() for name in files)


@pytest.fixture
def noted(three_shots):
    build(effects=[text(1, 1.5)])
    pmag("picks", "tick", "c001")
    add_comment(three_shots, "Not this one", 0.5, part="clips/2")
    return three_shots


def test_a_draft_by_hand_is_as_long_and_is_cut_on_the_same_frames(three_shots):
    build()
    before = middles(three_shots)
    pmag("brief", "set", "--director", "movie")

    made = change(swap("clips/2", "c002", 1))

    after = middles(three_shots)
    assert made["revision"] == load_revision(three_shots).revision
    assert len(made["files"]) == 1
    assert len(after) == len(before) == 45
    assert np.abs(after[:15] - before[:15]).max() < 2
    assert np.abs(after[30:] - before[30:]).max() < 2
    assert np.abs(after[15:30] - before[15:30]).min() > 5

    for draft in rendered(three_shots, None):
        draft.unlink()
    assert changeable(three_shots).revision == made["revision"]


def killed(*_, **__):
    raise SystemExit(9)


@pytest.fixture
def cut_off(noted, monkeypatch):
    change_settings(noted, {"length": 5, "song": {"start": 0.1, "delay": 0.2}})
    with monkeypatch.context() as patch:
        patch.setattr(by_hand, "render", killed)
        patch.setattr(by_hand, "_go_back", killed)
        CliRunner().invoke(app, ["by-hand", json.dumps([reword("effects/1", "HI")])])
    return noted


def words_shown(folder):
    return [each.words for each in changeable(folder).words]


def test_a_drawing_that_was_cut_off_after_the_draft_was_done_keeps_it(cut_off):
    pmag("render", "--draft")

    assert words_shown(cut_off) == ["HI"]
    shutil.rmtree(cut_off.output)
    assert words_shown(cut_off) == ["HI"]


def test_a_newer_edit_after_a_drawing_that_was_cut_off_stays(cut_off):
    pmag("edit", "grade", "--warmth", 0.1)
    before = state(cut_off)

    assert words_shown(cut_off) == ["HI"]
    assert state(cut_off) == before


def test_going_back_after_a_drawing_that_was_cut_off_keeps_what_was_set_since(cut_off):
    during = project_settings(cut_off)
    assert (during.length, during.song.start, during.song.delay) == (1.5, 0, 0)
    change_settings(cut_off, {"exclude_clips": ["c002"]})
    pmag("song", "--downbeat-offset", 1)

    assert words_shown(cut_off) == ["DAY ONE"]

    after = project_settings(cut_off)
    assert (after.length, after.song.start, after.song.delay) == (5, 0.1, 0.2)
    assert (after.exclude_clips, after.song.downbeat_offset) == (["c002"], 1)


@pytest.mark.parametrize(
    ("ending", "read_after"),
    [
        (UserError("No room"), None),
        (SystemExit(9), ["by-hand"]),
        (SystemExit(9), ["build", "--outline"]),
        (SystemExit(9), ["by-hand", json.dumps([reword("effects/9", "HI")])]),
        (SystemExit(9), ["draft", "--changes", "nonsense"]),
    ],
)
def test_a_drawing_that_does_not_finish_leaves_the_edit_the_ticks_and_the_notes(
    noted, monkeypatch, ending, read_after
):
    pmag("set", "formats=reels_vertical,square")
    pmag("render", "--draft")
    draw = render.render_cut

    def second_shape_fails(folder, cut, name, *args, **more):
        if name == "square":
            raise ending
        return draw(folder, cut, name, *args, **more)

    before = state(noted)
    changes = json.dumps([swap("clips/2", "c002", 1)])

    with monkeypatch.context() as patch:
        patch.setattr(render, "render_cut", second_shape_fails)
        if read_after:
            patch.setattr(by_hand, "_go_back", killed)
        said = CliRunner().invoke(app, ["by-hand", changes])

    assert said.exit_code == (9 if read_after else 1)
    if read_after:
        assert state(noted) != before
        with locked(noted.artifacts / "stamps/edit.lock"):
            other = threading.Thread(target=changeable, args=[noted])
            other.start()
            other.join()
        assert state(noted) != before
        CliRunner().invoke(app, read_after)
    assert state(noted) == before


@pytest.mark.parametrize("lock", ["edit.lock", "video.lock"])
def test_nothing_changes_while_another_command_works_on_the_video(
    noted, monkeypatch, lock
):
    monkeypatch.setattr("pocketmagpie.state.PATIENCE", 0.1)
    before = state(noted)
    is_held, may_end = threading.Event(), threading.Event()

    def work():
        with locked(noted.artifacts / "stamps" / lock):
            is_held.set()
            may_end.wait()

    other = threading.Thread(target=work)
    other.start()
    is_held.wait()
    said = refused(swap("clips/2", "c002", 1))
    may_end.set()
    other.join()

    assert "Another command is still working on this" in said
    assert state(noted) == before


def gaps(folder):
    found = pick_gaps(folder, used_parts(load_revision(folder)))
    return found.missing, found.unticked, found.taken_out, found.dont_use


def test_ticks_follow_a_swap_so_that_claude_neither_puts_the_old_shot_back_nor_the_new_away(
    three_shots, drawn_at_once, monkeypatch
):
    build(last=shot(start=2.4))
    pmag("picks", "tick", "c001", "--part", "0-0.5", "--part", "1.5-2")
    pmag("picks", "dont-use", "c002")

    change(swap("clips/2", "c002", 1), swap("clips/1", "c001", 0.8))

    c001, c002 = pmag("picks", "list")["picks"]
    assert (c001["parts"], c002["parts"]) == ([[0.8, 1.3]], [[1, 1.5]])
    assert gaps(three_shots) == ([], ["c001 2.4-2.9 s"], [], [])
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert "The user ticked c002" in fails("picks", "untick", "c002")


def test_a_note_closes_when_its_part_was_changed_and_others_say_that_it_was(
    three_shots, drawn_at_once
):
    sounding, title = shot(sound=-6), text(0, 0.3)
    hello = text(1, 1.5, words="HI")
    build(sounding, effects=[title, hello])
    about = [
        ("the shot", 0.6, None, "clips/2"),
        ("take this out", 0.5, 1, None),
        ("the words", 0.2, None, "effects/1"),
        ("its sound", 0.6, None, "clips/2/sound"),
        ("two shots", 0, 1, None),
        ("after the words", 0.4, None, None),
        ("the moment", 0.6, None, None),
        ("the end", 1.2, None, None),
        ("another shot", 1, 1.5, None),
        ("other words", 1.2, None, "effects/2"),
        ("everything", 0, None, "whole_video"),
    ]
    for said, start, end, part in about:
        add_comment(three_shots, said, start, end, part=part)
    build(shot(start=1.4), first=shot(start=0), effects=[text(0, 0.5)])
    pmag("edit", "undo")
    build(sounding, first=shot(start=0.9), effects=[title, hello])
    finish_comment(three_shots, 1, "Brighter now.")

    change(swap("clips/2", "c002", 1), reword("effects/1", ""))
    change(swap("clips/3", "c001", 1))

    closed = {each.text for each in comments(three_shots) if each.done}
    flagged = {
        each.text
        for each in comments(three_shots)
        if describe(three_shots, each).get("changed_by_hand")
    }
    assert comments(three_shots)[0].done.note == "Brighter now."
    assert closed == {"the shot", "take this out", "the words", "another shot"}
    assert flagged == {"the moment", "the end", "its sound", "two shots"}
    pmag("edit", "undo")
    pmag("edit", "undo")
    assert "changed_by_hand" not in describe(three_shots, comments(three_shots)[3])


def test_only_a_change_by_hand_is_marked_and_a_build_that_loses_one_warns(
    three_shots, drawn_at_once, monkeypatch
):
    build(effects=[text(0, 0.5)])
    drawn_before = fingerprint(load_revision(three_shots).fingerprinted())
    pmag("build", json.dumps(printed()))
    assert fingerprint(load_revision(three_shots).fingerprinted()) == drawn_before
    assert "by_hand" not in json.dumps(load_revision(three_shots).fingerprinted())

    change(swap("clips/2", "c002", 1), reword("effects/1", "HELLO"))
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    CliRunner().invoke(app, ["build"])
    kept = printed()
    outline = pmag("build", "--outline")["outline"]
    assert sum(line.endswith("by_hand") for line in outline) == 2

    kept["clips"].insert(0, {"clip": "c001", "in": 1, "until": 0.2, "by_hand": True})
    kept["effects"].append(text(1, 1.5, words="MINE") | {"by_hand": True})
    [_, _, chosen, _], [words, _] = kept["clips"], kept["effects"]
    made = pmag("build", json.dumps(kept))
    marks = [each.get("by_hand", False) for each in printed()["clips"]]
    assert marks == [False, False, True, False]
    assert [each.get("by_hand", False) for each in printed()["effects"]] == [
        True,
        False,
    ]
    assert not [each for each in made["warnings"] if "by hand" in each]

    del chosen["by_hand"], words["by_hand"]
    [shot_lost, words_lost] = [
        each
        for each in pmag("build", json.dumps(kept), "--dry-run")["warnings"]
        if "by hand" in each
    ]
    assert "Shot 3" in shot_lost and "leaves out its by_hand" in shot_lost
    assert "HELLO" in words_lost
    chosen["clip"] = "c001"
    warnings = pmag("build", json.dumps(kept))["warnings"]
    assert any("no longer shows it" in each for each in warnings)
    assert "edit undo" in warnings[-1]


def test_the_page_reads_and_makes_changes_by_hand_and_the_log_holds_no_words(
    three_shots, address, monkeypatch
):
    build(effects=[text(0, 0.5)])
    head = load_revision(three_shots)
    asked = {
        "folder": str(three_shots.root),
        "alternative": "a",
        "revision": head.revision,
        "changes": [reword("effects/1", "SECRET")],
    }
    code, _, body = test_server.ask(address, "/api/by-hand")
    assert (code, json.loads(body)) == (
        200,
        json.loads(changeable(three_shots).model_dump_json()),
    )

    is_drawing = threading.Event()

    def stops(*_, **__):
        is_drawing.set()
        tools.stop.get().wait()
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(by_hand, "render", stops)
        answers = []
        making = threading.Thread(
            target=lambda: answers.append(post(address, "by-hand", **asked))
        )
        making.start()
        place = {"folder": str(three_shots.root)}
        assert is_drawing.wait(timeout=20)
        assert post(address, "stop", **place)[0] == 200
        making.join()
    assert answers == [(400, {"error": "Stopped."})]
    assert load_revision(three_shots) == head

    code, made = post(address, "by-hand", **asked)

    assert (code, len(made["files"])) == (200, 1)
    logged = f"by-hand --revision {head.revision} --alternative a <text>"
    assert activities(three_shots)[-1].command == logged
    assert "SECRET" not in (three_shots.state / "activity.jsonl").read_text()
    [draft, *_] = json.loads(test_server.ask(address, "/api/review")[2])["drafts"]
    assert draft["changed"] == "Your own changes"
    code, said = post(address, "by-hand", **asked)
    assert (code, said) == (
        400,
        {
            "error": "The video changed since you opened this draft. Fix: open the "
            "newest draft and try again"
        },
    )
