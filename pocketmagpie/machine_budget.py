import math
import os
from collections import deque
from collections.abc import Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from threading import Condition, Lock

from pocketmagpie import health, tools
from pocketmagpie.state import Folder, locked

MEMORY_SHARE_OF_ALL_RENDERS = 0.8
LOOK_FOR_A_STOP_SECONDS = 0.2


def budget_of_this_machine(renders_at_once: int) -> float:
    total = health.total_memory()
    if not total:
        return math.inf
    return total * MEMORY_SHARE_OF_ALL_RENDERS / renders_at_once


class NotStarted(Exception): ...


def processors_of_this_machine() -> int:
    return os.cpu_count() or 1


class MachineBudget:
    def __init__(self, memory: float, processors: float = math.inf) -> None:
        self.memory = memory
        self.processors = processors
        self.condition = Condition()
        self.waiting: deque[object] = deque()
        self._taken: list[tuple[int, int]] = []
        self._closed = False
        self._makers = 0
        self._making_lock = Lock()
        self._turn = ExitStack()

    def close(self) -> None:
        with self.condition:
            self._closed = True
            self.condition.notify_all()

    def refuse_if_ending(self) -> None:
        tools.stop_if_asked()
        if self._closed:
            raise NotStarted

    def _hasroom_for(self, need: int, processors: int) -> bool:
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
                while self.waiting[0] is not ticket or not self._hasroom_for(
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
        finally:
            with self.condition:
                self._taken.remove((need, processors))
                self.condition.notify_all()

    @contextmanager
    def making_pictures(self, folder: Folder) -> Iterator[None]:
        with self._making_lock:
            if not self._makers:
                self._turn.enter_context(turn_at_making_pictures(folder))
            self._makers += 1
        try:
            yield
        finally:
            with self._making_lock:
                self._makers -= 1
                if not self._makers:
                    self._turn.close()


budget_in_use: ContextVar[MachineBudget | None] = ContextVar(
    "machine_budget", default=None
)


def room_for(need: int, processors: int = 1) -> AbstractContextManager[None]:
    budget = budget_in_use.get()
    return budget.holding(need, processors) if budget else nullcontext()


# Making pictures takes about twice the memory of drawing without, so the renders of a
# folder take turns at it.
@contextmanager
def turn_at_making_pictures(folder: Folder) -> Iterator[None]:
    lock = folder.state / "stamps/making-pictures.lock"
    with locked(lock, math.inf, while_waiting=tools.stop_if_asked):
        yield
