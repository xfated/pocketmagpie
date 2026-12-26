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
        self._making_pictures = _SharedTurn()
        self._using_models = _SharedTurn()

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
        return not self._taken or (
            memory_taken + need <= self.memory and processors <= self._free_processors()
        )

    def _free_processors(self) -> float:
        return self.processors - sum(count for _, count in self._taken)

    def _processors_for(self, fewest: int, most: int) -> int:
        others_wait = len(self.waiting) > 1
        if others_wait:
            return fewest
        return int(max(fewest, min(most, self._free_processors())))

    @contextmanager
    def holding(
        self, need: int, processors: int = 1, most_processors: int = 1
    ) -> Iterator[int]:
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
                given = self._processors_for(processors, most_processors)
                self._taken.append((need, given))
            finally:
                self.waiting.remove(ticket)
                self.condition.notify_all()
        try:
            yield given
        finally:
            with self.condition:
                self._taken.remove((need, given))
                self.condition.notify_all()

    def making_pictures(self, folder: Folder) -> AbstractContextManager[None]:
        return self._making_pictures.shared(turn_at_making_pictures(folder))

    def using_models(
        self, turn: AbstractContextManager[None]
    ) -> AbstractContextManager[None]:
        return self._using_models.shared(turn)


class _SharedTurn:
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


budget_in_use: ContextVar[MachineBudget | None] = ContextVar(
    "machine_budget", default=None
)


def room_for(
    need: int, processors: int = 1, most_processors: int = 1
) -> AbstractContextManager[int | None]:
    budget = budget_in_use.get()
    if not budget:
        return nullcontext()
    return budget.holding(need, processors, most_processors)


def shared_turn_at_models(
    turn: AbstractContextManager[None],
) -> AbstractContextManager[None]:
    budget = budget_in_use.get()
    return budget.using_models(turn) if budget else turn


# Making pictures takes about twice the memory of drawing without, so the renders of a
# folder take turns at it.
@contextmanager
def turn_at_making_pictures(folder: Folder) -> Iterator[None]:
    lock = folder.state / "stamps/making-pictures.lock"
    with locked(lock, math.inf, while_waiting=tools.stop_if_asked):
        yield
