"""Things that really have states: requests that a person must approve, and renders.

Each has a table of the allowed moves, and a file that gets a line for every move.
"""

import secrets
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Self

from pydantic import AwareDatetime, Field

from pocketmagpie.state import (
    PATIENCE,
    Folder,
    State,
    Step,
    UserError,
    actor,
    is_locked,
    locked,
    one_line,
)

Moves = Mapping[str, set[str]]

APPROVAL: Moves = {
    "pending": {"approved", "declined", "expired"},
    "approved": {"used", "declined"},  # Declined when a person takes it back.
}
JOB: Moves = {
    "queued": {"running", "failed", "cancelled"},
    "running": {"done", "failed", "cancelled"},
    "done": {"stale"},
}
EXPIRES = timedelta(hours=24)


class NeedsApproval(UserError):
    code = 4


def _now() -> datetime:
    return datetime.now().astimezone()


class Record(State):
    id: str
    state: str
    # When it got this state, and who gave it.
    at: AwareDatetime = Field(default_factory=_now)
    actor: str = Field(default_factory=actor)
    outing: str
    reason: str = ""

    def move(self, moves: Moves, state: str, reason: str = "") -> Self:
        if state not in moves.get(self.state, ()):
            raise UserError(
                f"{self.id} is {self.state}, so it can't become {state}. "
                "Fix: see pmag status"
            )
        return self.model_copy(update={"state": state, "reason": reason})

    def write(self, path: Path) -> Self:
        saved = self.model_copy(update={"at": _now(), "actor": actor()})
        saved.append(path)
        return saved


class Approval(Record):
    """A line of `approvals.jsonl`."""

    asked: AwareDatetime
    command: str  # Without `pmag`.
    revision: int
    inputs: str  # The fingerprint of what would be rendered.


class Job(Record):
    """A line of `jobs.jsonl`."""

    step: str  # "draft" or "final"


def approvals(folder: Folder) -> list[Approval]:
    """Every request with its state now, in the order they were made."""
    lines = Approval.load_lines(folder.state / "approvals.jsonl")
    return [
        request.move(APPROVAL, "expired")
        if request.state == "pending" and _now() - request.asked >= EXPIRES
        else request
        for request in {line.id: line for line in lines}.values()
    ]


def use_approval(
    folder: Folder, *, outing: str, command: str, revision: int, inputs: str
) -> None:
    """Use up a person's approval of exactly this, or ask for it and stop."""
    path = folder.state / "approvals.jsonl"
    with locked(folder.state / "stamps/approvals.lock"):
        for request in approvals(folder):
            if (request.command, request.inputs) != (command, inputs):
                continue
            if request.state == "approved":
                request.move(APPROVAL, "used").write(path)
                return
            if request.state == "declined":
                raise NeedsApproval(
                    f"The user declined request {request.id}. Fix: ask what to change."
                )
            if request.state == "pending":
                break
        else:
            request = Approval(
                id=secrets.token_hex(3),
                state="pending",
                asked=_now(),
                outing=outing,
                command=command,
                revision=revision,
                inputs=inputs,
            )
            request.write(path)
    raise NeedsApproval(
        f"The user must approve this first. Fix: ask them to run: "
        f"pmag approve {request.id}"
    )


def answer(folder: Folder, id: str, *, approve: bool) -> Approval:
    """Approve or decline a request, or take an approval back before it is used. Only a
    person can do this."""
    if actor() == "claude":
        raise NeedsApproval("Claude can't answer requests. Fix: ask the user to do it.")
    with locked(folder.state / "stamps/approvals.lock"):
        for request in approvals(folder):
            if request.id == id:
                if request.state == "used":
                    raise UserError(
                        f"{id} was used already, because its render has started. Fix: "
                        "if it still runs, stop it with Ctrl+C there"
                    )
                request = request.move(APPROVAL, "approved" if approve else "declined")
                return request.write(folder.state / "approvals.jsonl")
    raise UserError(f"There is no request {id!r}. Fix: see pmag status")


def _files(step: Step) -> tuple[Path, Path]:
    """The log of the renders of an outing, and the lock of the one that runs."""
    return step.stamps.parent / "jobs.jsonl", step.stamps / "render.lock"


@contextmanager
def job(step: Step) -> Iterator[None]:
    """Keep the state of a render while it waits for its turn, runs and ends."""
    path, running = _files(step)
    outing = step.stamps.parent.name
    now = Job(id=secrets.token_hex(3), state="queued", outing=outing, step=step.name)

    def save(job: Job) -> Job:
        # A renamed outing must not get its old folder back.
        return job.write(path) if path.parent.exists() else job

    save(now)
    try:
        with locked(step.lock), locked(running):
            now = save(now.move(JOB, "running"))
            yield
        save(now.move(JOB, "done"))
    except KeyboardInterrupt:
        save(now.move(JOB, "cancelled"))
        raise
    except BaseException as error:
        save(now.move(JOB, "failed", one_line(error)))
        raise


def last_job(step: Step) -> Job | None:
    """The last run of this render. A crash can leave it `queued` or `running`."""
    path, running = _files(step)
    lines = Job.load_lines(path)
    found = [line for line in lines if line.step == step.name]
    if not found:
        return None
    # The outing can have a new name.
    last = found[-1].model_copy(update={"outing": step.stamps.parent.name})
    if last.state == "running":
        # Only the render that started last can hold the lock.
        newest = [line for line in lines if line.state == "running"][-1]
        alive = last.id == newest.id and is_locked(running)
    else:
        waited = (_now() - last.at).total_seconds()
        alive = last.state != "queued" or waited < PATIENCE * 2
    return last if alive else last.move(JOB, "failed", "interrupted")
