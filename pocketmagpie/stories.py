from typing import Literal

from pydantic import Field

from pocketmagpie.notes import BriefValue, brief, set_brief
from pocketmagpie.questions import (
    Question,
    changed_questions,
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
    read: bool = False
    agreed: AgreedStory | None = None


def _offers(offer: Question, story: str) -> bool:
    return any(story_paragraph(option) == story for option in offer.options)


def save_brief(
    folder: Folder, changes: dict[str, BriefValue], asked: bool = False
) -> Brief:
    if not any(each.story for each in questions(folder)):
        return set_brief(folder, changes, asked)
    with changed_questions(folder) as kept:
        newest = newest_stories(kept)
        if newest and "story" in changes:
            refuse_while_unread(newest)
        director = brief(folder).director
        made = set_brief(folder, changes, asked)
        story_or_director = "story" in changes or made.director != director
        if newest and story_or_director and not _offers(newest, made.story):
            newest.state = "withdrawn"
    return made


def _agreed(offer: Question | None, story: str) -> AgreedStory:
    for option in offer.options if offer else []:
        if story_paragraph(option) == story:
            return AgreedStory(title=option.label, text=option.detail or "")
    return AgreedStory(title=None, text=story)


def shown_story(folder: Folder) -> ShownStory | None:
    saved = brief(folder)
    if saved.director is not Director.movie:
        return None
    offer = newest_stories(questions(folder))
    agreed = _agreed(offer, saved.story) if saved.story else None
    if offer is None:
        return ShownStory(step="agreed" if agreed else "none", agreed=agreed)
    words = offer.answer.words if offer.answer else None
    return ShownStory(
        step="agreed" if agreed else "sent" if words else "pick",
        id=offer.id,
        key=offer.media.folder,
        proposals=[
            Proposal(number=number, title=option.label, text=option.detail or "")
            for number, option in enumerate(offer.options, 1)
        ],
        detail=offer.detail,
        own_words=words,
        read=offer.read,
        agreed=agreed,
    )
