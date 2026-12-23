import json

import pytest
from test_server import address, ask, browser, chrome, post
from test_talk import claude

from pocketmagpie import questions, talk
from pocketmagpie.state import UserError, activities, open_folder

__all__ = ["address", "browser", "chrome", "claude"]


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def asked(folder, tmp_path, question, pictures=()):
    made = tmp_path / "made"
    made.mkdir()
    for name in pictures:
        (made / name).write_bytes(b"picture")
    media = questions.QuestionMedia(
        show=[questions.Media(kind="picture", file=name) for name in pictures]
    )
    questions.media_folder(folder).mkdir(parents=True, exist_ok=True)
    draft = questions.QuestionDraft.model_validate(question)
    return questions.add_question(folder, draft, media, made)


COLOURS = {"ask": "Which colours?", "options": [{"label": "Warm"}, {"label": "Cool"}]}


def listed(address):
    status, _, body = ask(address, "/api/questions")
    assert status == 200, body
    return json.loads(body)


def answer(address, folder, id_=1, picked=(1,), words=None):
    status, found = post(
        address,
        "question/answer",
        folder=str(folder.root),
        id=id_,
        picked=list(picked),
        words=words,
    )
    assert status == 200, found
    return found


def test_only_the_saved_files_of_a_question_are_served(address, folder, tmp_path):
    asked(folder, tmp_path, COLOURS, ["1.jpg"])
    (questions.media_folder(folder) / "1/2.jpg").write_bytes(b"not named")
    [card] = listed(address)["open"]
    assert card["show"][0]["src"] == "/question/1/1.jpg"
    assert ask(address, "/question/1/1.jpg")[2] == b"picture"
    for path in ("/question/1/2.jpg", "/question/2/1.jpg", "/question/1/..%2F1.jpg"):
        assert ask(address, path)[0] == 404
    (questions.media_folder(folder) / "1/1.jpg").unlink()
    [card] = listed(address)["open"]
    assert card["show"][0]["src"] is None
    assert ask(address, "/question/1/1.jpg")[0] == 404


def test_a_waiting_claude_is_told_nothing_more(address, folder, tmp_path, claude):
    asked(folder, tmp_path, COLOURS)
    with questions.locked(questions.wait_lock(folder, 1)):
        assert answer(address, folder) == {"claude": "waiting"}
    assert not claude()
    assert activities(folder)[-1].command == "questions answer 1 --pick 1"


def test_a_claude_that_is_not_waiting_is_told(address, folder, tmp_path, claude):
    asked(folder, tmp_path, COLOURS)
    assert answer(address, folder, words="warmer") == {"claude": "told"}
    [card] = listed(address)["answered"]
    assert (card["answer"]["picked"], card["answer"]["words"]) == ([1], "warmer")


def test_an_answer_is_saved_when_claude_can_not_be_told(
    address, folder, tmp_path, monkeypatch
):
    def busy(self, folder, text):
        raise UserError(talk.BUSY_IN_A_TERMINAL)

    monkeypatch.setattr(talk.Talk, "send", busy)
    asked(folder, tmp_path, COLOURS)
    found = answer(address, folder)
    assert found["claude"] == "later"
    assert "saved" in found["why"]
    assert questions.question(folder, 1).state == "answered"


def test_the_page_sends_a_pick_and_words_alone_and_keeps_what_is_typed(
    address, chrome, folder, tmp_path, claude
):
    page, errors = chrome
    asked(folder, tmp_path, COLOURS)
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#ask")
    box = page.get_by_placeholder("Type your own answer")
    box.fill("green")
    page.wait_for_timeout(300)
    assert box.input_value() == "green"
    box.fill("")
    page.get_by_text("Cool").click()
    page.get_by_role("button", name="Send answer").click()
    page.get_by_text("Saved.").wait_for()
    assert questions.question(folder, 1).answer.picked == [2]

    asked(folder, tmp_path, COLOURS)
    page.get_by_placeholder("Type your own answer").fill("Something greener")
    page.get_by_role("button", name="Send answer").click()
    page.get_by_text("Saved.").nth(1).wait_for()
    assert questions.question(folder, 2).answer.words == "Something greener"
    assert not errors
