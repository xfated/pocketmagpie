import json
from datetime import datetime

import cv2
import pytest
from helpers import ffmpeg
from typer.testing import CliRunner

from pocketmagpie import cli, edit
from pocketmagpie.assemble import HISTORY, Clip, add_revision, load_revision
from pocketmagpie.cli import app
from pocketmagpie.comments import (
    add_comment,
    comments,
    describe,
    finish_comment,
    keep_comment,
    reopen_comment,
    sorted_since,
)
from pocketmagpie.keys import Key
from pocketmagpie.scan import File, Library
from pocketmagpie.sheets import comment_view
from pocketmagpie.state import UserError, activities, open_folder


def clip(slot, start, out, speed=1.0):
    return Clip.model_validate(
        {
            "slot": slot,
            "shot": f"s{slot}",
            "file": f"f{slot}",
            "in": start,
            "out": out,
            "speed": speed,
            "why": "",
        }
    )


def slots(shown):
    return [c["slot"] for c in shown["clips"]]


@pytest.fixture
def folder(tmp_path):
    folder = open_folder(tmp_path)
    files = [
        File(id="f1", path="a.mp4", copies=[], kind="video", clip="c001"),
        File(id="f2", path="b.mp4", copies=[], kind="video", clip="c002", missing=True),
    ]
    Library(files=files).save(folder.analysis / "library.json")
    two_seconds = clip(1, 0, 2)
    three_seconds_at_half_speed = clip(2, 4, 5.5, 0.5)
    add_revision(folder, None, "build", [two_seconds, three_seconds_at_half_speed])
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


def test_a_comment_keeps_its_moment_text_and_revision(folder):
    shown = describe(folder, add_comment(folder, " the sky ", 3.0))
    assert (shown["text"], shown["start"], shown["revision"]) == ("the sky", 3.0, 1)


def test_a_spot_is_saved_on_a_frame_with_its_format_and_reads_back(folder):
    made = add_comment(folder, "this sign", 1.249, spot=(0.25, 0.75, None))
    [saved] = comments(folder)
    assert saved == made
    assert (saved.x, saved.y, saved.format) == (0.25, 0.75, "reels_vertical")
    assert saved.start == pytest.approx(37 / 30, abs=0.001)


def test_a_spot_at_the_very_end_is_on_the_last_frame(folder):
    made = add_comment(folder, "end", 5, spot=(0, 1, None))
    assert made.start == pytest.approx(149 / 30, abs=0.001)


def test_a_comment_without_a_spot_is_saved_and_shown_as_before(folder):
    assert "still" not in comment_view(folder, add_comment(folder, "the sky", 3.0))
    [saved] = json.loads((folder.artifacts / "comments.json").read_text())["comments"]
    assert not {"x", "y", "format", "part", "about", "loved"} & set(saved)


@pytest.mark.parametrize(
    ("spot", "end", "message"),
    [
        ((1.01, 0.5, None), None, "from 0 to 1"),
        ((0.5, -0.1, None), None, "from 0 to 1"),
        ((float("nan"), 0.5, None), None, "from 0 to 1"),
        ((0.5, 0.5, None), 2.0, "one moment"),
        ((0.5, 0.5, "cinema"), None, "no format"),
    ],
)
def test_a_spot_that_makes_no_sense_is_refused(folder, spot, end, message):
    with pytest.raises(UserError, match=message):
        add_comment(folder, "x", 1, end, spot=spot)
    assert comments(folder) == []


def test_a_spot_is_kept_to_four_decimals_with_no_minus_zero(folder):
    made = add_comment(folder, "edge", 1, spot=(-0.0, 1e-05, None))
    assert (str(made.x), str(made.y)) == ("0.0", "0.0")


def test_the_command_needs_both_halves_of_a_spot(folder):
    result = pmag("comment", "x", "--at", "1", "--x", "0.5")
    assert result.exit_code == 1
    assert "both --x and --y" in result.output
    assert comments(folder) == []


def draft_of_grey(folder, revision=1, then_blue_from=9):
    place = folder.output
    place.mkdir(exist_ok=True)
    video = place / f"trip-reels_vertical-r{revision}-draft-0123abcd.mp4"
    blue = f"drawbox=c=blue:t=fill:enable='gte(t,{then_blue_from})'"
    source = f"color=c=gray:s=108x192:r=30:d=5,{blue}"
    ffmpeg("-f", "lavfi", "-i", source, "-y", video)


def red_at(picture, x, y):
    height, width = picture.shape[:2]
    blue, green, red = picture[int(y * (height - 1)), int(x * (width - 1))]
    return red > 180 and green < 90 and blue < 90


def test_claude_sees_a_still_of_the_draft_with_the_spot_marked(folder):
    draft_of_grey(folder)
    made = add_comment(folder, "this", 1, spot=(0.25, 0.75, None))
    found = comment_view(folder, made)
    assert (found["x"], found["y"], found["format"]) == (0.25, 0.75, "reels_vertical")
    picture = cv2.imread(found["still"])
    assert red_at(picture, 0.25, 0.75)
    assert not red_at(picture, 0.75, 0.25)


@pytest.mark.parametrize(("at", "blue"), [(29 / 30, False), (1, True)])
def test_the_still_is_the_frame_that_the_comment_is_on(folder, at, blue):
    draft_of_grey(folder, then_blue_from=1)
    made = add_comment(folder, "this", at, spot=(0.5, 0.5, None))
    corner = cv2.imread(comment_view(folder, made)["still"])[2, 2]
    assert bool(corner[0] > 180 and corner[2] < 90) is blue


def test_a_spot_with_no_draft_of_its_revision_has_no_still(folder):
    other_revision = folder.output / "trip-reels_vertical-r2-draft-0123abcd.mp4"
    other_revision.parent.mkdir(exist_ok=True)
    other_revision.touch()
    made = add_comment(folder, "this", 1, spot=(0.5, 0.5, None))
    assert comment_view(folder, made)["still"] is None


@pytest.mark.parametrize("damage", ["not a video", "too short", "format removed"])
def test_a_draft_that_cannot_be_read_leaves_only_that_still_empty(folder, damage):
    draft_of_grey(folder)
    made = add_comment(folder, "this", 4, spot=(0.5, 0.5, None))
    [video] = (folder.output).glob("*.mp4")
    if damage == "not a video":
        video.write_bytes(b"nothing")
    elif damage == "too short":
        source = "color=c=gray:s=108x192:r=30:d=1"
        ffmpeg("-f", "lavfi", "-i", source, "-y", video)
    else:
        video.rename(video.with_name("trip-gone-r1-draft-0123abcd.mp4"))
        made = made.model_copy(update={"format": "gone"})
    assert comment_view(folder, made)["still"] is None


def test_the_list_says_where_the_spot_is_and_which_still_shows_it(folder):
    draft_of_grey(folder)
    assert (
        pmag("comment", "this", "--at", "1", "--x", "0.25", "--y", "0.75").exit_code
        == 0
    )
    said = pmag("comments").output
    assert "spot 25% across and 75% down" in said
    assert "Still: " in said
    listed = json.loads(pmag("comments", "--json").stdout)["comments"][0]
    assert listed["still"].endswith("comment-1.jpg")


def test_a_moment_says_the_clip_and_second_on_screen(folder):
    shown = describe(folder, add_comment(folder, "the sky", 3.0))
    assert [(c["slot"], c["clip"], c["second"]) for c in shown["clips"]] == [
        (2, None, 4.5)
    ]


def test_a_part_names_every_clip_that_it_covers(folder):
    shown = describe(folder, add_comment(folder, "both", 1, 5))
    assert slots(shown) == [1, 2]
    assert shown["clips"][0]["clip"] == "c001"


def test_the_end_of_the_reel_is_about_the_last_clip(folder):
    assert slots(describe(folder, add_comment(folder, "the end", 5))) == [2]


def test_a_part_that_ends_where_a_clip_starts_is_not_about_that_clip(folder):
    assert slots(describe(folder, add_comment(folder, "first", 1, 2))) == [1]


def test_a_moment_at_zero_is_allowed(folder):
    assert slots(describe(folder, add_comment(folder, "start", 0))) == [1]


def test_a_boundary_made_of_float_sums_still_starts_the_next_clip(folder):
    add_revision(
        folder, None, "small", [clip(1, 0, 0.1), clip(2, 0, 0.2), clip(3, 0, 1)]
    )
    assert slots(describe(folder, add_comment(folder, "x", 0.3))) == [3]
    assert slots(describe(folder, add_comment(folder, "y", 0.1, 0.3))) == [2]


def test_a_moment_past_the_reel_is_refused(folder):
    with pytest.raises(UserError, match="from 0 to 5.00"):
        add_comment(folder, "late", 5.1)


@pytest.mark.parametrize("text", ["  ", "x" * 1001])
def test_text_of_no_use_or_too_long_is_refused(folder, text):
    with pytest.raises(UserError, match="1 to 1,000 characters"):
        add_comment(folder, text, 1)


def test_a_thousand_characters_are_allowed(folder):
    assert len(add_comment(folder, "x" * 1000, 1).text) == 1000


@pytest.mark.parametrize(
    "which, fix",
    [
        ({"revision": 1, "alternative": "z"}, "a, b or c"),
        ({"alternative": "b"}, "add --revision"),
    ],
)
def test_an_unknown_alternative_or_one_without_a_revision_is_refused(
    folder, which, fix
):
    with pytest.raises(UserError, match=fix):
        add_comment(folder, "x", 1, **which)


def test_a_comment_on_an_older_revision_is_about_that_revision(folder):
    add_revision(folder, None, "shorter", [clip(1, 0, 1)])
    older = add_comment(folder, "old", 3.0, revision=1)
    assert (older.alternative, older.revision) == ("a", 1)
    assert slots(describe(folder, older)) == [2]
    with pytest.raises(UserError, match="from 0 to 1.00"):
        add_comment(folder, "newer", 3.0)


def test_a_revision_without_an_alternative_is_of_the_alternative_being_watched(folder):
    add_revision(folder, None, "other", [clip(1, 0, 1)], alternative="b")
    made = add_comment(folder, "x", 0.5, revision=1)
    assert (made.alternative, made.revision) == ("b", 1)


def test_a_revision_that_does_not_exist_is_refused_with_a_fix(folder):
    with pytest.raises(UserError, match="no revision 7.*Fix:"):
        add_comment(folder, "x", 1, revision=7)


def test_the_second_of_a_clip_follows_its_speed_ramp(folder):
    ramp = [Key(at=0, value=1), Key(at=2, value=3)]
    add_revision(folder, None, "ramp", [clip(1, 0, 4, ramp)])
    made = add_comment(folder, "faster", 1.0)
    assert describe(folder, made)["clips"][0]["second"] == pytest.approx(1.5)


def test_a_comment_can_be_done_and_opened_again(folder):
    made = add_comment(folder, "the sky", 3.0)
    finish_comment(folder, made.id, "Graded it")
    assert comments(folder)[0].done.note == "Graded it"
    reopen_comment(folder, made.id)
    assert comments(folder)[0].done is None


def test_a_comment_that_is_not_there_cannot_be_finished(folder):
    with pytest.raises(UserError, match="no comment 9"):
        finish_comment(folder, 9, "x")


def test_a_revision_that_cannot_be_read_has_no_clips(folder):
    made = add_comment(folder, "x", 1)
    (folder.artifacts / "edits/a/r0001.json").write_text("{")
    assert describe(folder, made)["clips"] == []


def test_a_library_that_cannot_be_read_gives_clips_without_ids(folder):
    made = add_comment(folder, "x", 1)
    (folder.analysis / "library.json").write_text("{")
    assert [(c["slot"], c["clip"]) for c in describe(folder, made)["clips"]] == [
        (1, None)
    ]
    assert pmag("comment", "y", "--at", "1", "--json").exit_code == 0
    assert pmag("comments", "--json").exit_code == 0


def test_a_comment_is_added_and_listed_by_the_cli_with_open_ones_first(folder):
    assert pmag("comment", "--at", "1", "--", "- hold on").exit_code == 0
    assert pmag("comment", "again", "--at", "1", "--to", "3", "--json").exit_code == 0
    pmag("comments", "--done", "1", "--note", "Held")
    listed = json.loads(pmag("comments", "--json").stdout)["comments"]
    assert [(c["id"], c["text"]) for c in listed] == [(2, "again"), (1, "- hold on")]
    assert listed[1]["done"]["note"] == "Held"


def test_a_comment_is_reopened_by_the_cli(folder):
    add_comment(folder, "x", 1)
    pmag("comments", "--done", "1", "--note", "Held")
    assert pmag("comments", "--reopen", "1").exit_code == 0
    assert comments(folder)[0].done is None


def test_done_needs_a_note(folder):
    add_comment(folder, "x", 1)
    refused = pmag("comments", "--done", "1")
    assert refused.exit_code != 0 and "--note" in refused.output
    assert comments(folder)[0].done is None


@pytest.mark.parametrize("text", ["At 51.5072, -0.1276", "At 51\u00b0 north"])
def test_a_comment_that_says_where_a_clip_was_filmed_is_refused_and_not_saved(
    folder, text
):
    refused = pmag("comment", "--at", "1", "--", text)
    assert refused.exit_code != 0 and "where a clip was filmed" in refused.output
    assert comments(folder) == []


def test_a_done_note_that_says_where_a_clip_was_filmed_is_refused(folder):
    add_comment(folder, "x", 1)
    refused = pmag("comments", "--done", "1", "--note", "Moved to 51.5072, -0.1276")
    assert refused.exit_code != 0 and "where a clip was filmed" in refused.output
    assert comments(folder)[0].done is None


def test_a_note_without_done_is_refused(folder):
    refused = pmag("comments", "--note", "Held")
    assert refused.exit_code != 0 and "Fix:" in refused.output


def test_done_and_reopen_together_are_refused(folder):
    add_comment(folder, "x", 1)
    refused = pmag("comments", "--done", "1", "--note", "Held", "--reopen", "1")
    assert refused.exit_code != 0 and "Fix:" in refused.output
    assert comments(folder)[0].done is None


def test_a_comment_without_clips_does_not_name_a_slot(folder):
    add_comment(folder, "x", 1)
    (folder.artifacts / "edits/a/r0001.json").write_text("{")
    assert "slot" not in pmag("comments").output


def test_a_note_names_its_part_and_a_loved_one_waits_until_claude_sorts_it(
    folder, monkeypatch
):
    command = ("comment", "more", "--at", "3", "--part", "clips/2/speed", "--love")
    made = json.loads(pmag(*command, "--json").stdout)
    assert (made["part"], made["about"]) == ("clips/2/speed", "Slow motion: Clip 2")
    assert (made["liked"], made["loved"], made["to_learn"]) == (True, True, True)
    assert (
        "About: Slow motion: Clip 2\n  Loved: to learn from" in pmag("comments").output
    )
    keep_comment(folder, made["id"], True)
    assert describe(folder, comments(folder)[0])["to_learn"]
    keep_comment(folder, made["id"], False)
    assert not describe(folder, comments(folder)[0])["to_learn"]
    keep_comment(folder, made["id"], True)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    listed = json.loads(pmag("comments", "--sort", "1", "--keep", "--json").stdout)
    assert not listed["comments"][0]["to_learn"]
    reopen_comment(folder, made["id"])
    [saved] = comments(folder)
    assert (saved.loved, saved.liked, saved.about) == (False, False, made["about"])


def test_a_note_is_replaced_in_one_step_and_keeps_what_claude_learnt_from_it(
    folder, monkeypatch
):
    at_a_spot = ("--at", "1.234", "--x", "0.5", "--y", "0.5")
    pmag("comment", "Love this", *at_a_spot, "--love")
    pmag("comment", "slower", "--at", "2")
    start = comments(folder)[0].start
    pmag("taste", "add", "--new", "--topic", "other", "--kind", "like", "calm")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("comments", "--sort", "1", "--keep", "--taste", "t1")
    pmag("comments", "--sort", "2", "--taste", "t1")
    refused = pmag("comment", "mine", "--at", "1", "--replaces", "1")
    assert "Only the user removes a comment" in refused.output
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")

    assert "no comment 9" in pmag("comment", "x", "--at", "1", "--replaces", "9").output
    where = ("--at", str(start), "--x", "0.5", "--y", "0.5")
    pmag("comment", "So calm", *where, "--love", "--replaces", "1")
    pmag("comment", "Slower here", "--at", "2", "--replaces", "2")

    loved, plain = comments(folder)
    assert (loved.id, loved.text, loved.start) == (3, "So calm", start)
    assert loved.sort.tastes == ["t1"] and loved.to_learn
    assert (plain.id, plain.text) == (4, "Slower here")
    assert plain.sort.tastes == ["t1"] and not plain.is_kept
    assert activities(folder)[-1].command.endswith("--replaces 2")

    keep_comment(folder, 3, False)
    pmag("comment", "So very calm", *where, "--love", "--replaces", "3")
    stopped = comments(folder)[-1]
    assert (stopped.loved, stopped.is_kept, stopped.to_learn) == (True, False, False)
    assert stopped.sort.tastes == ["t1"]


def test_a_note_on_the_whole_video_runs_to_its_end_and_lists_no_clips(folder):
    made = add_comment(folder, "calmer", 3.0, part="whole_video")
    assert (made.start, made.end, made.about) == (0, 5, "The whole video")
    assert describe(folder, made)["clips"] == []
    with pytest.raises(UserError, match="one moment"):
        add_comment(folder, "x", 1, spot=(0.5, 0.5, None), part="whole_video")


def test_a_part_that_the_watched_revision_does_not_have_is_refused(folder):
    add_revision(folder, None, "shorter", [clip(1, 0, 2)])
    with pytest.raises(UserError, match="no part 'clips/2'"):
        add_comment(folder, "x", 1, part="clips/2")
    assert add_comment(folder, "x", 1, revision=1, part="clips/2").about == "Clip 2"


def test_the_text_of_a_comment_is_not_logged(folder):
    pmag("comment", "--at", "1", "--", "- the lake house")
    pmag("comments", "--done", "1", "--note", "the lake house")
    pmag(
        "request-tool",
        "Hold",
        "--why",
        "comment 1: the lake house",
        "--skill",
        "judge-draft",
    )
    assert all("lake" not in line.command for line in activities(folder))


@pytest.fixture
def as_claude(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr(edit, "_outlasts_song", lambda *_: False)


def make_edit(folder):
    add_revision(folder, load_revision(folder), "edit", [clip(1, 0, 1)])


def assert_refused(folder, result):
    assert result.exit_code == 1
    assert "Nothing changed since comment 1" in result.output
    assert "Fix: make the change with pmag edit or pmag build" in result.output
    assert comments(folder)[0].done is None


def finish():
    return pmag("comments", "--done", "1", "--note", "Shorter")


def test_claude_finishes_a_comment_only_after_an_edit(folder, as_claude):
    add_comment(folder, "shorter", 1)
    assert_refused(folder, finish())
    make_edit(folder)
    accepted = finish()
    assert accepted.exit_code == 0
    fixed = comments(folder)[0].done
    assert (fixed.alternative, fixed.revision) == ("a", 2)
    assert "Done in revision 2a: Shorter" in pmag("comments").output


def undone_to_the_watched_revision(folder):
    add_comment(folder, "shorter", 1)
    make_edit(folder)
    edit.undo(folder)


def picked_after_an_older_revision_comment(folder):
    make_edit(folder)
    add_comment(folder, "old", 1, revision=1)
    edit.pick(folder, "a")


def picked_then_undone_and_redone(folder):
    picked_after_an_older_revision_comment(folder)
    edit.undo(folder)
    edit.redo(folder)


def undone_and_redone(folder):
    make_edit(folder)
    add_comment(folder, "shorter", 1)
    edit.undo(folder)
    edit.redo(folder)


def restored_to_an_older_revision(folder):
    make_edit(folder)
    add_revision(folder, load_revision(folder), "edit", [clip(1, 0, 0.5)])
    add_comment(folder, "shorter", 0.25)
    edit.restore(folder, 2)


@pytest.mark.parametrize(
    "setup",
    [
        undone_to_the_watched_revision,
        picked_after_an_older_revision_comment,
        picked_then_undone_and_redone,
        undone_and_redone,
        restored_to_an_older_revision,
    ],
    ids=["undo", "older-revision-noop", "pick-undo-redo", "undo-redo", "restore"],
)
def test_claude_cannot_finish_when_no_new_revision_was_made(folder, as_claude, setup):
    setup(folder)
    assert_refused(folder, finish())


def test_comments_saved_by_an_older_build_still_load_and_can_be_finished(
    folder, as_claude
):
    path = folder.artifacts / "comments.json"
    made = "2026-01-01T00:00:00Z"
    path.write_text(
        json.dumps(
            {
                "comments": [
                    {
                        "id": 1,
                        "at": made,
                        "actor": "you-ui",
                        "start": 1.0,
                        "text": "open",
                        "alternative": "a",
                        "revision": 1,
                    },
                    {
                        "id": 2,
                        "at": made,
                        "actor": "you-ui",
                        "start": 1.0,
                        "text": "old",
                        "alternative": "a",
                        "revision": 1,
                        "done": {"at": made, "note": "fixed"},
                    },
                ]
            }
        )
    )
    shown = pmag("comments").output
    assert "1 (open)" in shown and "2 (done)" in shown
    assert "Done in revision" not in shown and "Done: fixed" in shown
    make_edit(folder)
    assert finish().exit_code == 0
    saved = json.loads(path.read_text())["comments"]
    assert "head" not in saved[0] and saved[0]["done"]["revision"] == 2
    assert saved[1]["done"] == {"at": made, "note": "fixed"}


@pytest.mark.parametrize("who", ["you-terminal", "you-ui"])
def test_a_person_may_finish_a_comment_without_an_edit(folder, monkeypatch, who):
    monkeypatch.setenv("PMAG_ACTOR", who)
    add_comment(folder, "x", 1)
    assert finish().exit_code == 0
    assert comments(folder)[0].done.revision == 1


def lose_history(folder, how):
    history = folder.artifacts / HISTORY
    if how == "missing":
        history.unlink()
    else:
        history.write_text("not json\n")


@pytest.mark.parametrize("how", ["missing", "garbage"])
def test_claude_cannot_finish_when_the_history_shows_no_edit(folder, as_claude, how):
    make_edit(folder)
    add_comment(folder, "shorter", 1)
    lose_history(folder, how)
    result = finish()
    assert result.exit_code == 1
    assert "Fix: ask the user to mark it done" in result.output
    assert comments(folder)[0].done is None


@pytest.mark.parametrize("how", ["missing", "garbage"])
def test_the_user_can_finish_when_the_history_shows_no_edit(folder, monkeypatch, how):
    monkeypatch.setenv("PMAG_ACTOR", "you-terminal")
    add_comment(folder, "shorter", 1)
    lose_history(folder, how)
    assert finish().exit_code == 0
    assert comments(folder)[0].done is not None


def sorted_of(folder, number=1):
    return next(c for c in comments(folder) if c.id == number).sort


def test_a_comment_is_sorted_by_the_cli_as_kept_and_taught(folder):
    add_comment(folder, "cuts too fast", 1)
    pmag(
        "taste",
        "add",
        "--new",
        "--topic",
        "other",
        "--kind",
        "dislike",
        "cuts too fast",
    )
    sorting = pmag("comments", "--sort", "1", "--keep", "--taste", "t1", "--json")
    shown = json.loads(sorting.stdout)["comments"][0]["sort"]
    assert (shown["keep"], shown["tastes"]) == (True, ["t1"])
    plain = pmag("comments", "--sort", "1", "--keep", "--taste", "t1", "--taste", "t1")
    assert "  Kept for this video; taught t1." in plain.stdout
    assert sorted_of(folder).tastes == ["t1"]


def test_sorting_again_replaces_the_sort(folder):
    add_comment(folder, "x", 1)
    pmag("comments", "--sort", "1", "--keep")
    assert "  A one-off." in pmag("comments", "--sort", "1").stdout
    assert sorted_of(folder).keep is False


def test_an_unknown_taste_is_refused_and_nothing_is_saved(folder):
    add_comment(folder, "x", 1)
    refused = pmag("comments", "--sort", "1", "--taste", "t9")
    assert refused.exit_code != 0 and "no taste note t9" in refused.output
    assert sorted_of(folder) is None


def test_keep_and_taste_without_sort_are_refused(folder):
    add_comment(folder, "x", 1)
    for flag in (["--keep"], ["--taste", "t1"]):
        refused = pmag("comments", *flag)
        assert refused.exit_code != 0 and "--sort" in refused.output


def test_a_comment_is_done_and_sorted_in_one_call(folder):
    add_comment(folder, "x", 1)
    done = pmag("comments", "--done", "1", "--note", "Held", "--sort", "1", "--keep")
    assert done.exit_code == 0
    [saved] = comments(folder)
    assert saved.done and saved.sort and saved.sort.keep


def test_done_and_sort_in_one_call_are_saved_together_or_not_at_all(folder):
    add_comment(folder, "x", 1)
    pmag("comments", "--done", "1", "--note", "Held", "--sort", "1", "--taste", "t9")
    assert comments(folder)[0].done is None
    pmag("comments", "--done", "1", "--note", "At 51.5072, -0.1276", "--sort", "1")
    assert comments(folder)[0].sort is None
    assert "no comment 4" in pmag("comments", "--sort", "4").output


@pytest.mark.parametrize(
    ("flags", "line"),
    [(["--keep"], "  Kept for this video."), (["--taste", "t1"], "  Taught t1.")],
)
def test_the_listing_says_what_a_sort_kept_or_taught(folder, flags, line):
    add_comment(folder, "x", 1)
    pmag("taste", "add", "--new", "--topic", "other", "--kind", "like", "slow")
    plain = pmag("comments", "--sort", "1", *flags)
    assert line in plain.stdout.splitlines()
    assert comments(folder)[0].sort.actor


def test_a_comment_shows_the_note_that_replaced_what_it_taught(folder):
    add_comment(folder, "cuts too fast", 1)
    pmag(
        "taste",
        "add",
        "--new",
        "--topic",
        "pacing",
        "--kind",
        "dislike",
        "cuts too fast",
    )
    pmag("comments", "--sort", "1", "--keep", "--taste", "t1")
    pmag(
        "taste",
        "add",
        "--new",
        "--topic",
        "pacing",
        "--kind",
        "dislike",
        "fast cuts",
        "--replaces",
        "t1",
    )

    def taught():
        shown = json.loads(pmag("comments", "--json").stdout)["comments"][0]
        return shown["sort"]["tastes"]

    assert taught() == ["t2"]
    assert sorted_of(folder).tastes == ["t1"]
    pmag("taste", "remove", "t2")
    assert taught() == []


def test_keeping_a_comment_changes_only_whether_it_is_kept(folder):
    add_comment(folder, "x", 1)
    pmag("taste", "add", "--new", "--topic", "pacing", "--kind", "like", "slow")
    assert keep_comment(folder, 1, True).sort.tastes == []
    pmag("comments", "--sort", "1", "--keep", "--taste", "t1")
    keep_comment(folder, 1, False)
    assert (sorted_of(folder).keep, sorted_of(folder).tastes) == (False, ["t1"])


def test_notes_merged_into_one_show_once_and_keeping_stores_the_live_id(folder):
    add_comment(folder, "cuts too fast", 1)
    for text in ("cuts too fast", "fast cuts"):
        pmag("taste", "add", "--new", "--topic", "pacing", "--kind", "dislike", text)
    pmag("comments", "--sort", "1", "--keep", "--taste", "t1", "--taste", "t2")
    pmag(
        *(
            "taste",
            "add",
            "--new",
            "--topic",
            "pacing",
            "--kind",
            "dislike",
            "Slower cuts",
        ),
        *("--replaces", "t1", "--replaces", "t2"),
    )
    shown = json.loads(pmag("comments", "--json").stdout)["comments"][0]
    assert shown["sort"]["tastes"] == ["t3"]
    assert keep_comment(folder, 1, True).sort.tastes == ["t3"]


def test_a_liked_comment_is_listed_after_the_open_ones_and_is_never_both_done_and_liked(
    folder,
):
    pmag("comment", "love this", "--at", "1", "--like")
    pmag("comment", "too slow", "--at", "2")
    pmag("comment", "i like the sky", "--at", "3")
    refused = pmag("comments", "--done", "2", "--note", "x", "--like", "2")
    assert refused.exit_code == 1 and "--like" in refused.output
    pmag("comments", "--like", "3")

    shown = json.loads(pmag("comments", "--json").stdout)["comments"]

    assert [(each["id"], each.get("liked", False)) for each in shown] == [
        (2, False),
        (1, True),
        (3, True),
    ]
    assert "1 (liked)" in pmag("comments").stdout
    saved = json.loads((folder.artifacts / "comments.json").read_text())
    assert ["liked" in each for each in saved["comments"]] == [True, False, True]

    done = pmag("comments", "--done", "1", "--note", "x")
    assert "Comment 1 is liked, so it asks for no change" in done.output
    pmag("comments", "--done", "2", "--note", "Shorter")
    pmag("comments", "--like", "2")
    assert comments(folder)[1].done is None


def test_a_newly_liked_moment_counts_as_sorted_since(folder):
    before = datetime.now().astimezone()
    pmag("comment", "love this", "--at", "1", "--like")
    pmag("comment", "nice", "--at", "2")
    assert sorted_since(folder, before) == [1]
    pmag("comments", "--like", "2")
    assert sorted_since(folder, before) == [1, 2]


def test_digits_after_a_like_on_a_new_comment_stay_out_of_the_log():
    assert cli.logged(["comment", "--at", "3", "--like", "90210"]) == (
        "comment --at 3 --like <text>"
    )
    assert cli.logged(["comments", "--like", "3"]) == "comments --like 3"


def test_liking_a_comment_again_keeps_it_and_reopening_takes_the_like_back(folder):
    pmag("comment", "love this", "--at", "1", "--like")
    pmag("comments", "--sort", "1")
    pmag("comments", "--like", "1")
    assert sorted_of(folder).keep is True
    pmag("comments", "--reopen", "1")
    [saved] = comments(folder)
    assert saved.is_open and not saved.is_kept
