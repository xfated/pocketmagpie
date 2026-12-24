import json
from collections.abc import Sequence
from time import monotonic
from typing import Any

from pydantic import Field

from pocketmagpie import edit
from pocketmagpie.assemble import assemble_step
from pocketmagpie.cutouts import IouSpread, Of, Point, Unjudged, made_when_missing
from pocketmagpie.edit_changes import changed
from pocketmagpie.moments import Action
from pocketmagpie.project import project_folder
from pocketmagpie.sheets import (
    ReviewPack,
    VetSheets,
    cutout_sheet,
    review_pack,
    vet_sheets,
)
from pocketmagpie.state import Busy, Folder, Seconds, State, UserError, locked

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


class UncheckedCutout(State):
    id: str
    clip: str
    start: Seconds
    end: Seconds
    of: Of
    at: Point | None
    sheet: str
    empty_share: float
    jump: IouSpread | None


class Draft(State):
    build: edit.Built | None
    cutouts: list[UncheckedCutout]
    review: ReviewPack
    vet: VetSheets

    def answer(self) -> dict[str, Any]:
        facts = self.build and self.build.model_dump(mode="json", include=BUILD_FIELDS)
        return {
            "build": facts,
            "cutouts": [each.model_dump(mode="json") for each in self.cutouts],
            "review": self.review.model_dump(mode="json", exclude=EDIT_IN_REVIEW),
            "vet": self.vet.model_dump(
                mode="json", exclude_unset=True, exclude={"sheets"}
            ),
        }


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
) -> Draft:
    started = monotonic()
    built = None
    if whole is not None or changes is not None:
        built = build_given(folder, whole, changes, dry_run=False)
    try:
        with made_when_missing() as unjudged:
            review = review_pack(folder, events)
            vet = _same_vet_on_every_page(folder, page, review.revision, started)
        cutouts = [_unchecked(folder, id, each) for id, each in unjudged.items()]
    except UserError as error:
        if built is None:
            raise
        raise UserError(
            f"Revision {built.revision} is saved, but its draft isn't finished: {error}"
        ) from error
    built = _same_build_on_every_page(folder, built, page, review.revision)
    return Draft(build=built, cutouts=cutouts, review=review, vet=vet)


def _same_build_on_every_page(
    folder: Folder, built: edit.Built | None, page: int, reviewed: str
) -> edit.Built | None:
    path = project_folder(folder) / "draft-build.json"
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
    vet: dict[str, Any]
    unpaired: list[str] = Field(default_factory=list)


def _same_vet_on_every_page(
    folder: Folder, page: int, reviewed: str, started: float
) -> VetSheets:
    path = project_folder(folder) / "draft-vet.json"
    kept = KeptVet.load(path) if path.exists() else None
    if page > 1:
        if kept and kept.revision == reviewed:
            return VetSheets.model_validate(kept.vet)
        return vet_sheets(folder, show_all=False, draw_pairs=False)
    leave_for_later = kept.unpaired if kept and kept.revision != reviewed else []
    try:
        vet = vet_sheets(
            folder, show_all=False, since=started, leave_for_later=leave_for_later
        )
    except Busy:
        vet = vet_sheets(folder, show_all=False, draw_pairs=False)
    given = vet.model_dump(mode="json", exclude_unset=True)
    KeptVet(revision=reviewed, vet=given, unpaired=vet.unpaired).save(path)
    return vet


def _unchecked(folder: Folder, id: str, cutout: Unjudged) -> UncheckedCutout:
    report = cutout.report
    return UncheckedCutout(
        id=id,
        clip=report.clip,
        start=report.start,
        end=report.end,
        of=report.of,
        at=cutout.at,
        sheet=str(cutout_sheet(folder, report)),
        empty_share=report.empty_share,
        jump=report.jump,
    )
