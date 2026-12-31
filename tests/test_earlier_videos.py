from datetime import UTC, datetime, timedelta

import pytest
from helpers import every_page, pmag

from pocketmagpie import earlier_videos
from pocketmagpie.comments import Comment, Comments
from pocketmagpie.state import Brief, Folder, open_folder
from pocketmagpie.variants import Side, Variant, Variants
from pocketmagpie.workflows import new_workflow, remove_workflow

NOON = datetime(2026, 12, 1, 12, tzinfo=UTC)


def days(number):
    return NOON + timedelta(days=number)


def trip(tmp_path, name):
    (tmp_path / name).mkdir()
    return open_folder(tmp_path / name)


def briefed(folder, day, **words):
    folder.artifacts.mkdir(parents=True, exist_ok=True)
    Brief(at=days(day), **words).save(folder.artifacts / "brief.json")


def commented(folder, *written):
    folder.artifacts.mkdir(parents=True, exist_ok=True)
    made = [
        Comment(
            id=number,
            at=days(day),
            actor=actor,
            alternative="a",
            revision=1,
            start=0,
            text=text,
            liked=text.startswith("Love"),
        )
        for number, (day, actor, text) in enumerate(written, 1)
    ]
    Comments(comments=made).save(folder.artifacts / "comments.json")


def picked(folder, day, side, why):
    sides = [
        Side(alternative="a", revision=1, does="fast cuts"),
        Side(alternative="b", revision=1, does="slow cuts"),
    ]
    made = Variant(
        id=1,
        pitch=None,
        differs="pacing",
        sides=sides,
        actor="claude",
        at=days(day),
        picked=side,
        why=why,
    )
    Variants(variants=[made]).save(folder.artifacts / "variants.json")


def words():
    return earlier_videos.in_their_words()


def test_their_own_words_about_videos_of_every_folder_newest_first(tmp_path):
    japan = trip(tmp_path, "japan")
    briefed(japan, 1, mood="calm", people=["Mia"], story="We climb", reference="ref")
    commented(
        japan,
        (2, "you-ui", "Love this"),
        (3, "claude", "I shortened it"),
        (2, "you-terminal", "Love this"),
        (4, "you-ui", "x" * 400),
    )
    picked(japan, 2, 2, "easier to watch")
    new_workflow(japan.root, "Copy", copy=True, chat_running=False)
    briefed(Folder(japan.root, "copy"), 1, mood="calm", length="20 seconds")
    commented(Folder(japan.root, "copy"), (5, "you-ui", "Love this"))
    new_workflow(japan.root, "Gone", copy=False, chat_running=False)
    briefed(Folder(japan.root, "gone"), 9, mood="loud")
    remove_workflow(japan.root, "gone", chat_running=False)
    new_workflow(japan.root, "Silent", copy=False, chat_running=False)
    party = trip(tmp_path, "party")
    briefed(party, 8, occasion="b" * 400)

    newest, copy, first = every_page("earlier-videos")[0]["videos"]

    assert newest == {
        "trip": "party",
        "video": "First workflow",
        "day": "2026-12-09",
        "asked_for": {"occasion": "b" * 300},
    }
    assert copy == {
        "trip": "japan",
        "video": "Copy",
        "day": "2026-12-06",
        "asked_for": {"mood": "calm"},
        "wrote_on_drafts": [{"text": "Love this", "loved": True}],
    }
    assert first == {
        "trip": "japan",
        "video": "First workflow",
        "day": "2026-12-05",
        "wrote_on_drafts": [{"text": "x" * 300}, {"text": "Love this", "loved": True}],
        "picked": [
            {"differs": "pacing", "picked": "slow cuts", "why": "easier to watch"}
        ],
    }


def test_a_folder_that_cannot_be_read_is_named_and_the_rest_still_comes(tmp_path):
    for name, day in (("kept", 1), ("unplugged", 2), ("broken", 3)):
        briefed(trip(tmp_path, name), day, mood=name)
    (tmp_path / "unplugged").rename(tmp_path / "elsewhere")
    (Folder(tmp_path / "broken").artifacts / "brief.json").write_text("{")
    torn = trip(tmp_path, "torn").state
    torn.mkdir(exist_ok=True)
    (torn / "workflows.json").write_text("{")

    found = pmag("earlier-videos")

    assert [video["trip"] for video in found["videos"]] == ["kept"]
    assert sorted(found["not_reached"]) == ["broken", "torn", "unplugged"]


def test_copies_take_one_place_and_the_same_wish_stays_for_each_trip(tmp_path):
    first = trip(tmp_path, "japan")
    briefed(first, 2, mood="calm")
    for copy in range(9):
        new_workflow(first.root, f"Copy {copy}", copy=True, chat_running=False)
    briefed(trip(tmp_path, "party"), 1, mood="calm")

    found = words()["videos"]

    assert [(video["trip"], video["asked_for"]) for video in found] == [
        ("japan", {"mood": "calm"}),
        ("party", {"mood": "calm"}),
    ]


@pytest.mark.parametrize(
    "comments_each, videos, comments",
    [(1, 8, 8), (5, 5, 24)],
)
def test_only_the_newest_videos_and_comments_are_given(
    tmp_path, comments_each, videos, comments
):
    for day in range(9):
        commented(
            trip(tmp_path, f"trip{day}"),
            *((day, "you-ui", f"note {each}") for each in range(comments_each)),
        )

    found = words()["videos"]

    assert found[0]["trip"] == "trip8"
    assert len(found) == videos
    assert sum(len(video["wrote_on_drafts"]) for video in found) == comments
