import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from helpers import build_two_shots, pmag, save_fake_cutouts
from test_health import LINUX_FILES, MAC_SYSCTL, Look
from test_render import folder, trip  # noqa: F401
from typer.testing import CliRunner

from pocketmagpie import (
    cell_edges,
    collage,
    cutout_checks,
    cutouts,
    effects,
    health,
    machine_budget,
    render,
    timing,
    tools,
)
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.layers import cached_layer, one_opencv_thread, text
from pocketmagpie.machine_budget import (
    MachineBudget,
    NotStarted,
    budget_in_use,
    budget_of_this_machine,
)
from pocketmagpie.proxies import clips, ready_proxy
from pocketmagpie.scan import read_video
from pocketmagpie.state import HealthSettings, UserError, is_locked, open_folder

MIB = 1024**2
GIB = 1024**3
SOON_SECONDS = 5


class Running:
    def __init__(self, budget, need, name, started, processors=1):
        self.leave = threading.Event()
        self.inside = threading.Event()
        self.failed = None
        self.thread = threading.Thread(
            target=self.run,
            args=(budget, need, name, started, processors),
            daemon=True,
        )
        self.thread.start()

    def run(self, budget, need, name, started, processors):
        try:
            with budget.holding(need, processors):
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
    budget, started = MachineBudget(10), []
    first = Running(budget, 4, "first", started)
    second = Running(budget, 6, "second", started)
    assert first.inside.wait(SOON_SECONDS)
    assert second.inside.wait(SOON_SECONDS)
    first.end()
    second.end()


def test_a_render_waits_until_its_need_fits():
    budget, started = MachineBudget(10), []
    first = Running(budget, 8, "first", started)
    assert first.inside.wait(SOON_SECONDS)
    second = Running(budget, 4, "second", started)
    queued(budget, 1)
    assert not second.inside.is_set()
    first.end()
    assert second.inside.wait(SOON_SECONDS)
    second.end()


def test_a_render_larger_than_the_budget_runs_alone():
    budget, started = MachineBudget(10), []
    large = Running(budget, 100, "large", started)
    assert large.inside.wait(SOON_SECONDS)
    small = Running(budget, 1, "small", started)
    queued(budget, 1)
    assert not small.inside.is_set()
    large.end()
    assert small.inside.wait(SOON_SECONDS)
    small.end()


def test_a_small_render_does_not_go_ahead_of_one_that_waits():
    budget, started = MachineBudget(10), []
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
    budget, stopped = MachineBudget(10), threading.Event()
    token = tools.stop.set(stopped)
    try:
        with budget.holding(10), pytest.raises(KeyboardInterrupt):
            stopped.set()
            with budget.holding(1):
                pass
    finally:
        tools.stop.reset(token)


def test_a_waiting_render_does_not_start_once_another_has_failed():
    budget, started = MachineBudget(10), []
    first = Running(budget, 10, "first", started)
    assert first.inside.wait(SOON_SECONDS)
    second = Running(budget, 1, "second", started)
    queued(budget, 1)
    budget.close()
    second.thread.join(SOON_SECONDS)
    assert isinstance(second.failed, NotStarted)
    first.end()


def test_the_shots_of_one_render_take_the_turn_at_making_pictures_together(tmp_path):
    trip_folder = open_folder(tmp_path)
    budget = MachineBudget(10)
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


def test_a_ffmpeg_needs_less_for_a_small_picture_than_for_a_film_or_a_large_one(
    tmp_path,
):
    clip = [(1280, 1280)]
    on = effects.Canvas(1280, 1280, 30, 0, 0.5, tmp_path, 0, 15, "cell")
    soft = collage.Cell.model_validate(
        {"shot": "s", "file": "f", "in": 0, "out": 1, "lands": 0, "soft": 0.02}
    )

    def opened(chain):
        return render.memory_needed(clip, [";".join([chain] * 150)])

    def window(size, held):
        box = collage.Pixels(0, 0, *size)
        return collage.cell_chain(on, tmp_path / "made.mov", box, "w", is_picture=held)

    film = opened(window((328, 264), held=False))
    assert film > render.memory_needed(clip, []) + GIB
    for drawn in (
        lambda size: window(size, held=True),
        lambda size: cell_edges.cell_edge(on, soft, size, 1, None),
    ):
        small, large = (opened(drawn(size)) for size in ((328, 264), (1280, 1280)))
        assert render.memory_needed(clip, []) + 150 * 4 * MIB < small < film
        assert large > render.memory_needed(clip, []) + 150 * 41 * MIB
    assert opened("movie=film,loop=loop=-1:size=1") == film
    edge = cell_edges.cell_edge(on, soft, (420, 420), 1, None)
    for made, zoomed, measured in (
        ((1800, 115), 1, 71),
        ((420, 420), 1, 13.6),
        ((440, 470), 1.4, 10.9),
    ):
        turned = collage.moving_chain(
            on,
            tmp_path / "made.mov",
            collage.Pixels(0, 0, *made),
            (round(made[0] * zoomed), round(made[1] * zoomed)),
            zoomed,
            (0.5, 0.5),
            "w",
            edge=edge,
            turn=45 if zoomed == 1 else 0,
            is_picture=True,
        )
        needed = render.memory_needed(clip, [turned])
        assert needed > render.memory_needed(clip, []) + measured * MIB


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
    assert budget_of_this_machine(renders) == part * GIB


def test_nothing_waits_for_memory_of_an_unknown_size(monkeypatch):
    monkeypatch.setattr(health, "total_memory", lambda: None)
    budget, started = MachineBudget(budget_of_this_machine(2)), []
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


def test_shots_looked_at_are_prepared_at_once(folder, monkeypatch):  # noqa: F811
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    both = threading.Barrier(2, timeout=SOON_SECONDS)
    stills_of_piece = render._stills_of_piece

    def together(*given):
        both.wait()
        return stills_of_piece(*given)

    monkeypatch.setattr(render, "_stills_of_piece", together)
    build_two_shots(folder, monkeypatch)
    one_of_each_shot = [5, 25]
    stills = render.reel_frames(
        folder, load_revision(folder), "reels_vertical", one_of_each_shot
    )
    assert sorted(stills) == one_of_each_shot


def test_a_missing_cut_out_lets_the_other_shots_be_saved(
    folder,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr("os.cpu_count", lambda: 1)
    build_two_shots(folder, monkeypatch)
    stills_of_piece, play_into = render._stills_of_piece, render._play_into
    asked_for = []

    def second_has_no_cut_out(reel_plan, number, *given):
        if number == 1:
            raise cutouts.CutoutNotReady("c002 has no cut-out")
        stills = stills_of_piece(reel_plan, number, *given)
        asked_for.extend(each.video for each in stills.values())
        return stills

    def slowly(*given):
        time.sleep(0.5)
        return play_into(*given)

    monkeypatch.setattr(render, "_stills_of_piece", second_has_no_cut_out)
    monkeypatch.setattr(render, "_play_into", slowly)
    two_of_the_first_shot = [3, 12]
    with pytest.raises(cutouts.CutoutNotReady):
        render.reel_frames(
            folder,
            load_revision(folder),
            "reels_vertical",
            [*two_of_the_first_shot, 25],
        )
    assert len(set(asked_for)) == 2
    assert all(video.exists() for video in asked_for)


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


def test_a_render_waits_until_processors_are_free():
    budget, started = MachineBudget(math.inf, processors=4), []
    first = Running(budget, 1, "first", started, processors=3)
    assert first.inside.wait(SOON_SECONDS)
    second = Running(budget, 1, "second", started, processors=2)
    queued(budget, 1)
    assert not second.inside.is_set()
    first.end()
    assert second.inside.wait(SOON_SECONDS)
    second.end()


@pytest.fixture
def while_rendering():
    reset = budget_in_use.set(MachineBudget(math.inf))
    yield
    budget_in_use.reset(reset)


@pytest.fixture
def longer_cut_out_gone(monkeypatch):
    monkeypatch.setattr(cutout_checks, "some_judged_good_is_gone", lambda _: True)


@pytest.fixture
def no_cut_out_gone(monkeypatch):
    monkeypatch.setattr(cutout_checks, "some_judged_good_is_gone", lambda _: False)


def prepared_at_once(*parts):
    return render._prepared_at_once([render._Part(each, 1) for each in parts])


def turn_at_cut_outs():
    return cutouts._turn.get()(None)


def test_cut_outs_follow_the_reel_when_a_longer_one_has_to_be_made_again(
    while_rendering, longer_cut_out_gone
):
    made = []
    later_asks = threading.Event()

    def earlier():
        assert later_asks.wait(SOON_SECONDS)
        with turn_at_cut_outs():
            made.append("earlier")
        return Path("earlier")

    def later():
        later_asks.set()
        with turn_at_cut_outs():
            made.append("later")
        return Path("later")

    with prepared_at_once(earlier, later) as prepared:
        assert [path_of() for path_of in prepared] == [Path("earlier"), Path("later")]
    assert made == ["earlier", "later"]


def test_cut_outs_to_judge_are_listed_in_the_order_of_the_reel(while_rendering):
    second_is_noted = threading.Event()

    def first():
        assert second_is_noted.wait(SOON_SECONDS)
        cutouts.note_unjudged({"first": None})
        return Path("first")

    def second():
        cutouts.note_unjudged({"second": None})
        second_is_noted.set()
        return Path("second")

    with (
        cutouts.made_when_missing() as unjudged,
        prepared_at_once(first, second) as prepared,
    ):
        for path_of in prepared:
            path_of()
    assert list(unjudged) == ["first", "second"]


def test_two_shots_with_the_same_layer_draw_it_once(tmp_path):
    drawn = []

    def frames():
        drawn.append("drawn")
        yield bytes(16 * 16)

    def layer(_):
        return cached_layer("dot", "same", frames(), (16, 16), 30, tmp_path / "cache")

    with ThreadPoolExecutor(4) as threads:
        [layer_file] = set(threads.map(layer, range(4)))
    assert layer_file.exists()
    assert drawn == ["drawn"]


def test_parts_that_wait_for_a_cut_out_leave_their_place_to_others(
    while_rendering, no_cut_out_gone, monkeypatch
):
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    last_ran = threading.Event()
    last_ran_meanwhile = []

    def cuts_out():
        with turn_at_cut_outs():
            last_ran_meanwhile.append(last_ran.wait(SOON_SECONDS))
        return Path("cut out")

    def last():
        last_ran.set()
        return Path("last")

    with prepared_at_once(cuts_out, cuts_out, last) as prepared:
        for path_of in prepared:
            path_of()
    assert last_ran_meanwhile == [True, True]


def test_after_a_failed_shot_no_other_starts_its_cut_out(
    while_rendering, longer_cut_out_gone
):
    made = []

    def fails():
        raise ValueError("this shot can't be drawn")

    def cuts_out():
        with turn_at_cut_outs():
            made.append("cut out")
        return Path("cut out")

    with (
        pytest.raises(ValueError, match="can't be drawn"),
        prepared_at_once(fails, cuts_out) as prepared,
    ):
        for path_of in prepared:
            path_of()
    assert made == []


def test_a_part_that_waits_for_a_place_does_not_start_after_a_failure(
    while_rendering, monkeypatch
):
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    prepared_parts = []

    def fails():
        raise ValueError("this shot can't be drawn")

    def slow(number):
        threading.Event().wait(0.2)
        prepared_parts.append(number)
        return Path("slow")

    parts = [fails, *(partial(slow, number) for number in range(5))]
    with (
        pytest.raises(ValueError, match="can't be drawn"),
        prepared_at_once(*parts) as prepared,
    ):
        for path_of in prepared:
            path_of()
    assert len(prepared_parts) <= 1


def test_a_closed_budget_starts_nothing_even_with_room():
    budget = MachineBudget(10)
    budget.close()
    with pytest.raises(NotStarted), budget.holding(1):
        pass


def test_opencv_gets_its_threads_back_after_the_last_of_two_paintings():
    before = cv2.getNumThreads()
    with one_opencv_thread():
        with one_opencv_thread():
            assert cv2.getNumThreads() == 1
        assert cv2.getNumThreads() == 1
    assert cv2.getNumThreads() == before


def test_two_cut_outs_are_made_at_once(while_rendering, no_cut_out_gone, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    both = threading.Barrier(2, timeout=SOON_SECONDS)

    def cuts_out():
        with turn_at_cut_outs():
            both.wait()
        return Path("cut out")

    with prepared_at_once(cuts_out, cuts_out) as prepared:
        assert [path_of() for path_of in prepared] == [Path("cut out")] * 2


def test_two_processors_can_be_the_halves_of_one_core(tmp_path, monkeypatch):
    monkeypatch.setattr(machine_budget, "CORES", tmp_path)
    for number, halves in enumerate(["05", "0a", "05", "0a"]):
        topology = tmp_path / f"cpu{number}/topology"
        topology.mkdir(parents=True)
        (topology / "thread_siblings").write_text(halves)
    assert machine_budget.cores_of_this_machine() == 2


def test_a_machine_that_hides_its_cores_counts_its_processors(tmp_path, monkeypatch):
    monkeypatch.setattr(machine_budget, "CORES", tmp_path)
    monkeypatch.setattr(os, "cpu_count", lambda: 6)
    assert machine_budget.cores_of_this_machine() == 6


def test_models_of_one_render_share_the_turn_at_models():
    entered = []

    @contextmanager
    def turn(_):
        entered.append("entered")
        yield
        entered.append("left")

    budget = MachineBudget(math.inf)
    with budget.using_models(turn), budget.using_models(turn):
        assert entered == ["entered"]
    assert entered == ["entered", "left"]


def test_a_failure_ends_the_parts_before_it_and_is_the_error_shown(while_rendering):
    def drawn_later():
        budget = budget_in_use.get()
        while True:
            with budget.holding(1):
                threading.Event().wait(0.01)

    def fails():
        raise ValueError("this shot can't be drawn")

    with (
        pytest.raises(ValueError, match="can't be drawn"),
        prepared_at_once(drawn_later, fails) as prepared,
    ):
        for path_of in prepared:
            path_of()


def test_the_longest_parts_are_prepared_first(while_rendering, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    order = []

    def part(frames):
        def prepare():
            order.append(frames)
            return Path(str(frames))

        return render._Part(prepare, frames)

    parts = [part(frames) for frames in (5, 90, 30)]
    with render._prepared_at_once(parts) as prepared:
        segments = [path_of() for path_of in prepared]
    assert order == [90, 30, 5]
    assert segments == [Path("5"), Path("90"), Path("30")]


def test_a_model_that_waits_for_memory_ends_after_a_failure(
    while_rendering, monkeypatch
):
    monkeypatch.setattr(health, "_reason", lambda *_: "other apps use it")
    budget_in_use.get().close()
    with pytest.raises(NotStarted):
        health.wait_for_room(
            "a model",
            HealthSettings(check_seconds=1, give_up_seconds=2),
            refuse_if_ending=machine_budget.refuse_if_the_render_ends,
        )


def titled(words, **more):
    look = {"words": words, "font": "Anton", "size": 0.09, "colour": "white"}
    settings = look | more
    return {"effect": "text", "from": 0, "to": 0.5, "settings": settings}


def test_two_titles_of_one_shot_are_drawn_at_once(
    folder,  # noqa: F811
    monkeypatch,
    drawn,
):
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    monkeypatch.setattr(health, "total_memory", lambda: 64 * GIB)
    both = threading.Barrier(2, timeout=SOON_SECONDS)
    draw = text._render

    def together(*given):
        both.wait()
        return draw(*given)

    monkeypatch.setattr(text, "_render", together)
    build_two_shots(folder, monkeypatch, effects=[titled("one"), titled("two")])
    pmag("render", "--draft")
    assert len(drawn) == 2


def test_no_layer_that_needs_a_cut_out_is_made_ahead(tmp_path, drawn):
    asked = []
    at = {"at": [0.5, 0.5]}
    uses = [
        {"effect": "trace", "settings": {"around": at}},
        {"effect": "magpie", "settings": {}},
        {"effect": "erase", "settings": {"object": at}},
        titled("one", object=at),
    ]
    canvas = effects.Canvas(
        *(180, 320, 30, 0, 0.5, tmp_path / "cache", 0, 15, "effect0"),
        matte_of=asked.append,
        objects=asked.append,
        scenery=asked.append,
        plate_of=lambda *_: asked.append("plate"),
    )
    canvases = [
        (effects.Use.model_validate({"from": 0, "to": 0.5} | use), canvas)
        for use in uses
    ]
    shoot = SimpleNamespace(layer_turns=threading.BoundedSemaphore(1))

    render.Shoot._make_layers_ahead(shoot, [], canvases)

    assert asked == []
    [title] = (tmp_path / "cache").glob("*.mov")
    assert title.name.startswith("text-")


def proxy_of(trip_folder, clip):
    [file] = [each for each in clips(trip_folder) if each.clip == clip]
    return read_video(ready_proxy(trip_folder, file))


def test_cut_outs_are_asked_for_by_the_shots_thread_in_the_order_of_the_reel(
    folder,  # noqa: F811
    monkeypatch,
    longer_cut_out_gone,
):
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    monkeypatch.setattr(health, "total_memory", lambda: 64 * GIB)
    asked, drawing = [], set()
    draw = render.Shoot._drawn

    def noted(*given, **more):
        drawing.add(threading.current_thread())
        return draw(*given, **more)

    def cut_out(folder, clip, start, end, target, *_):
        asked.append((clip, threading.current_thread()))
        proxy = proxy_of(folder, clip)
        shape = proxy.height, proxy.width
        found = np.zeros(shape, bool)
        found[shape[0] // 3 : -shape[0] // 3, shape[1] // 3 : -shape[1] // 3] = True
        save_fake_cutouts(
            folder, clip, start, end, target.of, target.at, shape, lambda _: found
        )

    monkeypatch.setattr(render.Shoot, "_drawn", noted)
    monkeypatch.setattr(cutouts, "clip_cutouts", cut_out)
    at = {"at": [0.5, 0.5]}
    window = {"clip": "c002", "in": 0, "lands": 0, "object": at}
    window["box"] = {"x": 0.5, "y": 0.25, "width": 0.4, "height": 0.3}
    collage = {"from": 0, "to": 0.5, "behind": at, "cells": [window]}
    traced = {"effect": "trace", "from": 0.6, "to": 1.0, "settings": {"around": at}}
    build_two_shots(folder, monkeypatch, collages=[collage], effects=[traced])

    pmag("draft")

    assert [clip for clip, _ in asked] == ["c002", "c001", "c002"]
    assert {thread for _, thread in asked} <= drawing


def test_after_a_title_fails_the_waiting_ones_are_not_drawn(
    folder,  # noqa: F811
    monkeypatch,
    drawn,
):
    monkeypatch.setattr("os.cpu_count", lambda: 2)
    monkeypatch.setattr(health, "total_memory", lambda: 64 * GIB)
    tried = []

    def failing(*_):
        raise UserError("the title could not be drawn")

    monkeypatch.setattr(text, "_render", lambda *_: tried.append(1))
    monkeypatch.setattr(text, "_check", failing)
    words = ["one", "two", "three", "four", "five", "six"]
    build_two_shots(folder, monkeypatch, effects=[titled(each) for each in words])

    result = CliRunner().invoke(app, ["render", "--draft"])

    assert result.exit_code != 0
    assert "the title could not be drawn" in result.stderr
    assert len(tried) == 1
