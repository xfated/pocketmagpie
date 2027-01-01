import fcntl
import json
import threading

import pytest
from helpers import add_question_of
from test_page_server import got
from test_server import address, ask, post
from test_talk import claude, until

from pocketmagpie import questions, server, talk
from pocketmagpie.notes import brief, set_brief
from pocketmagpie.state import Director, UserError, activities, open_folder

__all__ = ["address", "claude"]


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


COLOURS = {"ask": "Which colours?", "options": [{"label": "Warm"}, {"label": "Cool"}]}


def listed(address):
    status, _, body = ask(address, "/api/questions")
    assert status == 200, body
    return json.loads(body)


def post_answer(address, folder, key=None, words=None):
    return post(
        address,
        "question/answer",
        folder=str(folder.root),
        id=1,
        key=key or questions.question(folder, 1).media.folder,
        picked=[1],
        words=words,
    )


def answer(address, folder, words=None):
    status, found = post_answer(address, folder, words=words)
    assert status == 200, found
    return found


def test_only_the_saved_files_of_a_question_are_served(address, folder):
    media = add_question_of(folder, COLOURS, ["1.jpg"]).media
    questions.media_path(folder, media, "2.jpg").write_bytes(b"not named")
    [card] = listed(address)["open"]
    assert card["key"] == media.folder
    place = f"/question/{media.folder}"
    assert card["show"][0]["src"] == f"{place}/1.jpg"
    assert ask(address, f"{place}/1.jpg")[2] == b"picture"
    for path in (f"{place}/2.jpg", "/question/1/1.jpg", f"{place}/..%2F1.jpg"):
        assert ask(address, path)[0] == 404
    questions.media_path(folder, media, "1.jpg").unlink()
    [card] = listed(address)["open"]
    assert card["show"][0]["src"] is None
    assert ask(address, f"{place}/1.jpg")[0] == 404


def test_a_waiting_claude_is_told_nothing_more(address, folder, claude):
    add_question_of(folder, COLOURS)
    with questions.locked(questions.wait_lock(folder, 1)):
        assert answer(address, folder) == {"claude": "waiting"}
    assert not claude()
    assert activities(folder)[-1].command == "questions answer 1 --pick 1"


def test_a_claude_that_is_not_waiting_is_told(address, folder, claude):
    add_question_of(folder, COLOURS)
    assert answer(address, folder, words="warmer") == {"claude": "told"}
    [card] = listed(address)["answered"]
    assert (card["answer"]["picked"], card["answer"]["words"]) == ([1], "warmer")


def test_stop_gives_their_messages_back_and_not_the_words_for_claude(
    address, folder, claude
):
    add_question_of(folder, COLOURS)
    for text in ("slow", "and this"):
        status, _ = post(address, "talk", folder=str(folder.root), text=text)
        assert status == 200
    assert answer(address, folder) == {"claude": "told"}
    status, found = post(address, "talk/stop", folder=str(folder.root))
    assert (status, found) == (200, {"dropped": ["and this"]})
    post(address, "talk", folder=str(folder.root), text="more sea")
    note = server.ANSWERED_MESSAGE.format(1)
    until(lambda: f"more sea\n\n{note}" in [each["text"] for each in claude()])
    lines = talk.conversation(folder).lines
    assert [each.text for each in lines if each.from_ == "you"] == ["slow", "more sea"]


def test_an_answer_still_in_the_queue_reaches_claude_once(address, folder, claude):
    add_question_of(folder, COLOURS)
    for text in ("slow", "and this"):
        post(address, "talk", folder=str(folder.root), text=text)
    assert answer(address, folder) == {"claude": "told"}
    claude.go()
    until(lambda: not json.loads(ask(address, "/api/talk")[2])["working"])
    told = [each["text"] for each in claude()]
    assert told == ["slow", "and this", server.ANSWERED_MESSAGE.format(1)]


def test_an_answer_is_saved_when_claude_can_not_be_told(address, folder, monkeypatch):
    def busy(self, folder, text):
        raise UserError(talk.BUSY_IN_A_TERMINAL)

    monkeypatch.setattr(talk.Talk, "send", busy)
    add_question_of(folder, COLOURS)
    found = answer(address, folder)
    assert found["claude"] == "later"
    assert "saved" in found["why"]
    assert questions.question(folder, 1).state == "answered"


def test_an_answer_for_another_projects_question_is_refused(address, folder):
    add_question_of(folder, COLOURS)
    status, found = post_answer(address, folder, key="000000000000")
    assert status == 400
    assert "Fix:" in found["error"]
    assert questions.question(folder, 1).state == "open"


def test_the_page_learns_that_claude_has_the_answer_or_why_not(
    address, folder, claude, monkeypatch
):
    monkeypatch.setattr(talk.Talk, "send", lambda *args: None)
    add_question_of(folder, COLOURS)
    answer(address, folder)
    [card] = listed(address)["answered"]
    assert (card["read"], card["problem"]) == (False, server.NOT_READ)
    idle = {"working": False, "terminal_listens": False, "lines": []}
    for has_it in ("working", "terminal_listens"):
        with monkeypatch.context() as patched:
            patched.setattr(
                talk.Talk, "state", lambda *args, on=has_it: idle | {on: True}
            )
            assert listed(address)["answered"][0]["problem"] is None
    talk._add(folder, talk._line("you", server.ANSWERED_MESSAGE.format(1)))
    talk._add(folder, talk._line("claude", "One moment."))
    talk._add(folder, talk._line("pmag", talk.ENDED_EARLY))
    [card] = listed(address)["answered"]
    assert card["problem"] == talk.ENDED_EARLY


def test_the_chat_shows_their_answer_in_place_of_the_words_for_claude(address, folder):
    add_question_of(folder, COLOURS | {"several": True})
    told = server.ANSWERED_MESSAGE.format(1)
    talk._add(folder, talk._line("you", told))

    def said():
        return [
            line["text"] for line in json.loads(ask(address, "/api/talk")[2])["lines"]
        ]

    assert said() == [told]
    questions.answer_question(folder, 1, [1, 2], "and gold")
    assert said() == ["Warm, Cool · and gold"]
    assert talk.conversation(folder).lines[0].text == told


def test_a_waiter_that_just_left_is_not_told_twice(
    address, folder, claude, monkeypatch
):
    add_question_of(folder, COLOURS)
    waiter = questions.locked(
        questions.wait_lock(folder, 1), kind=fcntl.LOCK_SH, patience=0
    )
    waiter.__enter__()
    save = server.answer_question

    def mark_read_once_printed():
        with questions.changed_questions(folder) as kept:
            kept[0].read = True

    def seen_by_the_waiter(*args):
        answered = save(*args)
        waiter.__exit__(None, None, None)
        threading.Timer(0.2, mark_read_once_printed).start()
        return answered

    monkeypatch.setattr(server, "answer_question", seen_by_the_waiter)
    assert answer(address, folder) == {"claude": "waiting"}
    assert not claude()


ROAD = {"label": "Road", "detail": "They lose it."}
SEA = {"label": "Sea", "detail": "They find it."}


@pytest.fixture
def heard(monkeypatch):
    messages = []
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    monkeypatch.setattr(
        server._talk, "send", lambda folder, text: messages.append(text)
    )
    return messages


def test_claude_hears_of_a_story_once_and_only_when_it_needs_to(address, folder, heard):
    set_brief(folder, {"director": Director.movie})
    add_question_of(folder, {"story": True, "options": [ROAD, SEA]})

    def say(*picked, words=None, id_=1):
        key = questions.question(folder, id_).media.folder
        named = {"folder": str(folder.root), "id": id_, "key": key}
        answered = post(
            address, "question/answer", **named, picked=list(picked), words=words
        )
        return answered[1]["claude"], len(heard)

    def not_got():
        return got(address, "/api/wishes")["story"]["problem"]

    def wanted():
        return got(address, "/api/wishes")["story"]["wanted"]

    def tell():
        talk._add(folder, talk._line("you", server.ANSWERED_MESSAGE.format(1)))
        assert not wanted()

    assert say(1) == ("told", 1)
    tell()
    assert not_got() == server.NOT_READ
    assert say(1) == ("saved", 1)
    talk._add(folder, talk._line("you", talk.NEXT_DRAFT_MESSAGE))
    assert not_got() is None
    assert wanted()
    talk._add(folder, talk._line("you", "Slower, please."))
    assert wanted()
    assert say(2) == ("told", 2)
    (folder.artifacts / "edits").mkdir(parents=True)
    (folder.artifacts / "edits/head.json").write_text("{}")
    assert say(1) == ("saved", 2)
    assert not_got() is None
    tell()
    assert not_got() == server.NOT_READ
    with questions.changed_questions(folder) as kept:
        kept[0].read = True
    assert not_got() is None
    assert say(words="about the sea") == ("told", 3)
    assert say(words="about the sea") == ("saved", 3)
    talk._add(folder, talk._line("you", talk.NEXT_DRAFT_MESSAGE))
    add_question_of(folder, COLOURS)
    assert wanted()
    talk._add(folder, talk._line("pmag", "Claude stopped."))
    assert not wanted()
    talk._add(folder, talk._line("you", talk.NEXT_DRAFT_MESSAGE))
    assert wanted()
    add_question_of(folder, {"story": True, "options": [ROAD, SEA]})
    assert not wanted()
    assert say(1, id_=3) == ("told", 4)


def test_another_story_is_asked_for_and_the_old_one_kept_until_claude_has_it(
    address, folder, heard, monkeypatch
):
    set_brief(folder, {"director": Director.movie, "story": "Road. They lose it."})

    def change(**more):
        named = {"folder": str(folder.root), "words": "more\nfood"} | more
        return post(address, "story/change", **named)

    assert "Another video was opened" in change(workflow="other")[1]["error"]

    def busy(folder, text):
        raise UserError(talk.BUSY_IN_A_TERMINAL)

    with monkeypatch.context() as patched:
        patched.setattr(server._talk, "send", busy)
        assert change()[0] == 400
    assert brief(folder).story == "Road. They lose it."
    assert change() == (200, {})
    assert heard == [server.ANOTHER_STORY_MESSAGE.format("more food")]
    assert "food" not in (folder.state / "activity.jsonl").read_text()
    assert brief(folder).story == ""
    assert change() == (200, {})
    add_question_of(folder, {"story": True, "options": [ROAD]})
    assert "changed meanwhile" in change()[1]["error"]


def test_stories_are_left_to_your_idea(address, folder, heard):
    set_brief(folder, {"director": Director.movie})
    add_question_of(folder, COLOURS)
    add_question_of(folder, {"story": True, "options": [ROAD, SEA]})

    def shown():
        found = listed(address)
        ids = [[card["id"] for card in found[part]] for part in ("open", "answered")]
        return *ids, (found["story"] or {}).get("step") == "pick"

    assert shown() == ([1], [], True)
    set_brief(folder, {"director": Director.ad})
    assert shown() == ([1], [], False)
    set_brief(folder, {"director": Director.movie})
    questions.answer_question(folder, 2, [1], None)
    assert shown() == ([1], [], False)
