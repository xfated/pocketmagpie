import secrets
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Self

from pydantic import AwareDatetime, Field

from pocketmagpie.assemble import load_revision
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
    "approved": {"used", "declined"},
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
    at: AwareDatetime = Field(default_factory=_now)
    actor: str = Field(default_factory=actor)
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
    asked: AwareDatetime
    command: str
    revision: int
    inputs: str


class Job(Record):
    step: str


def approvals(folder: Folder) -> list[Approval]:
    lines = Approval.load_lines(folder.state / "approvals.jsonl")
    return [
        request.move(APPROVAL, "expired")
        if request.state == "pending" and _now() - request.asked >= EXPIRES
        else request
        for request in {line.id: line for line in lines}.values()
    ]


def current_revision(folder: Folder) -> int:
    try:
        return load_revision(folder).revision
    except UserError:
        return 0


def asked_text(request: Approval) -> str:
    final = request.command == "render --final"
    return request.command if final else f"{request.command} {request.inputs}"


def _approved(
    folder: Folder, *, command: str, revision: int, inputs: str, detail: str
) -> Approval:
    path = folder.state / "approvals.jsonl"
    with locked(folder.state / "stamps/approvals.lock"):
        for request in approvals(folder):
            if (request.command, request.inputs) != (command, inputs):
                continue
            if request.state == "approved":
                return request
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
                command=command,
                revision=revision,
                inputs=inputs,
            )
            request.write(path)
    raise NeedsApproval(
        f"The user must approve this first{detail}. Fix: ask them to type "
        f"/approve {request.id} in the pmag pane beside the chat, or run "
        f"pmag approve {request.id} in their own terminal."
    )


def check_approval(
    folder: Folder, *, command: str, revision: int, inputs: str, detail: str = ""
) -> Approval:
    return _approved(
        folder, command=command, revision=revision, inputs=inputs, detail=detail
    )


def use_approval(
    folder: Folder, *, command: str, revision: int, inputs: str, detail: str = ""
) -> None:
    mark_used(
        folder,
        _approved(
            folder, command=command, revision=revision, inputs=inputs, detail=detail
        ),
    )


def mark_used(folder: Folder, request: Approval) -> None:
    with locked(folder.state / "stamps/approvals.lock"):
        for current in approvals(folder):
            if current.id == request.id and current.state == "approved":
                current.move(APPROVAL, "used").write(folder.state / "approvals.jsonl")
                return
    raise NeedsApproval(
        f"The user took back request {request.id}. Fix: ask what to change."
    )


def answer(folder: Folder, id: str, *, approve: bool) -> Approval:
    if actor() == "claude":
        raise NeedsApproval(
            "Claude can't answer requests. Fix: ask the user to type "
            f"/approve {id} in the pmag pane beside the chat, or run "
            f"pmag approve {id} in their own terminal."
        )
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
    return step.stamps.parent / "jobs.jsonl", step.stamps / "render.lock"


@contextmanager
def job(step: Step) -> Iterator[None]:
    path, running = _files(step)
    now = Job(id=secrets.token_hex(3), state="queued", step=step.name)

    def save(job: Job) -> Job:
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
    path, running = _files(step)
    lines = Job.load_lines(path)
    found = [line for line in lines if line.step == step.name]
    if not found:
        return None
    last = found[-1]
    if last.state == "running":
        newest = [line for line in lines if line.state == "running"][-1]
        alive = last.id == newest.id and is_locked(running)
    else:
        waited = (_now() - last.at).total_seconds()
        alive = last.state != "queued" or waited < PATIENCE * 2
    return last if alive else last.move(JOB, "failed", "interrupted")
