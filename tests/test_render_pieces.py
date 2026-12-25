import pytest
from helpers import build_two_shots, pmag
from test_render import folder, trip  # noqa: F401
from typer.testing import CliRunner

from pocketmagpie import machines, render
from pocketmagpie.cli import app
from pocketmagpie.tools import run_tool


@pytest.fixture
def two_shots(folder, monkeypatch):  # noqa: F811
    build_two_shots(folder, monkeypatch)
    return folder


def seen_at_the_join(monkeypatch, look):
    found = []

    def looking(*args, **options):
        if "join" in options:
            found.append(look())
        return run_tool(*args, **options)

    monkeypatch.setattr(render, "run_tool", looking)
    return found


def pieces(trip_folder, step):
    return machines.pieces_made(render.render_step(trip_folder, final=step == "final"))


@pytest.mark.parametrize("step", ["draft", "final"])
def test_a_running_render_says_how_many_of_its_pieces_are_made(
    two_shots, monkeypatch, step
):
    found = seen_at_the_join(monkeypatch, lambda: pieces(two_shots, step))
    pmag("render", f"--{step}")
    [made] = found
    assert (made.step, made.done, made.total) == (step, 2, 2)


def test_pieces_in_the_cache_count_as_made(two_shots, monkeypatch):
    pmag("render", "--draft")
    for video in two_shots.output.glob("*.mp4"):
        video.unlink()
    found = seen_at_the_join(monkeypatch, lambda: pieces(two_shots, "draft"))
    pmag("render", "--draft")
    assert [(made.done, made.total) for made in found] == [(2, 2)]


def test_a_piece_counts_only_once_it_is_made(two_shots, monkeypatch):
    seen = []
    play_into = render._play_into

    def looking(*args):
        seen.append(pieces(two_shots, "final").done)
        return play_into(*args)

    monkeypatch.setattr("os.cpu_count", lambda: 1)
    monkeypatch.setattr(render, "_play_into", looking)
    pmag("render", "--final")
    assert seen == [0, 1]


def test_no_count_is_left_once_the_render_has_ended(two_shots):
    pmag("render", "--draft")
    assert pieces(two_shots, "draft") is None


def test_status_shows_the_pieces_of_a_running_render(two_shots, monkeypatch):
    def both_statuses():
        shown = CliRunner().invoke(app, ["status"]).output
        return pmag("status")["pieces"], shown

    found = seen_at_the_join(monkeypatch, both_statuses)
    pmag("render", "--draft")
    [(listed, shown)] = found
    assert listed == {"step": "draft", "done": 2, "total": 2}
    assert "Last draft: running, 2 of 2 pieces" in shown


def leave_pieces(trip_folder):
    step = render.render_step(trip_folder, final=False)
    machines.PieceCount(step, 1).next_video(5)
    return step


def test_a_count_left_by_a_render_that_died_is_removed_as_the_next_starts(two_shots):
    step = leave_pieces(two_shots)
    with machines.counting_pieces(step, 1):
        assert machines.pieces_made(step) is None


def test_a_count_that_is_removed_while_it_is_read_is_none(two_shots, monkeypatch):
    step = leave_pieces(two_shots)
    load = machines.Pieces.load

    def removed_first(path):
        path.unlink()
        return load(path)

    monkeypatch.setattr(machines.Pieces, "load", removed_first)
    assert machines.pieces_made(step) is None
