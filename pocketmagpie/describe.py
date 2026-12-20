import re
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from pydantic import Field, StringConstraints

from pocketmagpie.notes import checked_text
from pocketmagpie.state import State, UserError, replace_file

TAG_RULE = "^[a-z0-9][a-z0-9 _-]{0,29}$"
MOST_TAGS = 12
DESCRIPTION_LENGTH = 300

type Tag = Annotated[str, StringConstraints(pattern=TAG_RULE)]


class Described(State):
    tags: list[Tag] = Field(default_factory=list)
    description: str | None = None
    heard: list[str] | None = None

    def save(self, path: Path) -> None:
        text = self.model_dump_json(indent=2, exclude_defaults=True)
        replace_file(path, text.encode() + b"\n")


def checked_tag(tag: str) -> str:
    wanted = tag.strip().lower()
    if not re.fullmatch(TAG_RULE, wanted):
        raise UserError(
            f"The tag {tag!r} is not allowed. Fix: a short word or phrase of "
            "letters, digits, space, _ or -, at most 30 characters"
        )
    return wanted


def described[Record: Described](
    record: Record,
    tags: list[str],
    description: str | None,
    *,
    clear_tags: bool,
) -> Record:
    kept = [] if clear_tags else record.tags
    joined = list(dict.fromkeys([*kept, *map(checked_tag, tags)]))
    if len(joined) > MOST_TAGS:
        raise UserError(
            f"A tag list has at most {MOST_TAGS} tags, and this has {len(joined)}. "
            "Fix: add --clear-tags or give fewer"
        )
    changes: dict[str, object] = {"tags": joined}
    if description is not None:
        changes["description"] = (
            checked_text(description, DESCRIPTION_LENGTH, "A description")
            if description
            else None
        )
    return record.model_copy(update=changes)


def describing[Record: Described](
    tags: list[str], description: str | None, *, clear_tags: bool
) -> Callable[[Record], Record]:
    return lambda record: described(record, tags, description, clear_tags=clear_tags)
