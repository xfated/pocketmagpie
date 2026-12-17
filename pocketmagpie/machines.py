import re
import secrets
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Self

from pydantic import AwareDatetime, BeforeValidator, Field, model_validator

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
    # Lines written before projects replaced outings name an outing.
    @model_validator(mode="before")
    @classmethod
    def _without_outing(cls, line: Any) -> Any:
        if isinstance(line, dict):
            return {key: value for key, value in line.items() if key != "outing"}
        return line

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


OLD_OUTING_COMMAND = re.compile(r"^(render) [a-z0-9][a-z0-9-]* (--final)$")


def _without_outing_name(command: Any) -> Any:
    if isinstance(command, str):
        return OLD_OUTING_COMMAND.sub(r"\1 \2", command)
    return command


class Approval(Record):
    asked: AwareDatetime
    command: Annotated[str, BeforeValidator(_without_outing_name)]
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


def use_approval(folder: Folder, *, command: str, revision: int, inputs: str) -> None:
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
