import pytest
from helpers import add_question_of, pmag

from pocketmagpie import stories
from pocketmagpie.notes import set_brief
from pocketmagpie.questions import (
    answer_question,
    changed_questions,
    question,
    questions,
)
from pocketmagpie.state import Director, open_folder

ROAD = {"label": "The long way home", "detail": "Two friends lose the road."}
SEA = {"label": "The sea!", "detail": "A child runs ahead."}
ROAD_PARAGRAPH = "The long way home. Two friends lose the road."
SEA_PARAGRAPH = "The sea! A child runs ahead."


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    set_brief(folder, {"director": Director.movie})
    return folder


def offer(folder, *options):
    return add_question_of(folder, {"story": True, "options": list(options)})


def brief_set(*args):
    pmag("brief", "set", *args)


def test_a_story_from_the_chat_shows_whole_and_makes_no_question_file(folder):
    brief_set("--story", ROAD_PARAGRAPH)
    found = stories.shown_story(folder)
    assert (found.step, found.agreed.title, found.agreed.text) == (
        "agreed",
        None,
        ROAD_PARAGRAPH,
    )
    assert not (folder.artifacts / "questions.json").exists()


@pytest.mark.parametrize(
    ("change", "state"),
    [
        (("--director", "ad"), "withdrawn"),
        (("--director", "movie"), "open"),
    ],
)
def test_the_brief_takes_back_an_offer_that_no_longer_holds(folder, change, state):
    offer(folder, ROAD, SEA)
    brief_set(*change)
    assert question(folder, 1).state == state


def test_stories_of_an_earlier_video_never_come_back(folder):
    offer(folder, ROAD)
    answer_question(folder, 1, [], "the sea")
    offer(folder, SEA)
    answer_question(folder, 2, [1], None)
    brief_set("--story", "")
    assert stories.shown_story(folder).step == "none"
    assert [each.state for each in questions(folder)] == ["answered", "withdrawn"]
    offer(folder, ROAD)
    assert stories.shown_story(folder).own_words is None
    answer_question(folder, 3, [], "the river")
    brief_set("--story", "")
    offer(folder, SEA)
    assert stories.shown_story(folder).own_words is None


def test_the_story_is_shown_step_by_step(folder):
    assert stories.shown_story(folder).step == "none"
    made = add_question_of(
        folder, {"story": True, "detail": "I like the first.", "options": [ROAD, SEA]}
    )
    found = stories.shown_story(folder)
    assert (found.step, found.id, found.key) == ("pick", 1, made.media.folder)
    assert found.detail == "I like the first."
    assert [each.model_dump() for each in found.proposals] == [
        {"number": 1, "title": ROAD["label"], "text": ROAD["detail"]},
        {"number": 2, "title": SEA["label"], "text": SEA["detail"]},
    ]
    answer_question(folder, 1, [], "about the food")
    found = stories.shown_story(folder)
    assert (found.step, found.own_words, found.read) == (
        "sent",
        "about the food",
        False,
    )
    with changed_questions(folder) as kept:
        kept[0].read = True
    assert stories.shown_story(folder).read
    offer(folder, ROAD, SEA)
    found = stories.shown_story(folder)
    assert (found.step, found.own_words) == ("pick", "about the food")
    answer_question(folder, 2, [], "about the sea")
    assert stories.shown_story(folder).own_words == "about the sea"
    brief_set("--story", SEA_PARAGRAPH)
    assert question(folder, 2).answer.picked == [2]
    found = stories.shown_story(folder)
    assert (found.step, found.agreed.title, found.agreed.text) == (
        "agreed",
        SEA["label"],
        SEA["detail"],
    )
    set_brief(folder, {"director": Director.ad})
    assert stories.shown_story(folder) is None
