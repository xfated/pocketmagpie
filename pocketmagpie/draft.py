import json
from collections.abc import Sequence
from pathlib import Path
from time import monotonic
from typing import Any

from pydantic import Field

from pocketmagpie import edit
from pocketmagpie.assemble import assemble_step
from pocketmagpie.cutouts import made_when_missing
from pocketmagpie.edit_changes import changed
from pocketmagpie.hard_moves import Finding, note_viewed, what_is_left_to_look_at
from pocketmagpie.moments import Action
from pocketmagpie.sheets import (
    ReviewPack,
    UncheckedCutout,
    VetSheets,
    review_pack,
    unchecked_cutouts,
    vet_sheets,
)
from pocketmagpie.state import (
    Busy,
    Folder,
    State,
    UserError,
    folder_settings,
    locked,
)

BUILD_FIELDS = {"revision", "warnings", "cells", "opens"}
EDIT_IN_REVIEW = {
    "shots",
    "effects",
    "insets",
    "mix",
    "sounds",
    "song_start",
    "song_delay",
}
SEND_THE_WHOLE_DRAFT_TO_A_VIEWER = (
    "Now run pmag frames --draft --whole --json and start one new viewer with only its "
    "files, before you change anything. Not after a small change that the user asked "
    "for, nor when three viewers were used up."
)


class Draft(State):
    build: edit.Built | None
    cutouts: list[UncheckedCutout]
    review: ReviewPack
    vet: VetSheets | None
    next: str | None = None

    def answer(self) -> dict[str, Any]:
        facts = self.build and self.build.model_dump(mode="json", include=BUILD_FIELDS)
        given: dict[str, Any] = {
            "build": facts,
            "cutouts": [each.model_dump(mode="json") for each in self.cutouts],
            "review": self.review.model_dump(mode="json", exclude=EDIT_IN_REVIEW),
        }
        if self.vet:
            given["vet"] = self.vet.model_dump(
                mode="json", exclude_unset=True, exclude={"sheets"}
            )
        return given | ({"next": self.next} if self.next else {})


def build_given(
    folder: Folder, whole: str | None, changes: str | None, *, dry_run: bool
) -> edit.Built:
    if whole is not None and changes is not None:
        raise UserError(
            "Both a whole edit and --changes were given. Fix: give one of them"
        )
    with locked(assemble_step(folder).lock):
        if changes is not None:
            whole = json.dumps(changed(edit.show(folder), changes))
        assert whole is not None
        return edit.build(folder, whole, dry_run)


def make_draft(
    folder: Folder,
    whole: str | None,
    changes: str | None,
    events: Sequence[Action],
    *,
    page: int = 1,
    rough: bool = False,
    viewed: list[Finding] | None = None,
) -> Draft:
    started = monotonic()
    built = None
    if whole is not None or changes is not None:
        built = build_given(folder, whole, changes, dry_run=False)
    try:
        if viewed is not None:
            note_viewed(folder)
        if page == 1 and not rough:
            _require_hard_moves_viewed_before_a_first_draft(folder)
        with made_when_missing() as unjudged:
            review = review_pack(folder, events)
            vet = None
            if folder_settings(folder).checks.draft_close_ups:
                vet = _same_vet_on_every_page(
                    folder, page, review.revision, started, rough
                )
            elif page == 1:
                _keep_vet(folder, review.revision, None, rough)
        cutouts = unchecked_cutouts(folder, unjudged)
    except UserError as error:
        if built is None:
            raise
        raise UserError(
            f"Revision {built.revision} is saved, but its draft isn't finished: {error}"
        ) from error
    built = _same_build_on_every_page(folder, built, page, review.revision)
    next_step = SEND_THE_WHOLE_DRAFT_TO_A_VIEWER if page == 1 and not rough else None
    return Draft(build=built, cutouts=cutouts, review=review, vet=vet, next=next_step)


def _require_hard_moves_viewed_before_a_first_draft(folder: Folder) -> None:
    if not _had_a_draft_to_judge(folder) and (left := what_is_left_to_look_at(folder)):
        raise UserError(left)


def _had_a_draft_to_judge(folder: Folder) -> bool:
    kept = _kept_vet(folder)
    return kept is not None and not kept.rough


def _same_build_on_every_page(
    folder: Folder, built: edit.Built | None, page: int, reviewed: str
) -> edit.Built | None:
    path = folder.artifacts / "draft-build.json"
    if page > 1:
        kept = edit.Built.load(path) if path.exists() else None
        return (
            kept if kept and f"{kept.revision}{kept.alternative}" == reviewed else None
        )
    if built:
        built.save(path)
    else:
        path.unlink(missing_ok=True)
    return built


class KeptVet(State):
    revision: str
    vet: dict[str, Any] | None
    unpaired: list[str] = Field(default_factory=list)
    rough: bool = False


def _kept_vet_path(folder: Folder) -> Path:
    return folder.artifacts / "draft-vet.json"


def _kept_vet(folder: Folder) -> KeptVet | None:
    path = _kept_vet_path(folder)
    return KeptVet.load(path) if path.exists() else None


def _same_vet_on_every_page(
    folder: Folder, page: int, reviewed: str, started: float, rough: bool
) -> VetSheets:
    kept = _kept_vet(folder)
    if page > 1:
        if kept and kept.revision == reviewed and kept.vet is not None:
            return VetSheets.model_validate(kept.vet)
        return vet_sheets(folder, show_all=False, draw_pairs=False)
    leave_for_later = kept.unpaired if kept and kept.revision != reviewed else []
    try:
        vet = vet_sheets(
            folder, show_all=False, since=started, leave_for_later=leave_for_later
        )
    except Busy:
        vet = vet_sheets(folder, show_all=False, draw_pairs=False)
    _keep_vet(folder, reviewed, vet, rough)
    return vet


def _keep_vet(
    folder: Folder, reviewed: str, vet: VetSheets | None, rough: bool
) -> None:
    KeptVet(
        revision=reviewed,
        vet=vet.model_dump(mode="json", exclude_unset=True) if vet else None,
        unpaired=vet.unpaired if vet else [],
        rough=rough and not _had_a_draft_to_judge(folder),
    ).save(_kept_vet_path(folder))
