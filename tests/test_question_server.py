import fcntl
import json
import threading

import pytest
from helpers import add_question_of
from test_server import address, ask, post
from test_talk import claude, until

from pocketmagpie import questions, server, talk
from pocketmagpie.state import UserError, activities, open_folder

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
        with questions._changed(folder) as kept:
            kept[0].read = True

    def seen_by_the_waiter(*args):
        save(*args)
        waiter.__exit__(None, None, None)
        threading.Timer(0.2, mark_read_once_printed).start()

    monkeypatch.setattr(server, "answer_question", seen_by_the_waiter)
    assert answer(address, folder) == {"claude": "waiting"}
    assert not claude()
