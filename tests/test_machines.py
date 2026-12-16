import json
import os
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from itertools import product

import pytest
from typer.testing import CliRunner

from pocketmagpie import machines, render
from pocketmagpie.assemble import Head, Revision
from pocketmagpie.cli import app
from pocketmagpie.machines import Approval, Job, Record
from pocketmagpie.outings import Outing, Outings, OutingSettings
from pocketmagpie.scan import Library
from pocketmagpie.state import UserError, activities, locked, open_folder

NOW = datetime.now().astimezone()


def test_every_move_is_allowed_or_refused():
    """These are the moves in section 3.9 of the README."""
    allowed = {
        "APPROVAL": "pending>approved pending>declined pending>expired approved>used "
        "approved>declined",
        "JOB": "queued>running queued>failed queued>cancelled running>done "
        "running>failed running>cancelled done>stale",
    }
    for name, text in allowed.items():
        pairs = {tuple(move.split(">")) for move in text.split()}
        states = {state for pair in pairs for state in pair}
        for old, new in product(states, states):
            record = Record(id="a", state=old, outing="day")
            try:
                assert record.move(getattr(machines, name), new).state == new
                done = True
            except machines.UserError:
                done = False
            assert done == ((old, new) in pairs), (name, old, new)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """An outing with a cut, whose renders are only counted."""
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    Library(files=[]).save(folder.state / "library.json")
    days = [
        Outing(id=id, label="", date="2027-03-04", files=[]) for id in ("day", "two")
    ]
    Outings(outings=days, ungrouped=[]).save(folder.state / "outings.json")
    cut(folder, "day", 1)
    cut(folder, "two", 1)
    (folder.root / "made").write_text("")

    def make(folder, outing, revision, name, check, *, final):
        check()
        path = folder.root / "made"
        path.write_text(path.read_text() + "f" if final else "d")
        return path, []

    monkeypatch.setattr(render, "_render", make)
    return folder


def cut(folder, outing, revision):
    head = Head(alternative="a", revision=revision)
    edits = folder.state / "outings" / outing / "edits"
    settings = OutingSettings(length=10 + revision)
    facts = {"parent": None, "command": "assemble", "settings": settings, "clips": []}
    Revision(**head.model_dump(), **facts).save(edits / f"a/r{revision:04}.json")
    head.save(edits / "head.json")


def pmag(*args, claude=False):
    env = {"PMAG_ACTOR": "claude"} if claude else {}
    return CliRunner().invoke(app, [*args], env=env)


def ask(outing="day"):
    """Claude renders the final. Returns the exit code and the waiting request."""
    result = pmag("render", outing, "--final", claude=True)
    waiting = json.loads(pmag("status", "--json").stdout)["approvals"]
    mine = [request["id"] for request in waiting if request["outing"] == outing]
    return result.exit_code, mine[0] if mine else None


def test_claude_renders_a_final_once_for_each_approval(folder):
    made = folder.root / "made"
    assert pmag("render", "day", claude=True).exit_code == 0  # A draft is free.
    made.write_text("")
    code, request = ask()
    assert (code, ask()) == (4, (4, request))  # The same request again.
    assert f"pmag approve {request}" in pmag("status").stdout

    refused = pmag("approve", request, claude=True)
    assert (refused.exit_code, ask()) == (4, (4, request))
    assert activities(folder)[-3].result.startswith("NeedsApproval")

    approved = json.loads(pmag("approve", request, "--json").stdout)
    assert (approved["state"], approved["actor"]) == ("approved", "you-terminal")
    code, other = ask("two")  # It is for one outing,
    assert code == 4
    cut(folder, "day", 2)
    assert ask()[0] == 4  # and for one cut.
    waiting = json.loads(pmag("status", "--json", claude=True).stdout)["approvals"]
    assert [(each["outing"], each["state"], each["revision"]) for each in waiting] == [
        ("day", "approved", 1),  # It can still be used, after an undo.
        ("day", "pending", 2),
        ("two", "pending", 1),
    ]
    assert made.read_text() == ""
    cut(folder, "day", 1)
    assert pmag("render", "day", "--final", claude=True).exit_code == 0
    assert made.read_text() == "f"
    lines = Approval.load_lines(folder.state / "approvals.jsonl")
    states = [(line.state, line.actor) for line in lines if line.id == request]
    assert states == [
        ("pending", "claude"),
        ("approved", "you-terminal"),
        ("used", "claude"),
    ]
    code, again = ask()  # It was used.
    assert (code, made.read_text(), again != request) == (4, "f", True)
    assert pmag("approve", request).exit_code == 1

    assert pmag("approve", again, "--decline").exit_code == 0
    assert "declined" in pmag("render", "day", "--final", claude=True).stderr
    assert "no request 'x'" in pmag("approve", "x").stderr
    assert pmag("render", "day", "--final").exit_code == 0  # You need no approval.
    pmag("approve", other)
    assert ask("two")[0] == 0


def test_an_approval_can_be_taken_back_until_it_is_used(folder):
    _, request = ask()
    pmag("approve", request)
    assert f"pmag approve {request} --decline" in pmag("status").stdout
    assert pmag("approve", request, "--decline", claude=True).exit_code == 4
    assert pmag("approve", request, "--decline").exit_code == 0
    refused = pmag("render", "day", "--final", claude=True)
    assert (refused.exit_code, "declined" in refused.stderr) == (4, True)
    assert (folder.root / "made").read_text() == ""

    _, other = ask("two")
    pmag("approve", other)
    log = folder.state / "approvals.jsonl"
    approved = Approval.load_lines(log)[-1]
    facts = approved.model_dump(include={"outing", "command", "revision", "inputs"})
    with ThreadPoolExecutor() as pool:  # Both at the same moment.
        with locked(folder.state / "stamps/approvals.lock"):
            back = pool.submit(machines.answer, folder, other, approve=False)
            use = pool.submit(machines.use_approval, folder, **facts)
            assert not wait([back, use], timeout=0.2).done
        assert sum(each.exception() is None for each in (back, use)) == 1

    Approval(**approved.model_dump() | {"state": "used"}).append(log)
    assert "has started" in pmag("approve", other, "--decline").stderr


def test_requests_expire_and_failed_renders_use_the_approval_up(folder, monkeypatch):
    _, request = ask()
    path = folder.state / "approvals.jsonl"
    old = Approval.load_lines(path)[0]
    day = {"asked": NOW - timedelta(hours=24)}
    path.write_text(old.model_copy(update=day).model_dump_json() + "\n")
    assert "expired" in pmag("approve", request).stderr
    code, newer = ask()
    assert (code, newer != request) == (4, True)
    pmag("approve", newer)

    def fail(*args, **options):
        # Nothing that was approved can change now.
        assert machines.is_locked(folder.state / "outings/day/stamps/edit.lock")
        raise OSError("full")

    with monkeypatch.context() as patch:
        patch.setattr(render, "_render", fail)
        assert ask()[0] == 1
    assert ask()[0] == 4


def test_claude_cannot_start_the_app(folder, monkeypatch):
    monkeypatch.setattr("pocketmagpie.cli.open_in_chrome", lambda url: None)
    assert "Claude can't start the app" in pmag("app", claude=True).stderr
    assert "PMAG_ACTOR" not in os.environ


def test_the_state_of_a_render(folder, monkeypatch):
    def states():
        found = json.loads(pmag("status", "--json").stdout)["jobs"]
        return [(job["outing"], job["step"], job["state"]) for job in found]

    seen = []

    def stop(*args, **options):
        seen.extend(states())
        raise KeyboardInterrupt

    assert states() == []
    pmag("render", "day")
    assert states() == [("day", "draft", "done")]
    cut(folder, "day", 2)
    assert states() == [("day", "draft", "stale")]
    with monkeypatch.context() as patch:
        patch.setattr(render, "_render", stop)
        pmag("render", "day")
        patch.setattr(render, "_render", lambda *_, **__: 1 / 0)
        pmag("render", "day", "--final")
    assert seen == [("day", "draft", "running")]
    assert states() == [("day", "draft", "cancelled"), ("day", "final", "failed")]
    assert "Last final of day: failed (ZeroDivisionError" in pmag("status").stdout

    # As after a crash.
    log, lock = (
        folder.state / "outings/day/jobs.jsonl",
        folder.state / "outings/day/stamps/render.lock",
    )
    Job(id="x", state="running", outing="day", step="final").append(log)
    assert states()[1] == ("day", "final", "failed")
    with locked(lock):
        assert states()[1] == ("day", "final", "running")
        Job(id="y", state="running", outing="day", step="draft").append(log)
        assert states() == [("day", "draft", "running"), ("day", "final", "failed")]
        Job(id="z", state="queued", outing="day", step="final").append(log)
        assert states()[1] == ("day", "final", "queued")
    past = NOW - timedelta(minutes=1)
    Job(id="z", state="queued", outing="day", step="final", at=past).append(log)
    assert states()[1] == ("day", "final", "failed")
    assert "interrupted" in pmag("status").stdout
    pmag("outings", "rename", "day", "lake")
    pmag("outings", "rename", "two", "day")
    assert {outing for outing, _, _ in states()} == {"lake"}

    def rename(lock):  # While the render waits for its turn.
        (folder.state / "outings/day").rename(folder.state / "outings/sea")
        raise UserError("It has a new name.")

    monkeypatch.setattr("pocketmagpie.machines.locked", rename)
    assert "It has a new name." in pmag("render", "day").stderr
    assert not (folder.state / "outings/day").exists()
    assert "There is no cut yet" in pmag("render", "day").stderr
