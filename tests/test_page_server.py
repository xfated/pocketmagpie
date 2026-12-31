import json
import shutil
import signal
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from helpers import ffmpeg, pmag, save_a_used_song
from test_moments import make_folder
from test_server import SYNTHETIC, address, ask, post
from test_talk import claude, until

from pocketmagpie import cards, reference, server
from pocketmagpie import scenes as scenes_of_clips
from pocketmagpie.assemble import BY_HAND_REASON, Clip, Head, Revision
from pocketmagpie.comments import add_comment, comments, finish_comment
from pocketmagpie.machines import (
    Job,
    NeedsApproval,
    approvals,
    check_approval,
    job,
)
from pocketmagpie.moments import add_moment
from pocketmagpie.notes import brief, set_brief, set_note
from pocketmagpie.project import ProjectSettings
from pocketmagpie.render import Made, render_step
from pocketmagpie.state import Follow, activities, fingerprint, open_folder

__all__ = ["address", "claude"]


@pytest.fixture
def folder(tmp_path):
    return make_folder(tmp_path)


@pytest.fixture
def empty(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def got(address, path):
    status, _, body = ask(address, path)
    assert status == 200, body
    return json.loads(body)


def sent(address, folder, name, /, **details):
    status, answer = post(address, name, folder=str(folder.root), **details)
    assert status == 200, answer
    return answer


def scenes(address):
    return {each["clip"]: each for each in got(address, "/api/scenes")["scenes"]}


def test_a_scene_says_its_name_who_described_it_and_whether_it_is_ticked(
    address, folder, monkeypatch
):
    add_moment(folder, "c002", 1, 2, "car", "", "A car passes. It is red.")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    set_note(folder, "c001", "A street at Mt. Fuji. People walk.")
    pmag("picks", "tick", "c003", "--why", "the view")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    found = got(address, "/api/scenes")
    first, second, third = found["scenes"]
    assert (first["name"], first["described_by"]) == ("A street at Mt. Fuji", "claude")
    assert (second["name"], second["described_by"]) == ("A car passes", None)
    assert first["kind"] == "video"
    assert first["shape"] == pytest.approx(16 / 9, 0.01)
    assert (second["ticked"], second["good"], second["tags"]) == (True, True, ["car"])
    assert third["name"] == third["file"] == "c.mp4"
    assert (third["kind"], third["by"], third["changed"]) == (
        "video",
        "claude",
        "added",
    )
    assert (third["why"], third["day"]) == ("the view", None)
    facts = {name: value for name, value in found.items() if name != "scenes"}
    assert facts == {
        "waiting": 1,
        "added": 0,
        "taken_out": 0,
        "open_notes": 0,
        "next_draft": 1,
        "has_cut": False,
        "edit": None,
        "new_song": False,
        "idea_changed": False,
    }


def test_status_names_files_that_cannot_be_used(address, empty):
    def unusable():
        return got(address, "/api/status")["project"]["unusable"]

    root = empty.root
    shutil.copy(SYNTHETIC / "landscape.mp4", root / "good.mp4")
    shutil.copy(SYNTHETIC / "landscape.mp4", root / "copy.mp4")
    (root / "broken.mp4").write_bytes(b"not a video")
    (root / "link.mp4").symlink_to(root / "good.mp4")
    ffmpeg("-f", "lavfi", "-i", "sine=d=1", root / "song.m4a")
    shutil.copy(root / "song.m4a", root / "no-picture.mp4")
    assert unusable() == []
    pmag("scan")
    assert unusable() == ["broken.mp4", "link.mp4", "no-picture.mp4"]
    (root / "later.mp4").write_bytes(b"not a video either")
    assert unusable() == []
    for name in ("good.mp4", "copy.mp4"):
        (root / name).write_bytes(b"half a copy")
    pmag("scan")
    assert {"good.mp4", "copy.mp4"} <= set(unusable())


def test_the_page_ticks_marks_and_undoes(address, folder, monkeypatch):
    whole = [{"clip": clip, "start": 0, "end": 7.504} for clip in ("c001", "c002")]
    sent(address, folder, "picks", scenes=whole, ticked=True)
    sent(address, folder, "picks", scenes=whole[:1], ticked=True, part=[1, 2.5])
    sent(address, folder, "picks/good", clip="c003", start=0, end=7.504, good=True)
    found = scenes(address)
    assert [each["ticked"] for each in found.values()] == [True, True, True]
    assert (found["c001"]["parts"], found["c001"]["by"]) == ([[1, 2.5]], "you")
    assert (found["c001"]["split"], found["c001"]["scenes"][0]["parts"]) == (
        False,
        [[1, 2.5]],
    )
    assert [line.command for line in activities(folder)][-2:] == [
        "picks untick c001 --part 0-7.504; picks tick c001 --also --part 1-2.5",
        "picks good c003 --part 0-7.504",
    ]
    second = {"clip": "c002", "start": 0, "end": 7.504}
    for wanted in (True, False):
        sent(address, folder, "picks/dont-use", **second, dont_use=wanted)
        found = scenes(address)["c002"]
        assert (found["ticked"], found["scenes"][0]["dont_use"]) == (
            not wanted,
            wanted,
        )
        assert found["dont_use"] == ([[0, 7.504]] if wanted else [])
    assert [line.command for line in activities(folder)][-2:] == [
        "picks dont-use c002 --part 0-7.504",
        "picks dont-use c002 --part 0-7.504 --take-back",
    ]
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("picks", "untick", "c002", "--asked")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    sent(address, folder, "picks/undo")
    assert scenes(address)["c002"]["ticked"]
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("picks", "untick", "c002", "--asked")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    assert got(address, "/api/scenes")["waiting"] == 1
    sent(address, folder, "picks/seen")
    assert got(address, "/api/scenes")["waiting"] == 0
    assert activities(folder)[-1].command == "picks seen"


def test_the_page_corrects_a_description_and_takes_the_correction_back(address, folder):
    sent(address, folder, "describe", clip="c001", text="The balloon.")
    assert scenes(address)["c001"]["described_by"] == "you"
    assert activities(folder)[-1].command == "notes set c001 -- <text>"
    sent(address, folder, "describe", clip="c001", text=" ")
    assert scenes(address)["c001"]["description"] is None


def test_taking_back_a_description_brings_claudes_words_back(
    address, folder, monkeypatch
):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    set_note(folder, "c001", "A yellow cloth.")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    for text in ("The balloon.", "The hot air balloon.", ""):
        sent(address, folder, "describe", clip="c001", text=text)
    found = scenes(address)["c001"]
    assert (found["description"], found["described_by"]) == (
        "A yellow cloth.",
        "claude",
    )


def test_the_page_adds_a_tag_and_takes_it_off(address, folder):
    sent(address, folder, "tag", clip="c001", tag="Red car", on=True)
    assert "red car" in scenes(address)["c001"]["tags"]
    sent(address, folder, "tag", clip="c001", tag="red car", on=False)
    assert "red car" not in scenes(address)["c001"]["tags"]


def test_the_page_talks_to_claude_and_asks_for_a_draft(address, empty, claude):
    sent(address, empty, "talk", text="hello")
    until(lambda: not got(address, "/api/talk")["working"])
    lines = got(address, "/api/talk")["lines"]
    assert [line["text"] for line in lines] == ["hello", "Heard hello"]
    sent(address, empty, "draft/make")
    until(lambda: not got(address, "/api/talk")["working"])
    assert got(address, "/api/talk")["lines"][2]["text"] == "Make the next draft."
    asked = claude()[-1]
    assert asked["text"] == "Make the next draft."
    assert any("pmag picks list" in each for each in asked["args"])
    sent(address, empty, "talk/stop")
    logged = [line.command for line in activities(empty)]
    assert logged == [
        "Sent Claude a message",
        "Asked for the next draft",
        "Stopped Claude",
    ]


SERVING = """
from pocketmagpie import server
listener = server.listen(0)
print(server.address(listener), flush=True)
server.create(listener, "key").run(sockets=[listener])
"""


def alive(pid):
    command = ["ps", "-o", "stat=", "-p", str(pid)]
    state = subprocess.run(command, capture_output=True, check=False)
    return state.stdout.strip()[:1] not in (b"", b"Z")


@pytest.mark.parametrize(
    ("number", "message"), [(signal.SIGHUP, "slow"), (signal.SIGTERM, "stubborn")]
)
def test_ending_the_app_stops_claude_in_time(empty, claude, number, message):
    app = subprocess.Popen([sys.executable, "-c", SERVING], stdout=subprocess.PIPE)
    try:
        address = app.stdout.readline().decode().strip()
        sent(address, empty, "talk", text=message)
        until(claude)
        app.send_signal(number)
        app.wait(5)
        assert not alive(claude()[0]["pid"])
    finally:
        app.kill()
        app.wait()
        app.stdout.close()
        claude.go()


def test_opening_another_folder_stops_claude(address, empty, claude, tmp_path):
    sent(address, empty, "talk", text="slow")
    until(claude)
    (tmp_path / "Other").mkdir()
    assert post(address, "folder/open", path=str(tmp_path / "Other"))[0] == 200
    assert got(address, "/api/talk") == {
        "lines": [],
        "working": False,
        "in_terminal": False,
        "terminal_listens": False,
    }


def test_a_request_the_engine_has_no_words_for_shows_its_command_apart(address, empty):
    with pytest.raises(NeedsApproval):
        check_approval(empty, command="things do", revision=0, inputs="boom")
    [asked] = got(address, "/api/status")["requests"]
    assert asked["words"] == "Claude asks to do something that needs your yes"
    assert asked["command"] == "pmag things do boom"


def test_status_says_how_much_room_is_left_only_when_it_is_short(
    address, empty, monkeypatch
):
    def disk(free):
        monkeypatch.setattr(
            server.shutil, "disk_usage", lambda path: SimpleNamespace(free=free)
        )

    disk(10_000_000_000)
    assert got(address, "/api/status")["low_storage"] is None
    cached = empty.state / "cache/old.bin"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"12345")
    disk(9_000_000_000)
    short = got(address, "/api/status")["low_storage"]
    assert short == {"free": 9_000_000_000, "can_free": 5}


def test_an_error_for_the_page_names_no_command(address, folder):
    status, answer = post(
        address, "tag", folder=str(folder.root), clip="c001", tag="x", on=False
    )
    assert status == 400
    assert answer["error"] == "c001 doesn't have all of these tags."


def test_the_page_answers_a_request(address, empty, monkeypatch):
    def check():
        return check_approval(empty, command="sounds get", revision=0, inputs="boom")

    with pytest.raises(NeedsApproval):
        check()
    [asked] = got(address, "/api/status")["requests"]
    assert asked["words"] == "Claude wants to download the sound boom."
    sent(address, empty, "approve", id=asked["id"], yes=True)
    assert [each.state for each in approvals(empty)] == ["approved"]
    assert got(address, "/api/status")["requests"] == []


def test_the_page_removes_a_comment_and_claude_can_not(address, folder, monkeypatch):
    monkeypatch.setattr("pocketmagpie.comments._watched", lambda *args: FakeCut)
    made = add_comment(folder, "Too long", 1)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    with pytest.raises(AssertionError, match="Only the user"):
        pmag("comments", "--remove", made.id)
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    sent(address, folder, "comment/remove", id=made.id)
    assert comments(folder) == []
    assert add_comment(folder, "Too short", 1).id == made.id + 1


class FakeClip:
    length = 5.0


class FakeCut:
    clips = (FakeClip,)
    alternative, revision = "a", 1


def test_drafts_are_numbered_by_cut_and_say_what_changed(folder, monkeypatch):
    monkeypatch.setattr("pocketmagpie.comments._watched", lambda *args: FakeCut)
    made = add_comment(folder, "Too long", 1)
    monkeypatch.setattr(
        "pocketmagpie.comments.load_revision",
        lambda folder: type("Head", (), {"alternative": "a", "revision": 3}),
    )
    finish_comment(folder, made.id, "Shorter now.")

    def draft(revision, day):
        return Made(
            name=f"{revision}.mp4",
            format="wide",
            revision=revision,
            alternative="a",
            final=False,
            at=datetime(2026, 1, day, tzinfo=UTC),
            current=False,
        )

    numbers = cards.draft_numbers(folder, [draft(4, 3), draft(1, 1), draft(1, 2)])
    assert numbers == {("a", 1): 1, ("a", 4): 2}
    found = comments(folder)
    assert cards.draft_changes(numbers, ("a", 4), found, set()) == "Shorter now."
    assert cards.draft_changes(numbers, ("a", 1), found, set()) is None


def test_prepare_scans_and_makes_the_playable_copies(address, empty):
    shutil.copy(SYNTHETIC / "landscape.mp4", empty.root)
    assert sent(address, empty, "prepare")["made"] == 1
    assert scenes(address)["c001"]["proxy"] is True
    assert [line.command for line in activities(empty)] == ["scan", "proxies"]
    assert sent(address, empty, "prepare")["made"] == 0
    assert sent(address, empty, "clean")["freed"]["proxies"] > 0
    assert scenes(address)["c001"]["proxy"] is False


def test_finding_scenes_makes_a_tile_for_each_scene_of_a_clip(
    address, empty, monkeypatch
):
    colours = [f"color={colour}:s=320x180:r=10:d=8" for colour in ("red", "blue")]
    inputs = [word for colour in colours for word in ("-f", "lavfi", "-i", colour)]
    ffmpeg(*inputs, "-filter_complex", "concat=n=2", empty.root / "two.mp4")
    sent(address, empty, "prepare")
    add_moment(empty, "c001", 11, 12, "car", "", "A car passes.")

    with monkeypatch.context() as patch:
        patch.setattr(scenes_of_clips, "_measure", lambda *_: pytest.fail("measured"))
        [card] = scenes(address).values()
    assert (card["split"], len(card["scenes"])) == (False, 1)
    assert got(address, "/api/status")["project"]["scenes"] == {
        "waiting": 1,
        "working": False,
    }

    assert sent(address, empty, "scenes/find") == {"failed": 0}
    [card] = scenes(address).values()
    assert card["split"] is True
    first, second = card["scenes"]
    assert (first["start"], first["end"], second["end"]) == (0, 8, 16)
    assert (first["name"], first["moments"], first["ticked"]) == ("two.mp4", [], False)
    assert (second["name"], second["ticked"]) == ("A car passes", True)
    assert got(address, "/api/status")["project"]["scenes"]["waiting"] == 0

    pmag("picks", "tick", "c001")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("picks", "untick", "c001", "--asked")
    assert got(address, "/api/scenes")["waiting"] == 2


def test_a_reference_is_added_under_a_free_name_and_shown_as_frames(
    address, empty, monkeypatch
):
    chosen = SYNTHETIC / "landscape.mp4"
    monkeypatch.setattr(server, "choose_file", lambda prompt, types: None)
    assert sent(address, empty, "inspo/add") == {"added": False}
    monkeypatch.setattr(server, "choose_file", lambda prompt, types: chosen)
    sent(address, empty, "inspo/add")
    sent(address, empty, "inspo/add")
    references = got(address, "/api/project")["references"]
    assert [each["name"] for each in references] == ["landscape", "landscape_2"]
    assert references[0]["fps"] == 30
    assert references[0]["film"] == {
        "across": 10,
        "down": 6,
        "width": 160,
        "height": 90,
    }
    for number, filled in ((0, True), (1, False)):
        status, headers, body = ask(address, f"/film/landscape/{number}?kind=inspo")
        assert (status, headers["content-type"]) == (200, "image/jpeg")
        sheet = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
        assert sheet.shape == (540, 1600, 3)
        assert (sheet[-90:, -160:].mean() > 20) == filled
    assert ask(address, "/film/landscape/2?kind=inspo")[0] == 404
    assert ask(address, "/film/nothing/0?kind=inspo")[0] == 404
    assert ask(address, "/film/landscape/0")[0] == 404
    assert ask(address, "/poster/landscape?kind=inspo")[0] == 200
    set_brief(empty, {"reference": "landscape", "follow": Follow.exactly})
    sent(address, empty, "inspo/add")
    saved = brief(empty)
    assert (saved.reference, saved.follow, saved.waiting) == ("landscape_3", None, {})
    set_brief(empty, {"one_pass": True, "follow": Follow.feel})
    sent(address, empty, "inspo/add")
    saved = brief(empty)
    assert (saved.reference, saved.follow) == ("landscape_4", None)
    assert saved.waiting == {"inspo": "landscape_3"}
    assert list((empty.state / "cache/film").glob("*.jpg"))


def test_a_made_video_has_a_poster_frames_and_a_draft_number(address, empty):
    made = empty.output / "trip-reels_vertical-r1-draft-0123abcd.mp4"
    made.parent.mkdir(parents=True)
    shutil.copy(SYNTHETIC / "landscape.mp4", made)
    head = Head(alternative="a", revision=1)
    clip = Clip(slot=1, shot="s1", file="a", **{"in": 0}, out=2, why="Seen it.")
    Revision(
        **head.model_dump(),
        parent=None,
        command="build",
        settings=ProjectSettings(),
        clips=[clip],
    ).save(empty.artifacts / "edits/a/r0001.json")
    head.save(empty.artifacts / "edits/head.json")
    assert ask(address, f"/poster/{made.name}")[0] == 200
    assert ask(address, f"/film/{made.name}/1")[0] == 200
    review = got(address, "/api/review")
    [draft] = review["drafts"]
    assert (draft["number"], draft["changed"], draft["open_notes"]) == (1, None, 0)
    timeline = review["timeline"]
    assert (timeline["fps"], timeline["frames"]) == (30, 60)
    assert timeline["film"]["across"] == 10
    assert timeline["clips"][0]["why"] == "Seen it."


def test_the_page_takes_a_song_from_a_file_or_an_inspo(address, empty, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    monkeypatch.setattr(server, "choose_file", lambda prompt, types: None)
    assert sent(address, empty, "song/add") == {"added": False}
    assert got(address, "/api/project")["song"] is None
    clicks = SYNTHETIC / "clicks.flac"
    monkeypatch.setattr(server, "choose_file", lambda prompt, types: clicks)
    sent(address, empty, "song/add")
    assert got(address, "/api/project")["song"]["kept"] == "clicks"
    assert got(address, "/api/wishes")["song"] == "clicks"
    pmag("songs", "describe", "clicks", "--title", "Night drive")
    assert got(address, "/api/wishes")["song"] == "Night drive"
    assert brief(empty).waiting == {}
    set_brief(empty, {"one_pass": True, "reference": "landscape"})
    sent(address, empty, "song/add")
    saved = brief(empty)
    assert (saved.waiting, saved.reference) == ({}, "landscape")
    monkeypatch.setattr(
        server, "choose_file", lambda prompt, types: SYNTHETIC / "landscape.mp4"
    )
    assert sent(address, empty, "inspo/add") == {"added": True}
    read_early = brief(empty).at
    added = sent(address, empty, "song/from-inspo", name="landscape")
    assert added == {"added": True}
    assert got(address, "/api/project")["song"]["from_reference"] == "landscape"
    assert brief(empty).waiting == {"inspo": None, "song": "clicks"}
    assert brief(empty).at != read_early
    read = brief(empty).at.isoformat()
    pmag("brief", "done", "inspo", "--read", read)
    assert got(address, "/api/scenes")["idea_changed"]
    pmag("brief", "done", "song", "--read", read)
    assert brief(empty).waiting == {}


def test_show_clips_opens_the_folder(address, empty, monkeypatch):
    opened = []
    monkeypatch.setattr(server, "open_in_finder", opened.append)
    sent(address, empty, "clips/show")
    assert opened == [empty.root]


def test_going_back_to_a_draft_is_an_edit_restore(address, empty, monkeypatch):
    asked = []
    monkeypatch.setattr(server.edit, "restore", lambda *args: asked.append(args))
    sent(address, empty, "draft/restore", alternative="b", revision=4)
    assert asked == [(empty, 4, "b")]
    assert activities(empty)[-1].command == "edit restore 4 --alternative b"


def test_my_style_has_a_description_and_guesses_to_answer(address, empty):
    pmag("taste", "about", "Short and bright.")
    ask_ = ["--kind", "like", "--topic", "shots"]
    pmag("taste", "unsure", "add", "More animals", "--question", "Animals?", *ask_)
    pmag("taste", "unsure", "add", "Slow endings", "--question", "Slow?", *ask_)
    found = got(address, "/api/taste")
    assert found["about"] == "Short and bright."
    first, second = found["unsure"]
    status, answer = post(address, "taste/answer", id=first["id"], yes=True)
    assert status == 200 and answer["note"] == "t1"
    status, answer = post(address, "taste/answer", id=second["id"], yes=False)
    assert status == 200 and answer["note"] is None
    found = got(address, "/api/taste")
    assert [each["text"] for each in found["taste"]] == ["More animals"]
    assert found["unsure"] == []
    listed = pmag("taste", "unsure", "list")
    assert listed == {"unsure": [], "said_no_to": ["slow endings"]}
    for text in ("slow endings", "More animals"):
        with pytest.raises(AssertionError):
            pmag("taste", "unsure", "add", text, "--question", "Again?", *ask_)


def a_draft(folder, revision, why):
    head = Head(alternative="a", revision=revision)
    clip = Clip(slot=1, shot="s1", file="a", **{"in": 0}, out=2, why=why)
    cut = Revision(
        **head.model_dump(),
        parent=None,
        command="build",
        settings=ProjectSettings(),
        clips=[clip],
    )
    cut.save(folder.artifacts / f"edits/a/r000{revision}.json")
    head.save(folder.artifacts / "edits/head.json")
    name = f"trip-reels_vertical-r{revision}-draft-0123abc{revision}.mp4"
    made = folder.output / name
    made.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(SYNTHETIC / "landscape.mp4", made)
    return name, cut


def test_an_edit_counts_as_drawn_only_once_all_its_shapes_are(address, folder):
    a_draft(folder, 1, "First")
    with job(folder, render_step(folder, final=False)):
        half_way = got(address, "/api/scenes")["edit"]["drawn"]
    done = got(address, "/api/scenes")["edit"]["drawn"]

    assert (half_way, done) == (False, True)


def test_going_back_makes_the_older_draft_current(address, folder, monkeypatch):
    first, old = a_draft(folder, 1, "")
    second, new = a_draft(folder, 2, "")
    inputs = {old.revision: {"cut": "one"}, new.revision: {"cut": "two"}}
    kept = {Path(first).stem: inputs[1], Path(second).stem: inputs[2]}
    monkeypatch.setattr(
        "pocketmagpie.render.recipe_fingerprints",
        lambda folder, video: kept[video.stem],
    )
    monkeypatch.setattr(
        server.pipeline,
        "current_cut",
        lambda folder: (old, fingerprint(inputs[1])),
    )
    review = got(address, "/api/review")
    current = {each["name"]: each["current"] for each in review["drafts"]}
    assert current == {first: True, second: False}
    assert review["newest"] == first


LIVELY = (
    "quality 0.86, 100% fit for a high-energy part, 1 of 2 shots from this clip",
    (
        "Sharp and steady, and lively like this part of the song. "
        "One of 2 shots from this clip."
    ),
)
POOR = (
    "hero shot, 5 of 5 stars, quality 0.40, 20% fit for a low-energy part, slow motion",
    (
        "A hero shot. 5 of 5 stars. Not the sharpest, and livelier than this part of the "
        "song. In slow motion."
    ),
)
BY_HAND = (BY_HAND_REASON, "You chose this moment.")
SOMEONES_OWN = ("The toast, quality 0.86", "The toast, quality 0.86")


@pytest.mark.parametrize(("why", "shown"), [LIVELY, POOR, SOMEONES_OWN, BY_HAND])
def test_the_reason_for_a_shot_reads_as_plain_words(why, shown):
    assert cards.plain_why(why) == shown


def test_a_review_gives_the_facts_of_the_reference(address, empty, monkeypatch):
    monkeypatch.setattr(server, "choose_file", lambda *a: SYNTHETIC / "landscape.mp4")
    sent(address, empty, "inspo/add")
    review = got(address, "/api/review")
    facts = review["reference_facts"]
    assert (facts["name"], facts["fps"], facts["length"]) == ("landscape", 30, 3)
    assert facts["film"]["across"] == 10


def test_the_project_reads_each_reference_once(address, empty, monkeypatch):
    monkeypatch.setattr(server, "choose_file", lambda *a: SYNTHETIC / "landscape.mp4")
    sent(address, empty, "inspo/add")
    probed = []
    real = reference.read_video
    monkeypatch.setattr(
        reference, "read_video", lambda path: probed.append(path) or real(path)
    )
    assert got(address, "/api/project")["references"][0]["fps"] == 30
    assert len(probed) == 1


def test_a_video_of_one_frame_has_a_poster(address, empty):
    made = empty.output / "trip-reels_vertical-r1-draft-0123abcd.mp4"
    made.parent.mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", "color=red:s=64x36", "-frames:v", "1", made)
    status, headers, body = ask(address, f"/poster/{made.name}")
    assert (status, headers["content-type"]) == (200, "image/jpeg") and body


def test_stop_gives_back_the_messages_that_were_waiting(address, empty, claude):
    sent(address, empty, "talk", text="slow")
    sent(address, empty, "talk", text="next")
    until(claude)
    assert sent(address, empty, "talk/stop") == {"dropped": ["next"]}


@pytest.mark.parametrize(
    ("state", "reason", "shown", "stopped"),
    [
        ("cancelled", "", "", True),
        ("failed", "KeyboardInterrupt:", "", True),
        ("failed", "UserError: Full. Fix: pmag clean", "UserError: Full.", False),
    ],
)
def test_the_page_is_told_which_jobs_the_owner_stopped(state, reason, shown, stopped):
    job = Job(id="a", step="draft", state=state, reason=reason)
    facts = server._page_job(job)
    assert (facts["reason"], facts.get("stopped", False)) == (shown, stopped)


@pytest.mark.parametrize(
    "name", ["picks.json", "notes.json", "moments.json", "comments.json"]
)
def test_a_broken_file_does_not_empty_the_scenes(address, folder, name):
    place = folder.artifacts if name == "comments.json" else folder.state
    place.mkdir(parents=True, exist_ok=True)
    (place / name).write_text("{")
    found = got(address, "/api/scenes")
    assert [each["clip"] for each in found["scenes"]] == ["c001", "c002", "c003"]
    assert name in found["error"] and "pmag" not in found["error"]


def test_songs_used_before_are_listed_played_used_renamed_and_removed(
    address, empty, monkeypatch
):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    assert got(address, "/api/songs/used") == {"songs": []}
    song_id = save_a_used_song(empty)

    [row] = got(address, "/api/songs/used")["songs"]
    assert (row["id"], row["title"], row["in_project"]) == (song_id, "clicks", True)
    status, headers, sound = ask(address, f"/used-song/{song_id}")
    assert (status, headers["content-type"], sound[:4]) == (200, "audio/flac", b"fLaC")
    assert ask(address, "/used-song/0123456789abcdef")[0] == 404
    assert sent(address, empty, "song/used", id=song_id) == {"added": True}
    assert activities(empty)[-1].command == f"song --used {song_id}"
    status, answer = post(address, "songs/used/rename", id=song_id, name="Road trip")
    assert (status, answer) == (200, {})

    shutil.rmtree(empty.root)

    [row] = got(address, "/api/songs/used")["songs"]
    assert (row["title"], row["in_project"]) == ("Road trip", False)
    assert post(address, "songs/used/remove", id=song_id) == (200, {})
    assert got(address, "/api/songs/used") == {"songs": []}
    assert ask(address, f"/used-song/{song_id}")[0] == 404
