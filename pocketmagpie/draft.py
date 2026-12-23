import json
from collections.abc import Sequence
from typing import Any

from pocketmagpie import edit
from pocketmagpie.assemble import assemble_step, last_revision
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
from pocketmagpie.state import Folder, Seconds, State, UserError, locked

BUILD_FIELDS = {"revision", "warnings", "cells", "opens"}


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


class LastBuild(State):
    build: edit.Built | None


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
            "review": self.review.model_dump(mode="json"),
            "vet": self.vet.model_dump(mode="json", exclude_unset=True),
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
    built = None
    if whole is not None or changes is not None:
        built = build_given(folder, whole, changes, dry_run=False)
    try:
        with made_when_missing() as unjudged:
            review = review_pack(folder, events)
            vet = vet_sheets(folder, show_all=False)
        cutouts = [_unchecked(folder, id, each) for id, each in unjudged.items()]
    except UserError as error:
        if built is None:
            raise
        raise UserError(
            f"Revision {built.revision} is saved, but its draft isn't finished: {error}"
        ) from error
    built = _same_build_on_every_page(folder, built, page)
    return Draft(build=built, cutouts=cutouts, review=review, vet=vet)


def _same_build_on_every_page(
    folder: Folder, built: edit.Built | None, page: int
) -> edit.Built | None:
    path = project_folder(folder) / "draft-build.json"
    if page == 1:
        LastBuild(build=built).save(path)
        return built
    kept = LastBuild.load(path).build if path.exists() else None
    head = last_revision(folder)
    current = head and (head.revision, head.alternative)
    return kept if kept and (kept.revision, kept.alternative) == current else None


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
