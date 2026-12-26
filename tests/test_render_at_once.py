import threading

import pytest
from helpers import build_two_shots
from test_health import LINUX_FILES, MAC_SYSCTL, Look
from test_render import folder, trip  # noqa: F401

from pocketmagpie import health, render, timing, tools
from pocketmagpie.state import is_locked, open_folder

GIB = 1024**3
SOON_SECONDS = 5


class Running:
    def __init__(self, budget, need, name, started):
        self.leave = threading.Event()
        self.inside = threading.Event()
        self.failed = None
        self.thread = threading.Thread(
            target=self.run, args=(budget, need, name, started), daemon=True
        )
        self.thread.start()

    def run(self, budget, need, name, started):
        try:
            with budget.holding(need):
                started.append(name)
                self.inside.set()
                self.leave.wait(SOON_SECONDS)
        except BaseException as error:  # noqa: BLE001
            self.failed = error

    def end(self):
        self.leave.set()
        self.thread.join(SOON_SECONDS)


def queued(budget, count):
    with budget.condition:
        assert budget.condition.wait_for(
            lambda: len(budget.waiting) == count, SOON_SECONDS
        )


def test_renders_run_together_while_their_needs_fit():
    budget, started = render.MachineBudget(10), []
    first = Running(budget, 4, "first", started)
    second = Running(budget, 6, "second", started)
    assert first.inside.wait(SOON_SECONDS)
    assert second.inside.wait(SOON_SECONDS)
    first.end()
    second.end()


def test_a_render_waits_until_its_need_fits():
    budget, started = render.MachineBudget(10), []
    first = Running(budget, 8, "first", started)
    assert first.inside.wait(SOON_SECONDS)
    second = Running(budget, 4, "second", started)
    queued(budget, 1)
    assert not second.inside.is_set()
    first.end()
    assert second.inside.wait(SOON_SECONDS)
    second.end()


def test_a_render_larger_than_the_budget_runs_alone():
    budget, started = render.MachineBudget(10), []
    large = Running(budget, 100, "large", started)
    assert large.inside.wait(SOON_SECONDS)
    small = Running(budget, 1, "small", started)
    queued(budget, 1)
    assert not small.inside.is_set()
    large.end()
    assert small.inside.wait(SOON_SECONDS)
    small.end()


def test_a_small_render_does_not_go_ahead_of_one_that_waits():
    budget, started = render.MachineBudget(10), []
    first = Running(budget, 6, "first", started)
    assert first.inside.wait(SOON_SECONDS)
    large = Running(budget, 6, "large", started)
    queued(budget, 1)
    small = Running(budget, 1, "small", started)
    queued(budget, 2)
    first.end()
    assert large.inside.wait(SOON_SECONDS)
    assert small.inside.wait(SOON_SECONDS)
    large.end()
    small.end()
    assert started == ["first", "large", "small"]


def test_a_waiting_render_ends_when_the_render_is_stopped():
    budget, stopped = render.MachineBudget(10), threading.Event()
    stopped.set()
    token = tools.stop.set(stopped)
    try:
        with budget.holding(10), pytest.raises(KeyboardInterrupt), budget.holding(1):
            pass
    finally:
        tools.stop.reset(token)


def test_a_waiting_render_does_not_start_once_another_has_failed():
    budget, started = render.MachineBudget(10), []
    first = Running(budget, 10, "first", started)
    assert first.inside.wait(SOON_SECONDS)
    second = Running(budget, 1, "second", started)
    queued(budget, 1)
    budget.close()
    second.thread.join(SOON_SECONDS)
    assert isinstance(second.failed, render.NotStarted)
    first.end()


def test_the_shots_of_one_render_take_the_turn_at_making_pictures_together(tmp_path):
    trip_folder = open_folder(tmp_path)
    budget = render.MachineBudget(10)
    lock = trip_folder.state / "stamps/making-pictures.lock"
    both = threading.Barrier(2, timeout=SOON_SECONDS)

    def making():
        with budget.making_pictures(trip_folder):
            both.wait()

    other = threading.Thread(target=making)
    other.start()
    making()
    other.join()
    assert not is_locked(lock)
    with budget.making_pictures(trip_folder):
        assert is_locked(lock)


def test_a_ffmpeg_needs_more_for_larger_clips_and_for_making_pictures():
    plain = render.memory_needed([(1920, 1080)], [])
    larger = render.memory_needed([(3840, 2160)], [])
    two = render.memory_needed([(3840, 2160)] * 2, [])
    made = render.memory_needed([(3840, 2160)], [timing.made_between(30, (3840, 2160))])
    slowed = [timing.on_reel_frames("PTS", 30, making=True, picture_size=(1080, 1920))]
    assert plain < larger < two
    assert plain < render.memory_needed([(3840, 2160)], slowed) < made


def test_a_ffmpeg_needs_more_for_a_picture_drawn_larger_than_its_clip():
    clip = [(1080, 1920)]
    as_large, larger = (
        render.memory_needed(clip, [f"zscale=w={wide}:h={high}:filter=lanczos"])
        for wide, high in ((1080, 1920), (4320, 7680))
    )
    assert as_large == render.memory_needed(clip, [])
    assert larger > as_large + 5 * GIB


@pytest.mark.parametrize(("renders", "part"), [(2, 4), (8, 1)])
def test_the_renders_that_run_at_once_share_the_memory(monkeypatch, renders, part):
    monkeypatch.setattr(health, "total_memory", lambda: 10 * GIB)
    assert render.budget_of_this_machine(renders) == part * GIB


def test_nothing_waits_for_memory_of_an_unknown_size(monkeypatch):
    monkeypatch.setattr(health, "total_memory", lambda: None)
    budget, started = render.MachineBudget(render.budget_of_this_machine(2)), []
    first = Running(budget, 100 * GIB, "first", started)
    second = Running(budget, 100 * GIB, "second", started)
    assert first.inside.wait(SOON_SECONDS)
    assert second.inside.wait(SOON_SECONDS)
    first.end()
    second.end()


def test_a_final_draws_shots_at_once(folder, monkeypatch):  # noqa: F811
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    monkeypatch.setattr(health, "total_memory", lambda: 64 * GIB)
    both = threading.Barrier(2, timeout=SOON_SECONDS)
    play_into, drawn = render._play_into, []

    def together(folder, output, *given):
        if len(drawn) < 2:
            drawn.append(output)
            both.wait()
        return play_into(folder, output, *given)

    monkeypatch.setattr(render, "_play_into", together)
    build_two_shots(folder, monkeypatch)
    render.render(folder, final=True)
    assert len(drawn) == 2


def test_the_memory_of_linux_is_what_the_machine_has():
    assert health.total_memory(Look(files=LINUX_FILES), mac=False) == 16000000 * 1024


@pytest.mark.parametrize(
    ("limit", "found"),
    [("4294967296\n", 4 * GIB), ("max\n", 16000000 * 1024)],
    ids=["a lower limit", "no limit"],
)
def test_a_container_may_have_less_memory_than_its_machine(limit, found):
    files = LINUX_FILES | {"/sys/fs/cgroup/memory.max": limit}
    assert health.total_memory(Look(files=files), mac=False) == found


def test_the_memory_of_a_mac_is_read_from_sysctl():
    look = Look(sysctl=MAC_SYSCTL | {"hw.memsize": f"{16 * GIB}\n"})
    assert health.total_memory(look, mac=True) == 16 * GIB
    assert health.total_memory(Look(sysctl={}), mac=True) is None
