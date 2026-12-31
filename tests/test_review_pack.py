import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import test_transitions
from helpers import look_at_every_clip, pmag
from test_song_changes import tones, write_wav
from typer.testing import CliRunner

from pocketmagpie import beat_cuts, cli, sheets, song
from pocketmagpie.assemble import Clip, Revision, assemble_step
from pocketmagpie.beat_cuts import cuts_on_beats
from pocketmagpie.cli import app
from pocketmagpie.collage import Cell, Collage
from pocketmagpie.effects import Use
from pocketmagpie.framing import Subject
from pocketmagpie.insets import Inset
from pocketmagpie.moments import Action, UnusedMoment
from pocketmagpie.picks import PickGaps
from pocketmagpie.presets import presets
from pocketmagpie.project import ProjectSettings, SongSettings
from pocketmagpie.reference_check import ReferenceCheck, Transitions
from pocketmagpie.scan import library
from pocketmagpie.sheets import (
    MAX_STILLS,
    CutShort,
    MomentsSheet,
    ReviewPack,
    SongPart,
    cut_short,
    moment_frames,
    song_parts,
    spread_frames,
    used_spans,
)
from pocketmagpie.song import Beats
from pocketmagpie.song_changes import ReelChange
from pocketmagpie.state import CheckSettings, UserError
from pocketmagpie.to_fix import Brightness, CheckEntry, optional_notes, to_fix

FPS = 30
CHOSEN_LOOK = {"preset": "muted_film", "strength": 1}
CUT = {"transition": "cut"}
MIX = {"transition": "mix", "length": 0.1}

trip = test_transitions.trip
folder = test_transitions.folder
two_shots = test_transitions.two_shots


def test_a_review_pack_has_the_draft_its_sheets_and_the_edit(
    folder, monkeypatch, drawn
):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    words = {
        "words": "Hello there",
        "font": "DejaVu Sans",
        "size": 0.1,
        "colour": "white",
    }
    effect = {"effect": "text", "from": 0.6, "to": 0.9, "settings": words}
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    pmag("build", json.dumps(edit | {"effects": [effect]}))
    printed = json.loads(CliRunner().invoke(app, ["build"]).stdout)

    pack = pmag("review-pack")

    assert pack["revision"] == "4a"
    assert pack["length"] == pytest.approx(1.1)
    assert pack["warnings"] == []
    assert list(pack).index("to_fix") == list(pack).index("warnings") + 1
    assert list(pack).index("optional_notes") == list(pack).index("to_fix") + 1
    assert [entry["what"] for entry in pack["to_fix"]] == ["not_vetted"]
    assert [entry["what"] for entry in pack["optional_notes"]] == ["no_look"]
    assert Path(pack["shots_sheet"]).exists()
    assert Path(pack["moments_sheet"]["file"]).exists()
    assert Path(pack["moments_sheet"]["file"]).name.startswith("review")
    assert pack["moments_sheet"]["times"] == [0, 0.5, 0.733, 1.067]
    assert {
        "song_start": pack["song_start"],
        "song_delay": pack["song_delay"],
        "clips": pack["shots"],
        "effects": pack["effects"],
    } == {
        key: printed.get(key)
        for key in ("song_start", "song_delay", "clips", "effects")
    }
    assert pack["open_comments"] == [] and pack["kept_comments"] == []
    [cut] = pack["cuts"]
    assert cut["at"] == 0.5
    assert set(cut) == {"at", "beat", "off_by", "off_hit"}


@pytest.mark.parametrize(
    ("frames", "kept"),
    [
        ([20, 5, 20, 0, 33], [0, 5, 20, 33]),
        (list(range(MAX_STILLS)), list(range(MAX_STILLS))),
    ],
)
def test_the_moments_are_sorted_on_frames_without_repeats(frames, kept):
    assert spread_frames(frames) == kept


def test_too_many_moments_keep_the_first_and_last_and_spread_the_rest():
    many = list(range(0, 400, 3))
    chosen = spread_frames(many)
    assert len(chosen) == MAX_STILLS
    assert chosen[0] == many[0] and chosen[-1] == many[-1]
    assert chosen == sorted(set(chosen))


def test_only_open_comments_are_in_the_pack_and_the_plain_answer_counts_them(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    pmag("comment", "too slow", "--at", 0.2)
    pmag("comment", "fine now", "--at", 0.8)
    pmag("comments", "--done", 2, "--note", "changed", "--sort", 2, "--keep")
    pack = pmag("review-pack")
    assert [each["text"] for each in pack["open_comments"]] == ["too slow"]
    assert [each["text"] for each in pack["kept_comments"]] == ["fine now"]
    named, *lines = CliRunner().invoke(app, ["review-pack"]).stdout.splitlines()
    assert named.startswith("Folder: ")
    assert lines[0] == "Revision 2a, 1.10 s"
    assert [Path(line).suffix for line in lines[1:4]] == [".jpg", ".jpg", ".mp4"]
    assert lines[-1] == "Open comments: 1"


def test_a_liked_comment_is_kept_with_nothing_to_fix_unless_its_sort_says_no(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    pmag("comment", "love this", "--at", 0.2, "--like")
    pmag("comment", "nice once", "--at", 0.8, "--like")
    pmag("comments", "--sort", 2)
    pack = pmag("review-pack")
    assert pack["open_comments"] == []
    assert "comment" not in [each["what"] for each in pack["to_fix"]]
    assert [each["text"] for each in pack["kept_comments"]] == ["love this"]


def reel(lengths, thens, effects=(), insets=()):
    clips = [
        Clip.model_validate(
            {
                "slot": slot,
                "shot": f"s{slot}",
                "file": "f",
                "in": 1,
                "out": 1 + length,
                "why": "",
                "then": then,
            }
        )
        for slot, (length, then) in enumerate(zip(lengths, thens, strict=True), 1)
    ]
    return Revision(
        alternative="a",
        revision=1,
        parent=None,
        command="build",
        settings=ProjectSettings.model_validate({"look": CHOSEN_LOOK}),
        clips=clips,
        effects=list(effects),
        insets=list(insets),
    )


def inset(start, end, **more):
    return Inset.model_validate(
        {
            "shot": "s9",
            "file": "f",
            "in": 1,
            "out": 1,
            "from": start,
            "to": end,
            "box": {"width": 0.5, "height": 0.5},
            **more,
        }
    )


def effect(name, start, end):
    return {"effect": name, "from": start, "to": end, "settings": {}}


@pytest.mark.parametrize(
    ("cut", "found"),
    [
        (reel([0.5, 0.5, 0.5], [CUT, MIX, CUT]), [0, 30, 44]),
        (reel([0.5, 0.5], [CUT, CUT], [effect("fade", 0.5, 100)]), [0, 22, 29]),
        (reel([0.5, 0.5], [CUT, CUT], [effect("fade", 5, 6)]), [0, 29]),
        (reel([0.5, 0.1], [{**MIX, "length": 0.2, "align": "after"}, CUT]), [0, 17]),
    ],
    ids=["mix-on-a-whole-frame", "effect-to-the-end", "effect-after-it", "no-room"],
)
def test_moments_are_on_frames_inside_the_reel(cut, found):
    assert moment_frames(cut, FPS, {"f": 100}) == found


def test_a_dip_is_shown_before_in_and_after_its_blank_middle():
    dip = {"transition": "dip", "length": 0.2}
    cut = reel([0.5, 0.5], [dip, CUT])
    assert moment_frames(cut, FPS, {"f": 100}) == [0, 11, 15, 18, 29]


def test_a_frozen_inset_over_two_shots_adds_its_middle_as_a_moment():
    cut = reel([0.5, 0.5], [CUT, CUT], insets=[inset(0.2, 0.8, freeze=True)])
    assert moment_frames(cut, FPS, {"f": 100}) == [0, 15, 29]


def test_a_transition_that_falls_back_to_a_cut_adds_no_moment():
    cut = reel([0.5, 0.5, 0.5], [CUT, MIX, CUT])
    assert moment_frames(cut, FPS, {"f": 0.5}) == [0, 44]


def test_a_long_pack_comes_in_pages_that_have_the_whole_edit(capsys):
    shot = {"clip": "a", "until": 1, "why": "x" * 1000, "then": CUT}
    pack = ReviewPack(
        revision="1a",
        length=40,
        video="v",
        warnings=[],
        to_fix=[CheckEntry(what="warning", at=None, shots=[], detail="y" * 160)] * 20,
        optional_notes=[
            CheckEntry(what="plain_run", at=None, shots=[], detail="z" * 160)
        ]
        * 20,
        shots_sheet="s",
        moments_sheet=MomentsSheet(file="m", times=[0]),
        song_start=0,
        song_delay=0,
        shots=[shot] * 40,
        cuts=[],
        cut_short=[],
        song_parts=[],
        clips_used=0,
        usable_clips=0,
        unused_moments=[],
        insets=[],
        mix={},
        picks=PickGaps(missing=[], dont_use=[], taken_out=[], unticked=[]),
        effects=[{"effect": "text", "settings": {"words": "Hello there"}}],
        sounds=[],
        open_comments=[],
        kept_comments=[],
    )

    def page(number):
        cli._print_review_pack(pack, number)
        return json.loads(capsys.readouterr().out)

    first = page(1)
    pages = [first, *map(page, range(2, first["pages"] + 1))]

    assert first["pages"] > 1 and len(first["to_fix"]) == 20
    assert sum(len(each["optional_notes"]) for each in pages) == 20
    assert not any("left_out" in each for each in pages)
    assert sum(len(each["shots"]) for each in pages) == 40
    assert "Hello there" in json.dumps([each["effects"] for each in pages])
    assert max(len(json.dumps(each, separators=(",", ":"))) for each in pages) <= 30_000
    with pytest.raises(UserError, match=f"The last page is {len(pages)}"):
        page(len(pages) + 1)


def test_the_pack_and_its_text_say_what_still_fails(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    pmag("comment", "too slow", "--at", 0.7)
    pack = pmag("review-pack")
    [entry, unseen] = pack["to_fix"]
    [unchosen] = pack["optional_notes"]
    assert (unseen["what"], unchosen["what"]) == ("not_vetted", "no_look")
    assert (entry["what"], entry["at"], entry["shots"]) == ("comment", 0.7, [2])
    assert entry["detail"] == "Comment 1: too slow"
    lines = CliRunner().invoke(app, ["review-pack"]).stdout.splitlines()
    fault = lines.index("comment at 0.7 s, shots 2: Comment 1: too slow")
    [note] = [line for line in lines if line.startswith("optional: ")]
    assert note.startswith("optional: no_look: Nobody chose a look")
    assert lines.index(note) > fault


@pytest.mark.parametrize(
    ("director", "listed_in"),
    [
        ("story_first", "to_fix"),
        ("editing_first", "optional_notes"),
        ("movie", "optional_notes"),
    ],
)
def test_a_scene_that_returns_is_no_fault_for_a_director_who_may_repeat(
    folder, monkeypatch, director, listed_in
):
    two_shots(folder, monkeypatch, CUT)
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    first, second = edit["clips"]
    again = {**second, "clip": first["clip"], "in": first["in"]}
    pmag("build", json.dumps(edit | {"clips": [first, again]}))
    pmag("brief", "set", "--director", director)

    pack = pmag("review-pack")

    lists = {
        name: [entry["what"] for entry in pack[name]]
        for name in ("to_fix", "optional_notes")
    }
    assert [name for name, kinds in lists.items() if "repeated" in kinds] == [listed_in]


def test_the_pack_leaves_out_why_each_shot_is_there(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    edit["clips"][0]["why"] = "opens the question"
    pmag("build", json.dumps(edit))

    assert "opens the question" not in json.dumps(pmag("review-pack"))


def test_many_returning_scenes_push_no_other_note_off_the_list():
    kinds = [
        each.what for each in noted(shots_of(*["a", "b"] * 12), scenes_may_return=True)
    ]
    assert "clip_returns" in kinds
    assert kinds[-2:] == ["repeated", "more"]


def test_the_pack_warns_where_a_move_shows_past_the_edge(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    out = {"move": "frame", "settings": {"zoom": 0.5}}
    edit["clips"][1]["moves"] = [out]
    pmag("build", json.dumps(edit))
    pack = pmag("review-pack")
    [warning] = pack["warnings"]
    assert warning.startswith("Shot 2: a move shows past the edge of the picture in ")
    [entry, _] = pack["to_fix"]
    assert entry["what"] == "warning" and entry["detail"].startswith("Shot 2: a move")


def test_the_pack_has_the_insets_and_the_mix(folder, monkeypatch):
    first = {"clip": "c001", "in": 1, "until": 0.5}
    second = {"clip": "c002", "in": 0.5, "until": 1.1}
    frozen = {
        "clip": "c001",
        "in": 1,
        "freeze": True,
        "from": 0.2,
        "to": 0.8,
        "box": {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5},
    }
    test_transitions.build_two_shots(folder, monkeypatch)
    pmag(
        "build",
        json.dumps(
            {"clips": [first, second], "insets": [frozen], "mix": {"song_volume": -6}}
        ),
    )
    for clip in ("c001", "c002"):
        when = ["--start", 1.8, "--end", 2.3, "--tags", "sea"]
        pmag("moments", "add", clip, *when, "Wave")
    look_at_every_clip(folder)
    pmag("picks", "dont-use", "c001", "--part", "1.7-2.4")
    pack = pmag("review-pack")
    [whole] = pack["song_parts"]
    assert (whole["start"], whole["change"], whole["shots"]) == (0, None, 2)
    assert (pack["clips_used"], pack["usable_clips"]) == (2, 2)
    assert [each["clip"] for each in pack["unused_moments"]] == ["c002"]
    assert [each["from"] for each in pack["insets"]] == [0.2]
    assert pack["insets"][0]["freeze"] is True
    assert pack["mix"] == json.loads(CliRunner().invoke(app, ["build"]).stdout)["mix"]
    assert 0.5 in pack["moments_sheet"]["times"]


def change(at):
    levels = dict.fromkeys(("level", "low", "mid", "high", "notes"), 0)
    return ReelChange(at=at, reel=at, beat=None, strength=9, **levels)


def test_the_reel_is_split_at_its_changes_with_the_pace_of_each_part():
    flash = effect("flash", 2.1, 2.3)
    late = effect("glitch", 3.5, 3.6)
    cut = reel([1.0, 1.0, 0.5, 2.0], [CUT, MIX, CUT, CUT], effects=[flash, late])

    changes = [change(1.95), change(9)]
    first, second = song_parts(cut, changes, 0.5, FPS, {"f": 10})

    assert (first.start, first.end, first.change, first.cut) == (0, 1.95, None, None)
    assert (first.shots, first.shortest, first.longest) == (2, 1.0, 1.0)
    assert first.on_screen == []
    assert (second.start, second.end, second.change.at) == (1.95, 4.5, 1.95)
    assert second.cut == pytest.approx(0.05)
    assert (second.shots, second.shortest, second.longest) == (2, 0.5, 2.0)
    assert (first.average, second.average) == (1.0, 1.25)
    assert second.on_screen == ["mix", "flash"]


def test_a_part_with_a_shot_running_through_it_has_no_shots_of_its_own():
    changes = [change(1), change(3)]
    [_, middle, last] = song_parts(reel([4.0], [CUT]), changes, 0.5, FPS, {})
    assert (middle.shots, middle.shortest, middle.longest, middle.cut) == (
        0,
        None,
        None,
        None,
    )
    assert last.shots == 0


def collage(start, file, length=1, lands=0):
    cell = Cell.model_validate(
        {
            "shot": "s",
            "file": file,
            "in": 1,
            "out": 2,
            "column": 1,
            "row": 1,
            "lands": lands,
        }
    )
    return Collage.model_validate(
        {"from": start, "to": start + length, "columns": 1, "rows": 1, "cells": [cell]}
    )


def test_insets_and_collages_are_on_screen_and_used_only_before_the_reel_ends():
    insets = [inset(1, 2, file="g"), inset(2, 3, file="i")]
    cut = reel([2.0], [CUT], effects=[effect("flash", 2, 2.1)], insets=insets)
    cut.collages = [collage(1.2, "h"), collage(2.5, "j")]

    [_, late] = song_parts(cut, [change(1.5)], 0.5, FPS, {})

    assert late.on_screen == ["inset 1", "collage 1"]
    [_, at_the_end] = song_parts(cut, [change(1.9)], 0.6, FPS, {})
    assert at_the_end.on_screen == []
    assert {file for file, _, _ in used_spans(cut, FPS)} == {"f", "g", "h"}


def test_an_assembled_reel_cuts_on_a_change_and_its_pack_shows_it(folder, monkeypatch):
    beats = [0.5 * number for number in range(20)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (beats, beats[::4]))
    chords = [
        tones(220, 277.2, 329.6, seconds=5),
        tones(233.1, 293.7, 349.2, seconds=5),
    ]
    write_wav(folder.root / "two chords.wav", np.concatenate(chords))
    pmag("song", folder.root / "two chords.wav")
    lengths = {file.id: file.video.duration for file in library(folder).files}
    scores = dict.fromkeys(("steadiness", "sharpness", "exposure", "motion"), 0.5)
    shots = [
        {"id": f"s-{id}", "file": id, "in": 0, "out": end, "scores": scores, "total": 1}
        for id, end in lengths.items()
    ]
    path = folder.analysis / "shots.json"
    path.write_text(json.dumps({"shots": shots, "lengths": lengths}))
    pmag("set", "song.start=3", "song.delay=0.5", "length=4", "pacing.mid=2 bars")
    pmag("set", "pacing.low=2 bars", "pacing.high=2 bars", "look.preset=null")

    pmag("assemble")
    pack = pmag("review-pack")

    assert 2.5 in [each["at"] for each in pack["cuts"]]
    [_, after] = pack["song_parts"]
    assert (after["start"], after["cut"], after["change"]["at"]) == (2.5, 0, 5)
    step = assemble_step(folder)
    assert "song_changes" not in step.stamp().inputs
    assert step.status(needs={}).status == "ready"

    pmag("set-folder", "song_changes.least_db=100")
    assert assemble_step(folder).status(needs={}).status == "stale"
    assert pmag("song")["changes"] == []


def test_a_cut_is_judged_on_the_frame_it_lands_on_and_off_by_is_beat_minus_cut():
    cut = reel([0.516, 0.5, 0.5], [CUT, CUT, CUT])
    [first, second] = cuts_on_beats(cut, Beats([0, 0.5, 1.2], FPS, 2), FPS, [])
    assert (first.at, first.beat, first.off_by) == (0.5, "1b", 0)
    assert (second.at, second.beat, second.off_by) == (1.0, None, -0.167)


@pytest.mark.parametrize(
    ("length", "beats", "render_fps", "expected"),
    [
        (0.52, Beats([0, 0.5, 1.0], 24, 2), 30, (0.533, "1b", 0)),
        (0.54, Beats([0, 0.52, 1.0], 30, 2), 24, (0.542, "1b", 0)),
    ],
)
def test_a_cut_lands_on_the_render_fps_and_is_named_on_the_beat_grid_as_build_prints_it(
    length, beats, render_fps, expected
):
    cut = reel([length, 0.5], [CUT, CUT])
    [only] = cuts_on_beats(cut, beats, render_fps, [])
    assert (only.at, only.beat, only.off_by) == expected


def test_the_pack_names_beats_at_the_project_fps_and_cuts_at_the_draft_fps(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    drafted = sheets._draft_format
    monkeypatch.setattr(
        sheets, "_draft_format", lambda folder: (drafted(folder)[0], 24)
    )
    asked = []
    measured = beat_cuts.cuts_on_beats

    def recorded(cut, beats, fps, hits):
        asked.append((beats.fps, fps))
        return measured(cut, beats, fps, hits)

    monkeypatch.setattr(beat_cuts, "cuts_on_beats", recorded)
    pmag("review-pack")
    assert (presets(folder).defaults.fps, 24) in asked


def test_off_by_is_zero_when_the_beat_and_the_cut_share_a_frame():
    cut = reel([0.5, 0.5], [CUT, CUT])
    [only] = cuts_on_beats(cut, Beats([0.49, 1.5], FPS, 2), FPS, [])
    assert (only.at, only.beat, only.off_by) == (0.5, "0b", 0)


def test_a_cut_on_a_sixteenth_is_named_and_not_off_by_a_step():
    cut = reel([1.125, 0.5], [CUT, CUT])
    [only] = cuts_on_beats(cut, Beats([0, 0.5, 1.0, 1.5], FPS, 4), FPS, [])
    assert (only.beat, only.off_by, only.off_hit) == ("2.25b", 0, None)


def test_off_hit_is_the_nearest_song_hit_minus_the_cut():
    cut = reel([0.5, 0.5, 0.5], [CUT, CUT, CUT])
    beats = Beats([0, 0.5, 1.0, 1.5], FPS, 2)
    [first, second] = cuts_on_beats(cut, beats, FPS, [0.1, 0.6, 1.05])
    assert (first.off_hit, second.off_hit) == (0.1, 0.05)


def played(*shots):
    cut = reel([1] * len(shots), [CUT] * len(shots))
    cut.clips = [
        Clip.model_validate(
            clip.model_dump(by_alias=True) | {"in": start, "out": end} | more
        )
        for clip, (start, end, more) in zip(cut.clips, shots, strict=True)
    ]
    return cut


def action(start, end):
    return Action("f", start, end, "Pours.", "m1", True)


def separate_files(*thens):
    cut = reel([1.0] * len(thens), list(thens))
    cut.clips = [
        clip.model_copy(update={"file": f"f{number}"})
        for number, clip in enumerate(cut.clips)
    ]
    return cut


def then(name, length=0.2, **settings):
    return {"transition": name, "length": length, "settings": settings}


def part(start, average, shots=2, cut=None, on_screen=(), changes=True):
    return SongPart(
        start=start,
        end=start + 1,
        change=change(start) if changes else None,
        cut=cut,
        on_screen=list(on_screen),
        shots=shots,
        shortest=average,
        longest=average,
        average=average,
    )


def short(shot):
    return CutShort(
        shot=shot,
        clip="c001",
        ends=2,
        what="Pours.",
        source="m1",
        sure=True,
        start=1,
        end=3,
        missing=0.8,
        people=True,
    )


def comment(number, text, revision=1, alternative="a"):
    return {
        "id": number,
        "text": text,
        "start": 1.2,
        "clips": [{"slot": 2}],
        "revision": revision,
        "alternative": alternative,
    }


WIPE = {"matte": "wipe"}
TURNED_WIPE = {"matte": "wipe", "settings": {"angle": 90}}
BOX = {"matte": "shape", "settings": {"shape": "box"}}
TWO_FILES = separate_files(CUT, CUT)


@pytest.mark.parametrize(
    ("cut", "facts", "found"),
    [
        (
            separate_files(then("push"), then("push", 0.26, angle=360), CUT),
            {"song_parts": [part(0, 1.0, changes=False), part(1, 0.5, cut=0.03)]},
            [],
        ),
        (
            TWO_FILES,
            {"song_parts": [part(1.5, 1, 1, cut=-0.5), part(0.5, 1, 1)]},
            [("song_change", 1.5, [2]), ("song_change", 0.5, [1])],
        ),
        (
            TWO_FILES,
            {"song_parts": [part(1.5, 1, 1, cut=-0.5, on_screen=["flash"])]},
            [],
        ),
        (
            TWO_FILES,
            {
                "song_parts": [
                    part(0, 1.0, cut=0),
                    part(1, 0.9, cut=0),
                    part(2, 0.2, shots=1, cut=0),
                ]
            },
            [("even_pace", None, [])],
        ),
        (
            TWO_FILES,
            {"song_parts": [part(0, 1.0, cut=0), part(1, 0.75, cut=0)]},
            [],
        ),
        (
            TWO_FILES,
            {"song_parts": [part(0, 1.0, cut=0), part(1, 0.8, cut=0)]},
            [("even_pace", None, [])],
        ),
        (
            TWO_FILES,
            {"cut_short": [short(1), short(2).model_copy(update={"people": False})]},
            [("cut_short", 1.0, [1])],
        ),
        (
            played((1, 2, {}), (1.5, 2.5, {}), (3, 4, {})),
            {},
            [("repeated", 1.0, [1, 2])],
        ),
        (played((1, 2, {}), (2, 3, {})), {}, []),
        (played((1, 2, {}), (1, 2, {"freeze": True})), {}, []),
        (played((1, 2, {}), (1, 2, {"reverse": True})), {}, []),
        (
            TWO_FILES,
            {
                "unused_moments": [
                    UnusedMoment(id=id, clip="c001", start=0, end=1, text="x")
                    for id in ("m1", "m2")
                ]
            },
            [("unused_moments", None, [])],
        ),
        (
            separate_files(
                then("mix"),
                then("zoom"),
                then("reveal", matte=WIPE),
                then("reveal", matte=BOX),
                CUT,
            ),
            {"checks": CheckSettings(transition_kinds=3)},
            [("transitions", None, [1, 2, 3, 4])],
        ),
        (
            separate_files(then("mix"), then("zoom"), then("push"), CUT, CUT),
            {},
            [],
        ),
        (
            separate_files(then("mix"), then("mix", 0.3), CUT),
            {},
            [("uneven_transition", None, [1, 2])],
        ),
        (
            separate_files(then("slide"), then("slide", angle=90), CUT),
            {},
            [("uneven_transition", None, [1, 2])],
        ),
        (
            separate_files(
                then("reveal", matte=WIPE), then("reveal", matte=TURNED_WIPE), CUT
            ),
            {},
            [("uneven_transition", None, [1, 2])],
        ),
        (
            separate_files(then("zoom"), then("push"), then("zoom"), then("zoom"), CUT),
            {},
            [("overused_transition", 4.0, [1, 3, 4])],
        ),
        (separate_files(then("zoom"), then("zoom"), CUT), {}, []),
        (
            separate_files(then("mix"), then("mix"), then("mix"), then("mix"), CUT),
            {},
            [],
        ),
        (
            TWO_FILES,
            {"warnings": ["Soft."], "open_comments": [comment(4, "Slow.")]},
            [("comment", 1.2, [2]), ("warning", None, [])],
        ),
        (
            played((1, 2, {}), (1, 2, {}), (1, 2, {})),
            {},
            [("repeated", 1.0, [1, 2]), ("repeated", 2.0, [1, 2, 3])],
        ),
        (
            TWO_FILES,
            {
                "open_comments": [
                    comment(4, "Slow.", revision=3),
                    comment(5, "Slow.", alternative="b"),
                ]
            },
            [("comment", None, []), ("comment", None, [])],
        ),
        (
            TWO_FILES,
            {
                "song_parts": [
                    part(0.03, 1, 1, cut=0.97),
                    part(1.5, 1, 1, cut=-0.5),
                    part(1.4, 1, 1, cut=-0.4),
                ],
                "beat": 0.5,
            },
            [("song_change", 1.4, [2])],
        ),
        (
            separate_files(then("mix", 0.4), CUT),
            {
                "song_parts": [
                    part(0.8, 1, 1, cut=0.2),
                    part(1.17, 1, 1, cut=-0.17),
                    part(1.2, 1, 1, cut=-0.2),
                ]
            },
            [("song_change", 1.2, [2])],
        ),
        (played((1, 2, {}), (2 - 1 / FPS, 3 - 1 / FPS, {})), {}, []),
        (
            TWO_FILES,
            {"warnings": ["Soft.", "Soft."]},
            [("warning", None, [])],
        ),
    ],
    ids=[
        "clean",
        "song_change",
        "song_change-with-an-effect",
        "even_pace",
        "uneven-pace",
        "nearly-even-pace",
        "cut_short",
        "repeated",
        "carried-on",
        "freeze",
        "reversed",
        "unused_moments",
        "transitions",
        "three-kinds",
        "uneven-length",
        "uneven-angle",
        "uneven-wipe",
        "a-kind-used-three-times",
        "a-kind-used-twice",
        "soft-joins-do-not-count",
        "comments-first",
        "one-entry-per-later-shot",
        "comment-on-another-cut",
        "song_change-at-the-ends",
        "song_change-in-a-transition",
        "a-frame-shared",
        "warning-twice",
    ],
)
def test_faults_and_optional_notes_are_listed_apart(cut, facts, found):
    faults = [each for each in found if each[0] not in OPTIONAL]
    notes = [each for each in found if each[0] in OPTIONAL]
    checks = facts.get("checks")
    about_taste = {name: facts[name] for name in TASTE_FACTS if name in facts}
    about_faults = {
        name: value
        for name, value in facts.items()
        if name not in ("checks", "unused_moments")
    }
    assert places(listed(cut, checks, **about_faults)) == faults
    assert places(noted(cut, checks, **about_taste)) == notes


OPTIONAL = (
    "no_look",
    "plain_run",
    "off_beat_cuts",
    "even_pace",
    "clip_returns",
    "unused_moments",
    "transitions",
    "overused_transition",
    "uneven_transition",
)
TASTE_FACTS = ("song_parts", "unused_moments")


def places(entries):
    return [(each.what, each.at, each.shots) for each in entries]


def listed(cut, checks=None, **facts):
    nothing = {"warnings": [], "song_parts": [], "cut_short": []}
    nothing |= {"open_comments": [], "beat": 0.25}
    lengths = {clip.file: 100 for clip in cut.clips}
    return to_fix(cut, FPS, lengths, checks or CheckSettings(), **(nothing | facts))


def noted(cut, checks=None, **facts):
    nothing = {"song_parts": [], "unused_moments": []}
    lengths = {clip.file: 100 for clip in cut.clips}
    return optional_notes(
        cut, FPS, lengths, checks or CheckSettings(), **(nothing | facts)
    )


def test_a_reel_with_only_taste_findings_has_nothing_to_fix():
    cut = dressed()
    cut.clips = separate_files(*[CUT] * 4).clips
    parts = [part(0, 1.0, cut=0), part(1, 0.9, cut=0)]
    assert listed(cut, song_parts=parts) == []
    assert [each.what for each in noted(cut, song_parts=parts)] == [
        "no_look",
        "plain_run",
        "even_pace",
    ]


def shots_of(*files):
    cut = reel([1] * len(files), [CUT] * len(files))
    cut.clips = [
        clip.model_copy(update={"file": file})
        for clip, file in zip(cut.clips, files, strict=True)
    ]
    return cut


def plain_runs(cut, **more):
    found = [each for each in noted(cut, **more) if each.what == "plain_run"]
    return [(each.at, each.shots) for each in found]


def test_a_note_on_plain_cuts_states_the_count_and_asks_nothing():
    [entry] = noted(separate_files(*[CUT] * 4))
    assert entry.detail == "4 shots in a row with only plain cuts."


def test_a_run_of_plain_cuts_is_named_with_its_shots():
    assert plain_runs(separate_files(*[CUT] * 3)) == []
    assert plain_runs(separate_files(*[CUT] * 4)) == [(1.0, [1, 2, 3, 4])]
    looser = CheckSettings(plain_joins=3)
    assert plain_runs(separate_files(*[CUT] * 4), checks=looser) == []


def test_a_transition_splits_a_run_of_plain_cuts():
    cut = separate_files(*[CUT] * 2, then("push"), *[CUT] * 4)
    assert plain_runs(cut) == [(4.0, [4, 5, 6, 7])]


def test_a_transition_that_falls_back_to_a_cut_is_a_plain_cut():
    too_long = separate_files(*[then("push", 5)] * 4)
    assert plain_runs(too_long) == [(1.0, [1, 2, 3, 4])]


def test_a_split_inside_one_clip_is_no_plain_cut():
    assert plain_runs(shots_of("a", "b", "b", "c")) == []


def drawn(effect, from_, to):
    settings = {
        "path": {"points": [[0, 0.5], [1, 0.5]]},
        "text": {"words": "Hi", "font": "Inter", "size": 0.1, "colour": "white"},
    }[effect]
    return Use(effect=effect, **{"from": from_}, to=to, settings=settings)


@pytest.mark.parametrize(
    ("carried", "named"),
    [
        ({"effects": [drawn("path", 1.5, 2.5)]}, []),
        ({"insets": [inset(1.5, 2.0)]}, []),
        ({"insets": [inset(2.0, 2.5)]}, []),
        ({"insets": [inset(1.2, 1.8)]}, [(1.0, [1, 2, 3, 4])]),
        ({"insets": [inset(2.2, 2.8)]}, [(1.0, [1, 2, 3, 4])]),
        ({"effects": [drawn("text", 0, 4)]}, [(1.0, [1, 2, 3, 4])]),
    ],
    ids=["line", "lands-on-it", "leaves-from-it", "before", "after", "caption"],
)
def test_what_is_on_screen_at_a_cut_links_it_but_a_caption_does_not(carried, named):
    cut = separate_files(*[CUT] * 4).model_copy(update=carried)
    assert plain_runs(cut) == named


FOUR_HITS = (1.2, 1.4, 1.6, 1.8)


def hits_alone(cut, hits=FOUR_HITS, **more):
    found = [
        each for each in noted(cut, hits=hits, **more) if each.what == "hits_alone"
    ]
    return [(each.at, each.shots) for each in found]


def test_song_hits_in_a_row_with_no_cut_are_named():
    cut = reel([1.0, 1.0], [CUT] * 2)
    assert hits_alone(cut) == [(1.2, [2])]
    assert hits_alone(cut, hits=FOUR_HITS[1:]) == []
    assert hits_alone(cut, checks=CheckSettings(hits_alone=4)) == []


@pytest.mark.parametrize(
    "answer",
    [
        {"clips": reel([1.5, 0.5], [CUT] * 2).clips},
        {"clips": reel([2.0, 1.0], [then("push", 0.6), CUT]).clips},
        {"insets": [inset(1.5, 2)]},
        {"insets": [inset(0.5, 1.5)]},
        {"effects": [drawn("text", 1.5, 2)]},
        {"collages": [collage(0, "h", length=2, lands=1.5)]},
    ],
    ids=["cut", "transition", "inset-lands", "inset-leaves", "effect", "cell"],
)
def test_a_change_on_screen_among_the_hits_answers_them(answer):
    cut = reel([1.0, 1.0], [CUT] * 2).model_copy(update=answer)
    assert hits_alone(cut) == []


def test_a_link_at_the_first_join_leaves_the_run_after_it():
    cut = separate_files(*[CUT] * 5).model_copy(update={"insets": [inset(0.9, 1.1)]})
    assert plain_runs(cut) == [(2.0, [2, 3, 4, 5])]


def test_plain_cuts_and_repeats_are_not_named_while_a_reference_is_followed():
    followed = ReferenceCheck(
        name="liked_reel",
        same_song=True,
        words=None,
        transitions=Transitions(reference={}, draft={}),
    )
    assert plain_runs(separate_files(*[CUT] * 4), reference=followed) == []
    repeats = separate_files(*[then("zoom")] * 3, CUT)
    assert places(noted(repeats, reference=followed)) == []


HALF_SECOND_BEATS = [0.5 * number for number in range(20)]


def off_beat_cuts(cut, beats=HALF_SECOND_BEATS, **more):
    found = noted(cut, beats=beats, **more)
    return [each for each in found if each.what == "off_beat_cuts"]


def cuts_at(*lengths):
    return reel(lengths, [CUT] * len(lengths))


def test_cuts_between_two_beats_are_named_once_there_are_two():
    [entry] = off_beat_cuts(cuts_at(1.2, 1.2, 0.6, 1.0))
    assert (entry.at, entry.shots) == (1.2, [2, 3])
    assert entry.detail == (
        "2 of 3 cuts fall between two beats, where they feel early: 1.20, 2.40"
    )
    one = cuts_at(1.2, 0.8, 1.0)
    assert off_beat_cuts(one) == []
    assert off_beat_cuts(one, checks=CheckSettings(off_beat_cuts=0))
    two = cuts_at(1.2, 1.2, 1.0)
    assert off_beat_cuts(two, checks=CheckSettings(off_beat_cuts=2)) == []


def test_a_cut_within_reach_of_a_beat_is_on_it():
    beats = [0, 0.7, 1.4, 2.1, 2.8, 3.5]
    none_allowed = CheckSettings(off_beat_cuts=0)
    assert off_beat_cuts(cuts_at(23 / FPS, 0.7, 1.0), beats, checks=none_allowed) == []
    at_the_limit = [0, 0.93, 1.86]
    assert off_beat_cuts(cuts_at(1.0, 1.0), at_the_limit, checks=none_allowed) == []
    [entry] = off_beat_cuts(cuts_at(0.8, 1.0), [0, 0.9, 1.8], checks=none_allowed)
    assert entry.at == 0.8


def test_a_transition_between_two_beats_counts_as_a_cut():
    cut = reel([1.2, 1.2, 1.0], [then("push"), then("push"), CUT])
    [entry] = off_beat_cuts(cut)
    assert (entry.at, entry.shots) == (1.2, [2, 3])


@pytest.mark.parametrize(
    "beats",
    [[], [0, 0.5, 1.0, 3.0, 3.5, 4.0], [2.5, 3.0, 3.5], [0, 0.5, 1.0]],
    ids=["no-beats", "a-break", "before-the-first", "after-the-last"],
)
def test_a_cut_where_the_song_has_no_beats_is_not_named(beats):
    assert off_beat_cuts(cuts_at(1.2, 1.2, 1.0), beats) == []


def test_footage_that_runs_on_over_a_split_has_no_cut_there():
    none_allowed = CheckSettings(off_beat_cuts=0)
    split = cuts_at(1.2, 1.2, 1.0)
    split.clips[1] = split.clips[1].model_copy(update={"in_": 2.2, "out": 3.4})
    [entry] = off_beat_cuts(split, checks=none_allowed)
    assert (entry.at, entry.shots) == (2.4, [3])
    assert entry.detail.startswith("1 of 1 cuts")

    held = cuts_at(1.2, 1.0)
    held.clips[0] = held.clips[0].model_copy(update={"freeze": True})
    assert off_beat_cuts(held, checks=none_allowed) == []
    held.clips[1] = held.clips[1].model_copy(update={"in_": 2.2, "out": 3.2})
    assert off_beat_cuts(held, checks=none_allowed)


def test_a_cut_in_the_silence_before_the_song_is_not_named():
    cut = cuts_at(1.2, 1.0, 1.0)
    cut.settings.song = SongSettings(start=10, delay=2)
    beats = [0.5 * number for number in range(-4, 12)]
    assert off_beat_cuts(cut, beats) == []
    [entry] = off_beat_cuts(cut, beats, checks=CheckSettings(off_beat_cuts=0))
    assert entry.at == 2.2


def test_a_cut_before_the_first_heard_beat_is_measured_by_the_whole_song():
    whole_song = SimpleNamespace(beats=[0.5 * number for number in range(12)])
    heard = beat_cuts.reel_beats(whole_song, SongSettings(start=3.2, delay=1))
    assert beat_cuts.falls_between_beats(1.05, heard)
    assert not beat_cuts.falls_between_beats(1.3, heard)


def test_cuts_between_beats_are_not_named_while_a_reference_is_followed():
    followed = ReferenceCheck(
        name="liked_reel",
        same_song=True,
        words=None,
        transitions=Transitions(reference={}, draft={}),
    )
    assert off_beat_cuts(cuts_at(1.2, 1.2, 1.0), reference=followed) == []


def hits_detail(hits, beats):
    cut = reel([20.0, 1.0], [CUT] * 2)
    [entry] = [
        each for each in noted(cut, hits=hits, beats=beats) if each.what == "hits_alone"
    ]
    return entry.detail


def test_song_hits_between_beats_are_told_apart_from_those_on_them():
    head = "4 song hits in a row with no cut and nothing landing or leaving"
    assert hits_detail((1.0, 1.25, 1.5, 1.75), HALF_SECOND_BEATS) == (
        f"{head}: 1.00, 1.50. Between beats, so an accent and not a cut: 1.25, 1.75"
    )
    assert hits_detail((1.0, 1.5, 2.0, 2.55), HALF_SECOND_BEATS) == (
        f"{head}: 1.00, 1.50, 2.00, 2.55"
    )
    assert hits_detail((1.25, 1.75, 2.25, 2.75), HALF_SECOND_BEATS) == (
        f"{head}. Between beats, so an accent and not a cut: 1.25, 1.75, 2.25, 2.75"
    )
    assert hits_detail(FOUR_HITS, []) == f"{head}: 1.20, 1.40, 1.60, 1.80"


def test_both_kinds_of_many_song_hits_fit_one_detail():
    hits = [1 + 0.25 * number for number in range(40)]
    detail = hits_detail(hits, HALF_SECOND_BEATS)
    assert len(json.dumps(detail)) <= 162
    assert re.search(
        r": 1\.00, .*and \d+ more\. Between beats, .*: 1\.25, .*and \d+ more$", detail
    )


def test_the_pack_judges_cuts_against_the_beats_of_its_song(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    off_the_cut = [0.25 + 0.5 * number for number in range(20)]
    monkeypatch.setattr(
        song, "find_beats", lambda samples: (off_the_cut, off_the_cut[::4])
    )
    write_wav(folder.root / "tone.wav", tones(220, seconds=10))
    pmag("song", folder.root / "tone.wav")
    pmag("set-folder", "checks.off_beat_cuts=0")

    def noted_cuts():
        notes = pmag("review-pack")["optional_notes"]
        return [note for note in notes if note["what"] == "off_beat_cuts"]

    [note] = noted_cuts()
    assert note["shots"] == [2]
    pmag("set", "song.start=0.25")
    assert noted_cuts() == []


def clip_returns(entries):
    return [each for each in entries if each.what == "clip_returns"]


def test_a_clip_that_keeps_coming_back_is_named_with_its_shots():
    cut = shots_of("f0", "f0", "f1", "f0", "f1", "f0")
    cut.clips[5] = cut.clips[5].model_copy(update={"reverse": True})

    [entry] = clip_returns(noted(cut, clip_names={"f0": "c007", "f1": "c008"}))

    assert entry.detail == "1 clip is shown more than 2 times: c007 3."
    assert (entry.at, entry.shots) == (5, [1, 2, 4, 6])
    assert not clip_returns(noted(cut, CheckSettings(clip_returns=3)))


def test_many_clips_that_keep_coming_back_are_cut_to_fit_one_entry_most_first():
    files = [f"file-{number:02}" for number in range(14)]
    cut = shots_of(*files * 3, "file-00", "file-13", "file-05", "file-13")
    cut.clips = [
        clip.model_copy(update={"in_": 2 * number, "out": 2 * number + 1})
        for number, clip in enumerate(cut.clips)
    ]

    [entry] = clip_returns(noted(cut))

    assert entry.detail.startswith(
        "14 clips are shown more than 2 times: file-13 5, file-00 4, file-05 4, file-01 3, "
    )
    assert entry.detail.endswith(" more.")
    assert len(json.dumps(entry.detail)) <= 162


def toned(start, end, name="colour_map", **settings):
    return effect(name, start, end) | {"settings": settings}


def dressed(*effects, **settings):
    cut = reel([1.0], [CUT], effects)
    cut.settings = ProjectSettings.model_validate(settings)
    return cut


@pytest.mark.parametrize(
    "cut",
    [
        dressed(),
        dressed(look={"preset": None}),
        dressed(look={"preset": None, "strength": 1}),
        dressed(look={"strength": 0.7}),
        dressed(toned(0, 0.4)),
        dressed(toned(0, 1, mask={"matte": "wipe"})),
        dressed(toned(0, 1, "tone", object={"shot": "s1"})),
        dressed(toned(0, 1, "fade")),
        dressed(toned(0, 0.4), toned(0, 0.4, "tone")),
        dressed(toned(0.6, 100)),
        dressed(look={"strength": 0}),
        dressed(look={"preset": "another", "strength": 0}),
        dressed(vibe="cinematic", look={"preset": "muted_film", "strength": 0.8}),
        dressed(grade={"warmth": 0.2, "tint": 0.1}),
        dressed(toned(0, 1, strength=0)),
        dressed(toned(0, 1, strength=[{"at": 0, "value": 0}])),
        dressed(toned(0, 1, "tone")),
        dressed(toned(0, 1, "tone", saturation=0, x=0.5, width=1)),
        dressed(toned(0, 1, "tone", saturation=-1, width=0.5)),
        dressed(toned(0, 1, "tone", saturation=-1, x=0.4)),
        dressed(toned(0, 1, "tone", saturation=-1, y=0.6)),
        dressed(
            toned(
                0,
                1,
                "tone",
                saturation=-1,
                height=[{"at": 0, "value": 1}, {"at": 1, "value": 0.5}],
            )
        ),
    ],
    ids=[
        "default-look",
        "no-preset",
        "no-preset-at-another-strength",
        "a-strength-with-no-preset",
        "short-colour-map",
        "masked",
        "on-an-object",
        "another-effect",
        "overlapping",
        "past-the-end",
        "look-at-no-strength",
        "another-preset-at-no-strength",
        "look-a-built-in-vibe-brought",
        "white-balance-only",
        "colour-map-at-no-strength",
        "colour-map-keyed-at-no-strength",
        "tone-as-shot",
        "tone-with-defaults-written-out",
        "tone-on-a-narrow-box",
        "tone-off-centre",
        "tone-lower",
        "tone-on-a-box-that-shrinks",
    ],
)
def test_a_reel_nobody_chose_a_look_for_is_listed_once(cut):
    [entry] = noted(cut)
    assert (entry.what, entry.at, entry.shots) == ("no_look", None, [])
    assert entry.detail.startswith("Nobody chose a look")
    assert not entry.detail.endswith("…")


@pytest.mark.parametrize(
    "cut",
    [
        dressed(grade={"warmth": 0.2, "contrast": 0.1}),
        dressed(look={"preset": "another"}),
        dressed(look={"preset": "muted_film"}),
        dressed(toned(0, 1)),
        dressed(toned(0, 0.5, "tone", saturation=-1, mask=None, object=None)),
        dressed(toned(0, 0.25), toned(0.5, 0.75, "tone", contrast=0.2)),
        dressed(vibe="cinematic", look={"preset": "muted_film", "strength": 0.7}),
        dressed(vibe="my_own", look={"preset": "muted_film", "strength": 0.8}),
        dressed(
            toned(
                0,
                1,
                "tone",
                exposure=[{"at": 0, "value": 0}, {"at": 1, "value": 1}],
                x=0.4,
                width=1,
                height=1,
            ),
            toned(0, 1, "tone", saturation=-1, x=0.5, width=1),
        ),
    ],
    ids=[
        "reel-grade",
        "another-preset",
        "a-preset-an-older-project-stored",
        "long-colour-map",
        "tone-over-half",
        "short-ones-that-reach-half",
        "vibe-look-changed",
        "saved-vibe",
        "keyed-tone-beside-an-off-centre-one",
    ],
)
def test_a_reel_with_a_look_of_its_own_is_not_listed(cut):
    assert noted(cut) == []
    assert listed(cut) == []


def test_many_actions_cut_short_never_hide_what_else_fails():
    cut = shots_of(*["a", "b"] * 6)
    kinds = [each.what for each in listed(cut, cut_short=[short(1)] * 25)]
    assert "clip_returns" in [each.what for each in noted(cut)]
    assert "repeated" in kinds
    assert kinds[-2:] == ["cut_short", "more"]


def test_a_draft_is_named_when_its_grading_darkens_it_by_more_than_the_setting():
    assert listed(TWO_FILES, brightness=Brightness(0.4, 0.381)) == []
    [entry] = listed(TWO_FILES, brightness=Brightness(0.4, 0.379))
    assert (entry.what, entry.at, entry.shots) == ("darker", None, [])
    assert "0.38 of 1, and without its grading 0.40" in entry.detail
    assert entry.detail.endswith("meant to be darker.")
    looser = CheckSettings(darker=0.1)
    assert listed(TWO_FILES, brightness=Brightness(0.4, 0.379), checks=looser) == []


def test_an_even_pace_says_how_far_apart_the_averages_must_be():
    [entry] = noted(
        TWO_FILES,
        song_parts=[part(0, 2.0, changes=False), part(1, 1.8, changes=False)],
    )
    assert entry.detail.endswith("s a shot, less than 0.5 s apart.")


def test_a_look_over_only_the_first_of_two_shots_is_noted():
    cut = dressed(toned(0, 0.9))
    cut.clips = shots_of("a", "b").clips
    assert [each.what for each in noted(cut)] == ["no_look"]


def test_a_list_that_just_fits_is_whole():
    warnings = [str(number) for number in range(20)]
    entries = listed(TWO_FILES, warnings=warnings)
    assert [each.detail for each in entries] == warnings


def test_a_long_list_of_optional_notes_ends_with_the_count_of_the_rest():
    notes = noted(separate_files(*[*[CUT] * 3, then("push")] * 25, CUT))
    assert len(notes) == 20
    assert (notes[-1].what, notes[-1].detail) == (
        "more",
        "7 more entries are not listed.",
    )


def test_a_long_list_of_what_fails_ends_with_the_count_of_the_rest():
    entries = listed(
        TWO_FILES,
        warnings=[f"{number} " + "w" * 500 for number in range(25)],
        open_comments=[comment(1, "Slow.")],
    )
    assert len(entries) == 20
    assert entries[0].detail == "Comment 1: Slow."
    assert len(json.dumps(entries[1].detail)) == 162
    assert (entries[-1].what, entries[-1].detail) == (
        "more",
        "7 more entries are not listed.",
    )


@pytest.mark.parametrize("text", ["w" * 500, "あ" * 500, "🎬" * 500, '"' * 500])
def test_a_detail_is_cut_by_what_it_takes_as_json(text):
    [entry] = listed(TWO_FILES, open_comments=[comment(1, text)])
    assert 150 < len(json.dumps(entry.detail)) <= 162
    assert entry.detail.endswith("…")


def test_a_comment_on_another_cut_says_which():
    [entry] = listed(TWO_FILES, open_comments=[comment(4, "Slow.", revision=3)])
    assert entry.detail == "Comment 4 on revision 3a: Slow."


def test_the_text_of_the_pack_has_each_warning_in_full(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    warning = "Soft. " * 60
    render = sheets.render

    def with_warnings(*args, **kwargs):
        rendered = render(*args, **kwargs)
        rendered.warnings.extend([warning, warning])
        return rendered

    monkeypatch.setattr(sheets, "render", with_warnings)
    lines = CliRunner().invoke(app, ["review-pack"]).stdout.splitlines()
    assert [line for line in lines if "Soft." in line] == [f"warning: {warning}"]


def test_a_shot_that_ends_mid_action_is_named_with_what_is_missing():
    cut = played((1, 2, {}))
    (found,) = cut_short(cut, [action(1.5, 2.8)], 0.3, {})
    assert (found.shot, found.clip, found.ends, found.missing) == (1, "s1", 2, 0.8)
    assert (found.what, found.source, found.sure) == ("Pours.", "m1", True)


@pytest.mark.parametrize(
    "speed",
    [4, [{"at": 0, "value": 1}, {"at": 0.1, "value": 4}]],
    ids=["plain", "keyed"],
)
def test_what_is_missing_is_counted_in_seconds_of_the_reel(speed):
    cut = played((1, 2, {"speed": speed}))
    assert cut_short(cut, [action(1.5, 2.8)], 0.3, {}) == []
    (found,) = cut_short(cut, [action(1.5, 4)], 0.3, {})
    assert found.missing == 0.5


def test_actions_are_listed_in_the_order_they_start():
    found = cut_short(played((1, 2, {})), [action(1.6, 3), action(1.2, 3)], 0.3, {})
    assert [each.start for each in found] == [1.2, 1.6]


@pytest.mark.parametrize(
    "after",
    [(2, 3, {"file": "g"}), (2, 3, {"reverse": True}), (2.5, 3, {})],
    ids=["other-clip", "reversed", "a-gap"],
)
def test_a_shot_that_isnt_carried_on_is_judged_where_it_ends(after):
    cut = played((1, 2, {}), after)
    (found,) = cut_short(cut, [action(1.5, 2.8)], 0.3, {})
    assert found.shot == 1


def test_an_action_that_ends_within_the_margin_is_not_named():
    assert cut_short(played((1, 2, {})), [action(1.5, 2.3)], 0.3, {}) == []


def test_a_run_of_shots_in_one_clip_is_judged_where_the_run_ends():
    cut = played((1, 2, {}), (2, 3, {}))
    assert cut_short(cut, [action(1.5, 2.8)], 0.3, {}) == []
    (found,) = cut_short(cut, [action(1.5, 3.8)], 0.3, {})
    assert (found.shot, found.missing) == (2, 0.8)


def test_a_freeze_inside_a_run_does_not_end_it():
    cut = played((1, 2, {}), (2, 2.5, {"freeze": True}), (2, 3, {}))
    assert cut_short(cut, [action(1.5, 2.8)], 0.3, {}) == []


def test_a_reversed_shot_is_not_judged():
    cut = played((1, 2, {"reverse": True}))
    assert cut_short(cut, [action(1.5, 2.8)], 0.3, {}) == []


PERSON = Subject(kind="person", box=(0.4, 0.2, 0.2, 0.6))
THING = Subject(kind="object", box=(0.4, 0.2, 0.2, 0.6))


def people_in(monkeypatch, subjects, names_people=False, platform="darwin"):
    monkeypatch.setattr(sys, "platform", platform)
    unfinished = action(1.5, 2.8)._replace(names_people=names_people)
    (found,) = cut_short(played((1, 2, {})), [unfinished], 0.3, subjects)
    return found.people


def test_a_cut_short_moment_that_names_people_has_people(monkeypatch):
    assert people_in(monkeypatch, {}, names_people=True, platform="linux") is True


@pytest.mark.parametrize("second", [1, 2])
def test_a_person_seen_in_any_second_of_the_action_counts(monkeypatch, second):
    seconds = [[], [], [], []]
    seconds[second] = [PERSON]
    assert people_in(monkeypatch, {"f": seconds}) is True


def test_a_person_seen_only_outside_the_action_does_not_count(monkeypatch):
    seconds = [[PERSON], [THING], [], [PERSON]]
    assert people_in(monkeypatch, {"f": seconds}) is False


def test_an_action_in_the_last_part_second_is_judged_on_the_last_saved_second(
    monkeypatch,
):
    monkeypatch.setattr(sys, "platform", "darwin")
    cut = played((1, 2, {}))
    (found,) = cut_short(cut, [action(1.5, 2.8)], 0.3, {"f": [[PERSON]]})
    assert found.people is True


def test_people_is_unknown_without_a_subject_finder(monkeypatch):
    seconds = [[], [], [], []]
    assert people_in(monkeypatch, {"f": seconds}, platform="linux") is None


def test_people_is_unknown_without_saved_subjects(monkeypatch):
    assert people_in(monkeypatch, {"g": [[PERSON]]}) is None


def test_the_pack_says_a_moment_with_named_people_has_people(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    pmag("brief", "set", "--person", "Mia")
    moment = ["moments", "add", "c001", "--start", 1.2, "--end", 1.9, "--tags", "x"]
    pmag(*moment, "--people", "Mia", "Pours.")
    (found,) = pmag("review-pack")["cut_short"]
    assert found["people"] is True


def test_the_pack_lists_a_moment_that_the_cut_leaves_unfinished(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    pmag(
        "moments", "add", "c001", "--start", 1.2, "--end", 1.9, "--tags", "x", "Pours."
    )
    pack = pmag("review-pack")
    (found,) = pack["cut_short"]
    assert (found["shot"], found["clip"], found["source"]) == (1, "c001", "m1")
    assert found["sure"] is True
    assert found["people"] is None
    assert found["missing"] == pytest.approx(0.4)


def test_the_pack_works_without_shots_and_cannot_tell_people(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    pmag(
        "moments", "add", "c001", "--start", 1.2, "--end", 1.9, "--tags", "x", "Pours."
    )
    (folder.analysis / "shots.json").unlink(missing_ok=True)
    monkeypatch.setattr(sys, "platform", "darwin")
    (found,) = pmag("review-pack")["cut_short"]
    assert found["people"] is None
