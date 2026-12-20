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
from pocketmagpie.project import ProjectSettings
from pocketmagpie.scan import Library
from pocketmagpie.state import activities, locked, open_folder

NOW = datetime.now().astimezone()


def test_every_move_is_allowed_or_refused():
    """These are the moves in section 3.9 of the spec."""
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
            record = Record(id="a", state=old)
            try:
                assert record.move(getattr(machines, name), new).state == new
                done = True
            except machines.UserError:
                done = False
            assert done == ((old, new) in pairs), (name, old, new)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    Library(files=[]).save(folder.state / "library.json")
    cut(folder, 1)
    (folder.root / "made").write_text("")

    def make(folder, revision, name, check, *, final):
        check()
        path = folder.root / "made"
        path.write_text(path.read_text() + "f" if final else "d")
        return path, []

    monkeypatch.setattr(render, "render_cut", make)
    return folder


def cut(folder, revision):
    head = Head(alternative="a", revision=revision)
    edits = folder.state / "project/edits"
    settings = ProjectSettings(length=10 + revision)
    facts = {"parent": None, "command": "assemble", "settings": settings, "clips": []}
    Revision(**head.model_dump(), **facts).save(edits / f"a/r{revision:04}.json")
    head.save(edits / "head.json")


def pmag(*args, claude=False):
    env = {"PMAG_ACTOR": "claude"} if claude else {}
    return CliRunner().invoke(app, [*args], env=env)


def ask():
    result = pmag("render", "--final", claude=True)
    waiting = json.loads(pmag("status", "--json").stdout)["approvals"]
    asked = [request["id"] for request in waiting if request["state"] == "pending"]
    return result.exit_code, asked[0] if asked else None


def test_claude_renders_a_final_once_for_each_approval(folder):
    made = folder.root / "made"
    assert pmag("render", claude=True).exit_code == 0
    made.write_text("")
    code, request = ask()
    assert (code, ask()) == (4, (4, request))
    assert f"pmag approve {request}" in pmag("status").stdout

    refused = pmag("approve", request, claude=True)
    assert (refused.exit_code, ask()) == (4, (4, request))
    assert activities(folder)[-3].result.startswith("Claude can't answer requests")
    assert f"type /approve {request} in the pmag pane beside the chat" in refused.stderr

    approved = json.loads(pmag("approve", request, "--json").stdout)
    assert (approved["state"], approved["actor"]) == ("approved", "you-terminal")
    cut(folder, 2)
    code, other = ask()
    assert code == 4
    waiting = json.loads(pmag("status", "--json", claude=True).stdout)["approvals"]
    assert [(each["state"], each["revision"]) for each in waiting] == [
        ("approved", 1),
        ("pending", 2),
    ]
    assert made.read_text() == ""
    cut(folder, 1)
    assert pmag("render", "--final", claude=True).exit_code == 0
    assert made.read_text() == "f"
    lines = Approval.load_lines(folder.state / "approvals.jsonl")
    states = [(line.state, line.actor) for line in lines if line.id == request]
    assert states == [
        ("pending", "claude"),
        ("approved", "you-terminal"),
        ("used", "claude"),
    ]
    code, again = ask()
    assert (code, made.read_text(), again != request) == (4, "f", True)
    assert pmag("approve", request).exit_code == 1

    assert pmag("approve", again, "--decline").exit_code == 0
    assert "declined" in pmag("render", "--final", claude=True).stderr
    assert "no request 'x'" in pmag("approve", "x").stderr
    assert pmag("render", "--final").exit_code == 0
    pmag("approve", other)
    cut(folder, 2)
    assert ask()[0] == 0


def test_an_approval_can_be_taken_back_until_it_is_used(folder):
    _, request = ask()
    pmag("approve", request)
    assert f"pmag approve {request} --decline" in pmag("status").stdout
    assert pmag("approve", request, "--decline", claude=True).exit_code == 4
    assert pmag("approve", request, "--decline").exit_code == 0
    refused = pmag("render", "--final", claude=True)
    assert (refused.exit_code, "declined" in refused.stderr) == (4, True)
    assert (folder.root / "made").read_text() == ""

    cut(folder, 2)
    _, other = ask()
    pmag("approve", other)
    log = folder.state / "approvals.jsonl"
    approved = Approval.load_lines(log)[-1]
    facts = approved.model_dump(include={"command", "revision", "inputs"})
    with ThreadPoolExecutor() as pool:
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
        assert machines.is_locked(folder.state / "project/stamps/edit.lock")
        raise OSError("full")

    with monkeypatch.context() as patch:
        patch.setattr(render, "render_cut", fail)
        assert ask()[0] == 1
    assert ask()[0] == 4


def test_claude_cannot_start_the_app(folder, monkeypatch):
    monkeypatch.setattr("pocketmagpie.cli.open_page", lambda url: True)
    assert "Claude can't start the app" in pmag("app", claude=True).stderr
    assert "PMAG_ACTOR" not in os.environ


def test_the_state_of_a_render(folder, monkeypatch):
    def states():
        found = json.loads(pmag("status", "--json").stdout)["jobs"]
        return [(job["step"], job["state"]) for job in found]

    seen = []

    def stop(*args, **options):
        seen.extend(states())
        raise KeyboardInterrupt

    assert states() == []
    pmag("render")
    assert states() == [("draft", "done")]
    cut(folder, 2)
    assert states() == [("draft", "stale")]
    with monkeypatch.context() as patch:
        patch.setattr(render, "render_cut", stop)
        pmag("render")
        patch.setattr(render, "render_cut", lambda *_, **__: 1 / 0)
        pmag("render", "--final")
    assert seen == [("draft", "running")]
    assert states() == [("draft", "cancelled"), ("final", "failed")]
    assert "Last final: failed (ZeroDivisionError" in pmag("status").stdout

    log, lock = (
        folder.state / "project/jobs.jsonl",
        folder.state / "project/stamps/render.lock",
    )
    Job(id="x", state="running", step="final").append(log)
    assert states()[1] == ("final", "failed")
    with locked(lock):
        assert states()[1] == ("final", "running")
        Job(id="y", state="running", step="draft").append(log)
        assert states() == [("draft", "running"), ("final", "failed")]
        Job(id="z", state="queued", step="final").append(log)
        assert states()[1] == ("final", "queued")
    past = NOW - timedelta(minutes=1)
    Job(id="z", state="queued", step="final", at=past).append(log)
    assert states()[1] == ("final", "failed")
    assert "interrupted" in pmag("status").stdout
