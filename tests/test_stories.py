import pytest
from helpers import add_question_of, pmag

from pocketmagpie import stories
from pocketmagpie.notes import set_brief
from pocketmagpie.questions import answer_question, question, questions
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


def set_(*args):
    pmag("brief", "set", *args)


def test_without_a_story_question_no_file_is_made(folder):
    set_("--story", ROAD_PARAGRAPH)
    set_("--director", "ad")
    assert not (folder.artifacts / "questions.json").exists()


@pytest.mark.parametrize(
    ("change", "state"),
    [
        (("--story", ""), "withdrawn"),
        (("--story", "Another. Text from the chat."), "withdrawn"),
        (("--director", "ad"), "withdrawn"),
        (("--story", SEA_PARAGRAPH), "open"),
        (("--director", "movie"), "open"),
        (("--mood", "warm"), "open"),
    ],
)
def test_the_brief_takes_back_an_offer_that_no_longer_holds(folder, change, state):
    offer(folder, ROAD, SEA)
    set_(*change)
    assert question(folder, 1).state == state


def test_stories_of_an_earlier_video_never_come_back(folder):
    offer(folder, ROAD)
    answer_question(folder, 1, [], "the sea")
    offer(folder, SEA)
    set_("--story", "")
    assert stories.shown_story(folder).step == "none"
    assert [each.state for each in questions(folder)] == ["answered", "withdrawn"]


def test_the_story_is_shown_step_by_step(folder):
    assert stories.shown_story(folder).step == "none"
    media = offer(folder, ROAD, SEA).media
    found = stories.shown_story(folder)
    assert (found.step, found.id, found.key) == ("pick", 1, media.folder)
    assert [(each.number, each.title) for each in found.proposals] == [
        (1, ROAD["label"]),
        (2, SEA["label"]),
    ]
    answer_question(folder, 1, [], "about the food")
    found = stories.shown_story(folder)
    assert (found.step, found.own_words, found.read) == (
        "sent",
        "about the food",
        False,
    )
    answer_question(folder, 1, [2], None)
    found = stories.shown_story(folder)
    assert (found.step, found.agreed.title, found.agreed.text) == (
        "agreed",
        SEA["label"],
        SEA["detail"],
    )
    set_brief(folder, {"director": Director.ad})
    assert stories.shown_story(folder) is None


def test_a_story_from_the_chat_shows_whole(folder):
    set_("--story", ROAD_PARAGRAPH)
    found = stories.shown_story(folder)
    assert (found.step, found.agreed.title, found.agreed.text) == (
        "agreed",
        None,
        ROAD_PARAGRAPH,
    )
