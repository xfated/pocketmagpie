import fcntl
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple, Self

from pydantic import AwareDatetime, Field

from pocketmagpie import tools
from pocketmagpie.assemble import load_revision
from pocketmagpie.state import (
    PAGE_DRAWS,
    PATIENCE,
    Busy,
    Folder,
    State,
    Step,
    UserError,
    actor,
    ask_user_to,
    folder_settings,
    is_locked,
    locked,
    locked_one_of,
    one_line,
    refuse_devices,
    replace_file,
)

Moves = Mapping[str, set[str]]

APPROVAL: Moves = {
    "pending": {"approved", "declined", "expired"},
    "approved": {"used", "declined"},
}
JOB: Moves = {
    "queued": {"running", "failed", "cancelled", "refused"},
    "running": {"done", "failed", "cancelled"},
    "done": {"stale"},
}
EXPIRES = timedelta(hours=24)
# Never exported or imported: an approval given on one Mac must not let Claude
# on another run a command without a new yes.
APPROVALS_FILE = "approvals.jsonl"
RETIRED_COMMAND = "render --final"
CANCEL_LOOK_SECONDS = 0.2
CANCEL_WAIT_SECONDS = 30.0
RENDER_CANCELLED = "The render was cancelled. Fix: pmag render to start again"
NOTHING_RENDERS = "Nothing is rendering."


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


class Pieces(State):
    step: str
    done: int
    total: int


def _pieces_path(step: Step) -> Path:
    return step.stamps / "render-pieces.json"


def pieces_made(step: Step) -> Pieces | None:
    path = _pieces_path(step)
    try:
        found = Pieces.load(path)
    except UserError:
        return None
    return found if found.step == step.name else None


class PieceCount:
    def __init__(self, step: Step, videos: int) -> None:
        self._step = step
        self._videos_left = videos
        self._done = self._total = 0
        self._lock = threading.Lock()

    def next_video(self, pieces: int) -> None:
        with self._lock:
            self._total = self._done + pieces * self._videos_left
            self._videos_left -= 1
            self._save()

    def one_made(self) -> None:
        with self._lock:
            self._done += 1
            self._save()

    def _save(self) -> None:
        found = Pieces(step=self._step.name, done=self._done, total=self._total)
        found.save(_pieces_path(self._step))


@contextmanager
def counting_pieces(step: Step, videos: int) -> Iterator[PieceCount]:
    _pieces_path(step).unlink(missing_ok=True)
    try:
        yield PieceCount(step, videos)
    finally:
        _pieces_path(step).unlink(missing_ok=True)


def approvals(folder: Folder) -> list[Approval]:
    lines = Approval.load_lines(folder.state / APPROVALS_FILE)
    return [
        request.move(APPROVAL, "expired")
        if request.state == "pending" and _now() - request.asked >= EXPIRES
        else request
        for request in {line.id: line for line in lines}.values()
        if request.command != RETIRED_COMMAND
    ]


def current_revision(folder: Folder) -> int:
    try:
        return load_revision(folder).revision
    except UserError:
        return 0


def asked_text(request: Approval) -> str:
    return f"{request.command} {request.inputs}"


def _approved(
    folder: Folder, *, command: str, revision: int, inputs: str, detail: str
) -> Approval:
    path = folder.state / APPROVALS_FILE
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
        f"The user must approve this first{detail}. "
        f"Fix: {ask_user_to(f'approve {request.id}')}."
    )


def check_approval(
    folder: Folder, *, command: str, revision: int, inputs: str, detail: str = ""
) -> Approval:
    return _approved(
        folder, command=command, revision=revision, inputs=inputs, detail=detail
    )


def mark_used(folder: Folder, request: Approval) -> None:
    with locked(folder.state / "stamps/approvals.lock"):
        for current in approvals(folder):
            if current.id == request.id and current.state == "approved":
                current.move(APPROVAL, "used").write(folder.state / APPROVALS_FILE)
                return
    raise NeedsApproval(
        f"The user took back request {request.id}. Fix: ask what to change."
    )


def answer(folder: Folder, id: str, *, approve: bool) -> Approval:
    if actor() == "claude":
        raise NeedsApproval(
            f"Claude can't answer requests. Fix: {ask_user_to(f'approve {id}')}."
        )
    with locked(folder.state / "stamps/approvals.lock"):
        for request in approvals(folder):
            if request.id == id:
                if request.state == "used":
                    raise UserError(
                        f"{id} was used already, because its download has started. Fix: "
                        "if it still runs, stop it with Ctrl+C there"
                    )
                request = request.move(APPROVAL, "approved" if approve else "declined")
                return request.write(folder.state / APPROVALS_FILE)
    raise UserError(f"There is no request {id!r}. Fix: see pmag status")


def _files(step: Step) -> tuple[Path, Path]:
    return step.stamps.parent / "jobs.jsonl", step.stamps / "render.lock"


# Claude's commands stop after 10 minutes, and the render itself needs time too.
OTHER_WORKFLOWS_PATIENCE_SECONDS = 240.0
OTHER_WORKFLOWS_RENDER = (
    "The renders of other workflows are still running. Fix: wait for them, or open "
    "one of those workflows and stop its render with pmag render --cancel"
)


NO_BEFORE_AND_AFTER_WHILE_RENDERING = (
    "A video is being made, so there is no before and after yet. Fix: try again when "
    "it is done"
)


def render_holder(step_name: str) -> str:
    return (
        f"The {step_name} render that started at {_now():%H:%M} is still running. "
        "Fix: wait for it, or stop it with pmag render --cancel"
    )


@contextmanager
def turn_at_rendering(
    folder: Folder,
    step: Step,
    holder: str = "",
    while_waiting: Callable[[], None] = lambda: None,
) -> Iterator[None]:
    for_page = holder == PAGE_DRAWS
    wanted = step.stamps / "render-wanted.lock"
    renders_at_once = folder_settings(folder).health.renders_at_once
    turns = [
        folder.state / f"stamps/render-{number + 1}.lock"
        for number in range(renders_at_once)
    ]

    def let_a_render_go_first() -> None:
        if not for_page:
            return
        # A flock is tested by taking it, so two looks at once would see each other.
        with locked(step.stamps / "render-wanted-look.lock", holder=holder):
            a_render_waits = is_locked(wanted, fcntl.LOCK_EX)
        if a_render_waits:
            raise Busy(NO_BEFORE_AND_AFTER_WHILE_RENDERING)

    def wait() -> None:
        tools.stop_if_asked()
        while_waiting()
        let_a_render_go_first()

    with (
        nullcontext() if for_page else locked(wanted, kind=fcntl.LOCK_SH),
        locked(step.lock, holder=holder, while_waiting=wait),
    ):
        let_a_render_go_first()
        with locked_one_of(
            turns,
            0 if for_page else OTHER_WORKFLOWS_PATIENCE_SECONDS,
            holder=OTHER_WORKFLOWS_RENDER,
            while_waiting=wait,
        ):
            yield


@contextmanager
def job(folder: Folder, step: Step) -> Iterator[None]:
    path, running = _files(step)
    now = Job(id=secrets.token_hex(3), state="queued", step=step.name)

    def save(job: Job) -> Job:
        return job.write(path) if path.parent.exists() else job

    def still_queued() -> None:
        nonlocal now
        if (_now() - now.at).total_seconds() >= PATIENCE:
            now = save(now.model_copy(update={"at": _now()}))

    save(now)
    try:
        turn = turn_at_rendering(folder, step, render_holder(step.name), still_queued)
        with turn, locked(running):
            now = save(now.move(JOB, "running"))
            yield
        save(now.move(JOB, "done"))
    except (KeyboardInterrupt, SystemExit):
        save(now.move(JOB, "cancelled"))
        raise
    except BaseException as error:
        never_ran = isinstance(error, Busy) and now.state == "queued"
        ending = "refused" if never_ran else "failed"
        save(now.move(JOB, ending, one_line(error)))
        raise


def last_job(step: Step) -> Job | None:
    path, running = _files(step)
    lines = Job.load_lines(path)
    holder = _lock_holder(lines) if is_locked(running) else None
    if holder and holder.step == step.name:
        return holder
    refused = {line.id for line in lines if line.state == "refused"}
    found = [
        line for line in lines if line.step == step.name and line.id not in refused
    ]
    if not found:
        return None
    last = found[-1]
    waited = (_now() - last.at).total_seconds()
    ended = last.state == "running" or (
        last.state == "queued" and waited >= PATIENCE * 2
    )
    return last.move(JOB, "failed", "interrupted") if ended else last


def failed_before_a_newer_draft(step: Step, job: Job) -> bool:
    path, _ = _files(step)
    lines = Job.load_lines(path)
    failures = [
        line.at for line in lines if line.id == job.id and line.state == "failed"
    ]
    started = {line.id: line.at for line in reversed(lines)}
    return bool(failures) and any(
        line.step == "draft"
        and line.state == "done"
        and started[line.id] > failures[-1]
        for line in lines
    )


def _vet_lock(stamps: Path) -> Path:
    return stamps / "vet.lock"


@contextmanager
def vetting(stamps: Path) -> Iterator[None]:
    with locked(_vet_lock(stamps), kind=fcntl.LOCK_SH):
        yield


def is_vetting(stamps: Path) -> bool:
    return is_locked(_vet_lock(stamps), fcntl.LOCK_EX)


def _lock_holder(lines: list[Job]) -> Job | None:
    started = [line.id for line in lines if line.state == "running"]
    if not started:
        return None
    latest = [line for line in lines if line.id == started[-1]][-1]
    return latest if latest.state == "running" else None


class RenderFiles(NamedTuple):
    active: Path
    request: Path
    obeyed: Path


def _render_files(stamps: Path) -> RenderFiles:
    names = ("render-active.lock", "render-cancel", "render-cancelled")
    return RenderFiles(*(stamps / name for name in names))


def _token(path: Path) -> bytes:
    refuse_devices(path)
    return path.read_bytes() if path.exists() else b""


def _ending_on_hangup() -> AbstractContextManager[None]:
    # Python sets signal handlers on the main thread only. The app renders in workers.
    if threading.current_thread() is threading.main_thread():
        return tools.exiting_on_hangup()
    return nullcontext()


@contextmanager
def cancellable(
    stamps: Path, cancelled_words: str = RENDER_CANCELLED
) -> Iterator[None]:
    files = _render_files(stamps)
    token_before_lock = _token(files.request)
    with _ending_on_hangup(), locked(files.active, kind=fcntl.LOCK_SH):
        stop = tools.stop.get() or threading.Event()
        reset = tools.stop.set(stop)
        cancelled, ended = threading.Event(), threading.Event()

        def look() -> None:
            while not ended.wait(CANCEL_LOOK_SECONDS):
                if _token(files.request) != token_before_lock:
                    cancelled.set()
                    stop.set()
                    return

        looking = threading.Thread(target=look, daemon=True)
        looking.start()
        try:
            yield
        except KeyboardInterrupt:
            if cancelled.is_set():
                replace_file(files.obeyed, _token(files.request))
                raise UserError(cancelled_words) from None
            raise
        finally:
            ended.set()
            looking.join()
            tools.stop.reset(reset)


class Cancel(NamedTuple):
    cancelled: bool
    step: str | None
    words: str


def _live_renders(stamps: Path) -> list[Job]:
    found = [last_job(Step(name, stamps, dict)) for name in ("final", "draft")]
    live = [each for each in found if each and each.state in ("running", "queued")]
    return sorted(live, key=lambda each: each.state != "running")


def _latest(stamps: Path, jobs: list[Job]) -> list[Job]:
    lines = {line.id: line for line in Job.load_lines(stamps.parent / "jobs.jsonl")}
    return [lines[job.id] for job in jobs]


def _is_rendering(active: Path) -> bool:
    # An import holds every lock of the project exclusively. Renders share this one.
    return not is_locked(active, fcntl.LOCK_SH) and is_locked(active, fcntl.LOCK_EX)


def _has_ended(stamps: Path, asked: list[Job], obeyed_before: bytes) -> bool:
    if not asked:
        return _token(_render_files(stamps).obeyed) != obeyed_before
    live = ("running", "queued")
    return all(job.state not in live for job in _latest(stamps, asked))


def _wait_until_ended(stamps: Path, asked: list[Job], obeyed_before: bytes) -> None:
    start = time.monotonic()
    while is_locked(_render_files(stamps).active, fcntl.LOCK_EX):
        waited = time.monotonic() - start
        every_render_looked = waited > 2 * CANCEL_LOOK_SECONDS
        if every_render_looked and _has_ended(stamps, asked, obeyed_before):
            return
        if waited > CANCEL_WAIT_SECONDS:
            raise Busy(
                "The render was told to stop but is still ending. Fix: see pmag status"
            )
        time.sleep(0.05)


def cancel_render(stamps: Path) -> Cancel:
    files = _render_files(stamps)
    if not _is_rendering(files.active):
        return Cancel(False, None, NOTHING_RENDERS)
    asked = _live_renders(stamps)
    obeyed_before = _token(files.obeyed)
    replace_file(files.request, secrets.token_hex(8).encode())
    _wait_until_ended(stamps, asked, obeyed_before)
    ended = _latest(stamps, asked)
    stopped = [job for job in ended if job.state == "cancelled"]
    cancelled = bool(stopped) or _token(files.obeyed) != obeyed_before
    step = next((job.step for job in (stopped if cancelled else ended)), None)
    name = f"The {step} render" if step else "The render"
    how = (
        "was cancelled" if cancelled else "ended by itself before it could be cancelled"
    )
    return Cancel(cancelled, step, f"{name} {how}.")
