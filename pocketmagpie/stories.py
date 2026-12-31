from typing import Literal

from pydantic import Field

from pocketmagpie.notes import BriefValue, brief, set_brief
from pocketmagpie.questions import (
    Question,
    changed_questions,
    count_as_picked,
    newest_stories,
    questions,
    refuse_while_unread,
    story_paragraph,
)
from pocketmagpie.state import Brief, Director, Folder, State


class Proposal(State):
    number: int
    title: str
    text: str


class AgreedStory(State):
    title: str | None
    text: str


class ShownStory(State):
    step: Literal["none", "pick", "sent", "agreed"]
    id: int | None = None
    key: str | None = None
    proposals: list[Proposal] = Field(default=[])
    detail: str | None = None
    own_words: str | None = None
    picked: int | None = None
    read: bool = False
    agreed: AgreedStory | None = None


def _option_of(offer: Question, story: str) -> int | None:
    return next(
        (
            number
            for number, option in enumerate(offer.options, 1)
            if story_paragraph(option) == story
        ),
        None,
    )


def save_brief(
    folder: Folder, changes: dict[str, BriefValue], asked: bool = False
) -> Brief:
    if not any(each.story for each in questions(folder)):
        return set_brief(folder, changes, asked)
    with changed_questions(folder) as kept:
        newest = newest_stories(kept)
        director = brief(folder).director
        another_director = changes.get("director", director) != director
        if not newest or not ("story" in changes or another_director):
            return set_brief(folder, changes, asked)
        refuse_while_unread(newest)
        made = set_brief(folder, changes, asked)
        if number := _option_of(newest, made.story):
            count_as_picked(newest, number)
        else:
            newest.state = "withdrawn"
    return made


def _agreed(offer: Question | None, story: str) -> AgreedStory:
    if offer and (number := _option_of(offer, story)):
        option = offer.options[number - 1]
        return AgreedStory(title=option.label, text=option.detail or "")
    return AgreedStory(title=None, text=story)


def _words_behind(kept: list[Question]) -> str | None:
    last_two = [each for each in kept if each.story][-2:]
    return next(
        (
            each.answer.words
            for each in reversed(last_two)
            if each.state == "answered" and each.answer
        ),
        None,
    )


def shown_story(folder: Folder) -> ShownStory | None:
    saved = brief(folder)
    if saved.director is not Director.movie:
        return None
    kept = questions(folder)
    offer = newest_stories(kept)
    agreed = _agreed(offer, saved.story) if saved.story else None
    if offer is None:
        return ShownStory(step="agreed" if agreed else "none", agreed=agreed)
    sent = bool(offer.answer and offer.answer.words)
    return ShownStory(
        step="agreed" if agreed else "sent" if sent else "pick",
        id=offer.id,
        key=offer.media.folder,
        proposals=[
            Proposal(number=number, title=option.label, text=option.detail or "")
            for number, option in enumerate(offer.options, 1)
        ],
        detail=offer.detail,
        own_words=_words_behind(kept),
        picked=next(iter(offer.answer.picked), None) if offer.answer else None,
        read=offer.read,
        agreed=agreed,
    )
