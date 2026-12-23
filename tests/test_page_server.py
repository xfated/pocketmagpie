import json
import shutil
from datetime import UTC, datetime

import cv2
import numpy as np
import pytest
from helpers import pmag
from test_moments import make_folder
from test_server import SYNTHETIC, address, ask, post
from test_talk import claude, until

from pocketmagpie import cards, server
from pocketmagpie.assemble import Clip, Head, Revision
from pocketmagpie.comments import add_comment, comments, finish_comment
from pocketmagpie.machines import NeedsApproval, approvals, check_approval
from pocketmagpie.moments import add_moment
from pocketmagpie.notes import set_note
from pocketmagpie.project import ProjectSettings
from pocketmagpie.render import Made
from pocketmagpie.state import activities, open_folder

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
    assert (second["ticked"], second["good"], second["tags"]) == (True, True, ["car"])
    assert (third["name"], third["by"], third["changed"]) == ("c003", "claude", "added")
    assert (third["why"], third["day"]) == ("the view", None)
    facts = {name: value for name, value in found.items() if name != "scenes"}
    assert facts == {
        "waiting": 1,
        "added": 0,
        "taken_out": 0,
        "open_notes": 0,
        "next_draft": 1,
        "has_cut": False,
    }


def test_the_page_ticks_marks_and_undoes(address, folder, monkeypatch):
    sent(address, folder, "picks", clips=["c001", "c002"], ticked=True)
    sent(address, folder, "picks", clips=["c001"], ticked=True, part=[1, 2.5])
    sent(address, folder, "picks/good", clip="c003", good=True)
    found = scenes(address)
    assert [each["ticked"] for each in found.values()] == [True, True, True]
    assert (found["c001"]["part"], found["c001"]["by"]) == ([1, 2.5], "you")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("picks", "untick", "c002", "--asked")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    sent(address, folder, "picks/undo")
    assert scenes(address)["c002"]["ticked"]
    sent(address, folder, "picks/seen")
    assert activities(folder)[-1].command == "picks seen"


def test_the_page_corrects_a_description_and_takes_the_correction_back(address, folder):
    sent(address, folder, "describe", clip="c001", text="The balloon.")
    assert scenes(address)["c001"]["described_by"] == "you"
    assert activities(folder)[-1].command == "notes set c001 -- '<text>'".replace(
        "'<text>'", "<text>"
    )
    sent(address, folder, "describe", clip="c001", text=" ")
    assert scenes(address)["c001"]["description"] is None


def test_without_the_tags_module_a_tag_can_not_be_changed(address, folder, monkeypatch):
    monkeypatch.setattr(cards, "_tags_module", lambda: None)
    status, answer = post(
        address, "tag", folder=str(folder.root), clip="c001", tag="car", on=True
    )
    assert status == 400 and "can't change tags" in answer["error"]


def test_with_the_tags_module_its_tags_are_shown_and_changed(
    address, folder, monkeypatch
):
    changed = []

    class Tags:
        def tagged_clips(self, folder):
            class Tag:
                tag = "train"

            class Clip:
                clip, tags = "c001", [Tag]

            return [Clip]

        def add_tags(self, folder, tags, clips):
            changed.append((tags, clips))

    monkeypatch.setattr(cards, "_tags_module", Tags)
    assert scenes(address)["c001"]["tags"] == ["train"]
    sent(address, folder, "tag", clip="c001", tag="car", on=True)
    assert changed == [(["car"], ["c001"])]


def test_the_page_talks_to_claude_and_asks_for_a_draft(address, empty, claude):
    sent(address, empty, "talk", text="hello")
    until(lambda: not got(address, "/api/talk")["working"])
    lines = got(address, "/api/talk")["lines"]
    assert [line["text"] for line in lines] == ["hello", "Heard hello"]
    sent(address, empty, "draft/make")
    until(lambda: not got(address, "/api/talk")["working"])
    assert "pmag picks list" in claude()[-1]["text"]
    sent(address, empty, "talk/stop")


def test_opening_another_folder_stops_claude(address, empty, claude, tmp_path):
    sent(address, empty, "talk", text="slow")
    until(claude)
    (tmp_path / "Other").mkdir()
    assert post(address, "folder/open", path=str(tmp_path / "Other"))[0] == 200
    assert got(address, "/api/talk") == {
        "lines": [],
        "working": False,
        "waiting": False,
    }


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
    assert cards.draft_changes(numbers, ("a", 4), found) == "Shorter now."
    assert cards.draft_changes(numbers, ("a", 1), found) is None


def test_prepare_scans_and_makes_the_playable_copies(address, empty):
    shutil.copy(SYNTHETIC / "landscape.mp4", empty.root)
    assert sent(address, empty, "prepare")["made"] == 1
    assert scenes(address)["c001"]["proxy"] is True
    assert [line.command for line in activities(empty)] == ["scan", "proxies"]
    assert sent(address, empty, "prepare")["made"] == 0
    assert sent(address, empty, "clean")["freed"]["proxies"] > 0
    assert scenes(address)["c001"]["proxy"] is False


def test_a_reference_is_added_under_a_free_name_and_shown_as_frames(
    address, empty, monkeypatch
):
    chosen = SYNTHETIC / "landscape.mp4"
    monkeypatch.setattr(server, "choose_file", lambda prompt, types: None)
    assert sent(address, empty, "inspo/add") == {}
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
    assert list((empty.state / "cache/film").glob("*.jpg"))


def test_a_made_video_has_a_poster_frames_and_a_draft_number(address, empty):
    made = empty.state / "renders/trip-reels_vertical-r1-draft-0123abcd.mp4"
    made.parent.mkdir(parents=True)
    shutil.copy(SYNTHETIC / "landscape.mp4", made)
    head = Head(alternative="a", revision=1)
    clip = Clip(slot=1, shot="s1", file="a", **{"in": 0}, out=2, why="")
    Revision(
        **head.model_dump(),
        parent=None,
        command="build",
        settings=ProjectSettings(),
        clips=[clip],
    ).save(empty.state / "project/edits/a/r0001.json")
    head.save(empty.state / "project/edits/head.json")
    assert ask(address, f"/poster/{made.name}")[0] == 200
    assert ask(address, f"/film/{made.name}/1")[0] == 200
    review = got(address, "/api/review")
    [draft] = review["drafts"]
    assert (draft["number"], draft["changed"], draft["open_notes"]) == (1, None, 0)
    timeline = review["timeline"]
    assert (timeline["fps"], timeline["frames"]) == (30, 60)
    assert timeline["film"]["across"] == 10


def test_the_page_takes_a_song_from_a_file_or_an_inspo(address, empty, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    monkeypatch.setattr(server, "choose_file", lambda prompt, types: None)
    assert sent(address, empty, "song/add") == {}
    assert got(address, "/api/project")["song"] is None
    clicks = SYNTHETIC / "clicks.flac"
    monkeypatch.setattr(server, "choose_file", lambda prompt, types: clicks)
    sent(address, empty, "song/add")
    assert got(address, "/api/project")["song"]["kept"] == "clicks"
    monkeypatch.setattr(
        server, "choose_file", lambda prompt, types: SYNTHETIC / "landscape.mp4"
    )
    sent(address, empty, "inspo/add")
    sent(address, empty, "song/from-inspo", name="landscape")
    assert got(address, "/api/project")["song"]["from_reference"] == "landscape"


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
    for text in ("slow endings", "More animals"):
        with pytest.raises(AssertionError):
            pmag("taste", "unsure", "add", text, "--question", "Again?", *ask_)
