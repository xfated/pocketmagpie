import math
import os
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path
from threading import Condition, Event, Lock

from pocketmagpie import health, tools
from pocketmagpie.state import Folder, locked

MEMORY_SHARE_OF_ALL_RENDERS = 0.8
LOOK_FOR_A_STOP_SECONDS = 0.2
CORES = Path("/sys/devices/system/cpu")


def budget_of_this_machine(renders_at_once: int) -> float:
    total = health.total_memory()
    if not total:
        return math.inf
    return total * MEMORY_SHARE_OF_ALL_RENDERS / renders_at_once


class NotStarted(Exception): ...


_batch_failed: ContextVar[Event | None] = ContextVar("batch_failed", default=None)


@contextmanager
def ending_with_the_first_failure(failed: Event) -> Iterator[None]:
    token = _batch_failed.set(failed)
    try:
        yield
    except NotStarted:
        if not failed.is_set():
            raise
    except Exception:
        failed.set()
        raise
    finally:
        _batch_failed.reset(token)


type TurnAtModels = Callable[[Callable[[], None]], AbstractContextManager[None]]


def processors_of_this_machine() -> int:
    return os.cpu_count() or 1


# On many cloud machines two processors are the two halves of one core.
def cores_of_this_machine() -> int:
    files = CORES.glob("cpu[0-9]*/topology/thread_siblings")
    cores = {file.read_text() for file in files}
    return len(cores) or processors_of_this_machine()


class SharedTurn:
    def __init__(self) -> None:
        self._lock = Lock()
        self._users = 0
        self._turn = ExitStack()

    @contextmanager
    def shared(self, turn: AbstractContextManager[None]) -> Iterator[None]:
        with self._lock:
            if not self._users:
                self._turn.enter_context(turn)
            self._users += 1
        try:
            yield
        finally:
            with self._lock:
                self._users -= 1
                if not self._users:
                    self._turn.close()


class MachineBudget:
    def __init__(self, memory: float, processors: float = math.inf) -> None:
        self.memory = memory
        self.processors = processors
        self.condition = Condition()
        self.waiting: deque[object] = deque()
        self._taken: list[tuple[int, int]] = []
        self._closed = False
        self._making_pictures = SharedTurn()
        self._using_models = SharedTurn()

    def close(self) -> None:
        with self.condition:
            self._closed = True
            self.condition.notify_all()

    def refuse_if_ending(self) -> None:
        tools.stop_if_asked()
        failed = _batch_failed.get()
        if self._closed or (failed and failed.is_set()):
            raise NotStarted

    def _has_room_for(self, need: int, processors: int) -> bool:
        memory_taken = sum(memory for memory, _ in self._taken)
        busy = sum(count for _, count in self._taken)
        return not self._taken or (
            memory_taken + need <= self.memory and busy + processors <= self.processors
        )

    @contextmanager
    def holding(self, need: int, processors: int = 1) -> Iterator[None]:
        ticket = object()
        with self.condition:
            self.waiting.append(ticket)
            self.condition.notify_all()
            try:
                while self.waiting[0] is not ticket or not self._has_room_for(
                    need, processors
                ):
                    self.refuse_if_ending()
                    self.condition.wait(LOOK_FOR_A_STOP_SECONDS)
                self.refuse_if_ending()
                self._taken.append((need, processors))
            finally:
                self.waiting.remove(ticket)
                self.condition.notify_all()
        try:
            yield
        except Exception:
            if failed := _batch_failed.get():
                failed.set()
            raise
        finally:
            with self.condition:
                self._taken.remove((need, processors))
                self.condition.notify_all()

    @contextmanager
    def making_pictures(self, folder: Folder) -> Iterator[None]:
        turn = turn_at_making_pictures(folder, self.refuse_if_ending)
        with self._making_pictures.shared(turn):
            self.refuse_if_ending()
            yield

    @contextmanager
    def using_models(self, turn: TurnAtModels) -> Iterator[None]:
        with self._using_models.shared(turn(self.refuse_if_ending)):
            self.refuse_if_ending()
            yield


budget_in_use: ContextVar[MachineBudget | None] = ContextVar(
    "machine_budget", default=None
)


def room_for(need: int, processors: int = 1) -> AbstractContextManager[None]:
    budget = budget_in_use.get()
    return budget.holding(need, processors) if budget else nullcontext()


def refuse_if_the_render_ends() -> None:
    if budget := budget_in_use.get():
        budget.refuse_if_ending()


def shared_turn_at_models(turn: TurnAtModels) -> AbstractContextManager[None]:
    budget = budget_in_use.get()
    return budget.using_models(turn) if budget else turn(tools.stop_if_asked)


# Making pictures takes about twice the memory of drawing without, so the renders of a
# folder take turns at it.
def turn_at_making_pictures(
    folder: Folder, while_waiting: Callable[[], None] = tools.stop_if_asked
) -> AbstractContextManager[None]:
    lock = folder.state / "stamps/making-pictures.lock"
    return locked(lock, math.inf, while_waiting=while_waiting)
