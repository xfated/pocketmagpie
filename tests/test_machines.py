import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from pocketmagpie import health, machines, pipeline, render, state, tools, workflows
from pocketmagpie.assemble import Head, Revision
from pocketmagpie.cli import app
from pocketmagpie.machines import Approval, Job, Record, cancellable
from pocketmagpie.project import ProjectSettings
from pocketmagpie.scan import Library
from pocketmagpie.state import (
    Busy,
    Folder,
    FolderSettings,
    activities,
    is_locked,
    locked,
    open_folder,
)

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
    Library(files=[]).save(folder.analysis / "library.json")
    cut(folder, 1)
    (folder.root / "made").write_text("")

    def make(folder, revision, name, check, *, final, count):
        check()
        assert is_locked(folder.artifacts / "stamps/edit.lock") == final
        path = folder.root / "made"
        path.write_text(path.read_text() + "f" if final else "d")
        return path, []

    monkeypatch.setattr(render, "render_cut", make)
    return folder


def cut(folder, revision):
    head = Head(alternative="a", revision=revision)
    edits = folder.artifacts / "edits"
    settings = ProjectSettings(length=10 + revision)
    facts = {"parent": None, "command": "assemble", "settings": settings, "clips": []}
    Revision(**head.model_dump(), **facts).save(edits / f"a/r{revision:04}.json")
    head.save(edits / "head.json")


def pmag(*args, claude=False):
    env = {"PMAG_ACTOR": "claude"} if claude else {}
    return CliRunner().invoke(app, [*args], env=env)


def use(folder, sound="1"):
    with patch.dict(os.environ, {"PMAG_ACTOR": "claude"}):
        request = machines.check_approval(
            folder,
            command="sounds get",
            revision=machines.current_revision(folder),
            inputs=f"openverse:{sound}",
        )
        machines.mark_used(folder, request)


def ask(folder, sound="1"):
    with pytest.raises(machines.NeedsApproval):
        use(folder, sound)
    return machines.approvals(folder)[-1].id


def test_claude_renders_a_final_without_asking_and_names_the_revision(folder):
    made = folder.root / "made"
    first = pmag("render", "--final", claude=True)
    assert (first.exit_code, made.read_text()) == (0, "f")
    assert "revision 1" in first.stdout
    assert "checked" not in first.stdout
    cut(folder, 2)
    assert "revision 2" in pmag("render", "--final", claude=True).stdout


def test_an_old_request_to_render_a_final_is_not_listed(folder):
    old = Approval(
        id="old",
        state="approved",
        asked=NOW,
        command="render --final",
        revision=1,
        inputs="x",
    )
    old.append(folder.state / "approvals.jsonl")
    assert machines.approvals(folder) == []
    assert json.loads(pmag("status", "--json").stdout)["approvals"] == []


def test_a_sound_download_is_approved_once_or_declined(folder):
    request = ask(folder)
    assert ask(folder) == request
    assert f"pmag approve {request}" in pmag("status").stdout

    refused = pmag("approve", request, claude=True)
    assert (refused.exit_code, ask(folder)) == (4, request)
    assert activities(folder)[-1].result.startswith("Claude can't answer requests")
    assert f"type /approve {request} in the pmag pane beside the chat" in refused.stderr

    approved = json.loads(pmag("approve", request, "--json").stdout)
    assert (approved["state"], approved["actor"]) == ("approved", "you-terminal")
    waiting = json.loads(pmag("status", "--json", claude=True).stdout)["approvals"]
    assert [(each["state"], each["inputs"]) for each in waiting] == [
        ("approved", "openverse:1")
    ]
    use(folder)
    lines = Approval.load_lines(folder.state / "approvals.jsonl")
    states = [(line.state, line.actor) for line in lines if line.id == request]
    assert states == [
        ("pending", "claude"),
        ("approved", "you-terminal"),
        ("used", "claude"),
    ]
    again = ask(folder)
    assert again != request
    assert pmag("approve", request).exit_code == 1

    assert pmag("approve", again, "--decline").exit_code == 0
    assert ask(folder) == again
    assert "no request 'x'" in pmag("approve", "x").stderr


def test_an_approval_can_be_taken_back_until_it_is_used(folder):
    request = ask(folder)
    pmag("approve", request)
    assert f"pmag approve {request} --decline" in pmag("status").stdout
    assert pmag("approve", request, "--decline", claude=True).exit_code == 4
    assert pmag("approve", request, "--decline").exit_code == 0
    with pytest.raises(machines.NeedsApproval, match="declined"):
        use(folder)

    other = ask(folder, "2")
    pmag("approve", other)
    log = folder.state / "approvals.jsonl"
    approved = Approval.load_lines(log)[-1]
    with ThreadPoolExecutor() as pool:
        with locked(folder.state / "stamps/approvals.lock"):
            back = pool.submit(machines.answer, folder, other, approve=False)
            taken = pool.submit(use, folder, "2")
            assert not wait([back, taken], timeout=0.2).done
        assert sum(each.exception() is None for each in (back, taken)) == 1

    Approval(**approved.model_dump() | {"state": "used"}).append(log)
    assert "download has started" in pmag("approve", other, "--decline").stderr


def test_requests_expire(folder):
    request = ask(folder)
    path = folder.state / "approvals.jsonl"
    old = Approval.load_lines(path)[0]
    day = {"asked": NOW - timedelta(hours=24)}
    path.write_text(old.model_copy(update=day).model_dump_json() + "\n")
    assert "expired" in pmag("approve", request).stderr
    assert ask(folder) != request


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
        folder.artifacts / "jobs.jsonl",
        folder.artifacts / "stamps/render.lock",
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

    def append(id, step, state):
        Job(id=id, state=state, step=step).append(log)

    def final_states():
        return [state for step, state in states() if step == "final"]

    append("newer", "draft", "queued")
    append("newer", "draft", "done")
    assert final_states() == ["failed"]
    append("overlapping", "draft", "queued")
    append("save", "final", "failed")
    append("overlapping", "draft", "done")
    assert final_states() == ["failed"]
    append("later", "draft", "queued")
    assert final_states() == ["failed"]
    append("later", "draft", "done")
    append("last", "draft", "failed")
    assert states() == [("draft", "failed")]
    assert "Last final" not in pmag("status").stdout
    append("saved", "final", "queued")
    append("saved", "final", "done")
    assert states()[0] == ("draft", "failed")
    append("stopped", "final", "cancelled")
    append("latest", "draft", "done")
    assert final_states() == ["cancelled"]


def sleeping(seconds):
    tools._run("sleep", ["/bin/sleep", str(seconds)], 120)


def wait_for(path):
    while not path.exists():
        time.sleep(0.01)


def rendering_with(monkeypatch, work):
    started = threading.Event()
    make = render.render_cut

    def render_cut(*args, **kwargs):
        started.set()
        work()
        return make(*args, **kwargs)

    monkeypatch.setattr(render, "render_cut", render_cut)
    return started, make


def cancel(*args):
    return pmag("render", "--cancel", *args, "--json", claude=True)


def jobs(folder):
    lines = Job.load_lines(folder.artifacts / "jobs.jsonl")
    return list({line.id: line.state for line in lines}.values())


@pytest.mark.parametrize("final", [False, True])
def test_cancel_ends_a_running_render_and_the_next_one_works(
    folder, monkeypatch, final
):
    render.render(folder, final=False)
    started, make = rendering_with(monkeypatch, lambda: sleeping(60))
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render.render, folder, final=final)
        assert started.wait(5)
        found = cancel()
        step = "final" if final else "draft"
        assert json.loads(found.stdout) == {"cancelled": True, "step": step}
        with pytest.raises(machines.UserError, match="was cancelled. Fix: pmag render"):
            running.result(5)
    assert jobs(folder) == ["done", "cancelled"]
    assert (folder.root / "made").read_text() == "d"

    def next_render(*args, **kwargs):
        sleeping(0.5)
        return make(*args, **kwargs)

    monkeypatch.setattr(render, "render_cut", next_render)
    render.render(folder, final=True)
    assert (folder.root / "made").read_text() == "df"


def test_cancel_ends_a_running_render_and_one_that_waits_for_it(folder, monkeypatch):
    started, _ = rendering_with(monkeypatch, lambda: sleeping(60))
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render.render, folder, final=True)
        assert started.wait(5)
        waiting = pool.submit(render.render, folder, final=False)
        end = time.monotonic() + 5
        while jobs(folder) != ["running", "queued"]:
            assert time.monotonic() < end
            time.sleep(0.01)
        found = machines.cancel_render(folder.artifacts / "stamps")
        assert found == (True, "final", "The final render was cancelled.")
        for each in (running, waiting):
            with pytest.raises(machines.UserError, match="was cancelled"):
                each.result(0.5)
    assert jobs(folder) == ["cancelled", "cancelled"]


def test_cancelling_leaves_the_render_of_another_workflow_running(folder, monkeypatch):
    started, _ = rendering_with(monkeypatch, lambda: sleeping(60))
    workflows.new_workflow(folder.root, "Grand", copy=False, chat_running=False)
    grand = Folder(folder.root, "grand")
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render.render, folder, final=True)
        assert started.wait(5)
        found = machines.cancel_render(grand.artifacts / "stamps")
        assert found.words == machines.NOTHING_RENDERS
        assert jobs(folder) == ["running"]
        assert machines.cancel_render(folder.artifacts / "stamps").cancelled
        with pytest.raises(machines.UserError, match="was cancelled"):
            running.result(0.5)


@pytest.fixture
def one_render_at_once(folder):
    asked = {"health": {"renders_at_once": 1}}
    FolderSettings.model_validate(asked).save(folder.state / "folder.json")


@pytest.mark.parametrize("final", [False, True])
def test_two_workflows_render_at_once_and_a_third_waits(folder, monkeypatch, final):
    monkeypatch.setattr(machines, "OTHER_WORKFLOWS_PATIENCE_SECONDS", 0.2)
    places = [folder]
    for name in ("Grand", "Quiet"):
        workflows.new_workflow(folder.root, name, copy=True, chat_running=False)
        places.append(Folder(folder.root, name.lower()))
    together = threading.Barrier(3, timeout=10)

    def meet():
        together.wait()
        together.wait()

    rendering_with(monkeypatch, meet)
    with ThreadPoolExecutor() as pool:
        running = [pool.submit(render.render, each, final=final) for each in places[:2]]
        together.wait()
        with pytest.raises(Busy, match="still running"):
            render.render(places[2], final=False)
        together.wait()
        assert all(each.result(30).files for each in running)
    assert [jobs(each) for each in places] == [["done"], ["done"], ["refused"]]


@pytest.mark.usefixtures("one_render_at_once")
def test_a_draft_waits_for_the_render_of_another_workflow(folder, monkeypatch):
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    monkeypatch.setattr(machines, "PATIENCE", 0.1)
    workflows.new_workflow(folder.root, "Grand", copy=True, chat_running=False)
    grand = Folder(folder.root, "grand")
    started, _ = rendering_with(monkeypatch, lambda: sleeping(1))
    with ThreadPoolExecutor() as pool:
        first = pool.submit(render.render, folder, final=False)
        assert started.wait(5)
        second = pool.submit(render.render, grand, final=False)
        time.sleep(0.5)
        assert machines.last_job(render.render_step(grand, final=False)).state == (
            "queued"
        )
        assert first.result(30).files
        assert second.result(30).files


@pytest.mark.usefixtures("one_render_at_once")
def test_a_draft_that_waits_for_another_workflow_can_be_cancelled(folder, monkeypatch):
    workflows.new_workflow(folder.root, "Grand", copy=True, chat_running=False)
    grand = Folder(folder.root, "grand")
    started, _ = rendering_with(monkeypatch, lambda: sleeping(60))
    with ThreadPoolExecutor() as pool:
        first = pool.submit(render.render, folder, final=False)
        assert started.wait(5)
        waiting = pool.submit(render.render, grand, final=False)
        time.sleep(0.5)
        assert machines.cancel_render(grand.artifacts / "stamps")[0]
        with pytest.raises(machines.UserError, match="was cancelled"):
            waiting.result(5)
        assert not first.done()
        assert machines.cancel_render(folder.artifacts / "stamps").cancelled
        with pytest.raises(machines.UserError, match="was cancelled"):
            first.result(5)


@pytest.mark.usefixtures("one_render_at_once")
def test_a_draft_gives_up_when_another_workflow_renders_too_long(folder, monkeypatch):
    monkeypatch.setattr(machines, "OTHER_WORKFLOWS_PATIENCE_SECONDS", 0.2)
    workflows.new_workflow(folder.root, "Grand", copy=True, chat_running=False)
    started, _ = rendering_with(monkeypatch, lambda: sleeping(60))
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render.render, folder, final=False)
        assert started.wait(5)
        with pytest.raises(Busy, match="other workflows"):
            render.render(Folder(folder.root, "grand"), final=False)
        assert machines.cancel_render(folder.artifacts / "stamps").cancelled
        with pytest.raises(machines.UserError, match="was cancelled"):
            running.result(5)


def test_a_refused_retry_leaves_the_running_render_listed_and_cancellable(
    folder, monkeypatch
):
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    words = r"render that started at \d\d:\d\d is still running. Fix: wait for it"
    started, _ = rendering_with(monkeypatch, lambda: sleeping(60))
    for final in (False, True):
        step = "final" if final else "draft"
        with ThreadPoolExecutor() as pool:
            running = pool.submit(render.render, folder, final=final)
            assert started.wait(5)
            with pytest.raises(Busy, match=f"The {step} {words}"):
                render.render(folder, final=False)
            found = json.loads(pmag("status", "--json").stdout)["jobs"]
            listed = {job["step"]: job["state"] for job in found}
            assert listed[step] == "running"
            if final:
                lock = folder.artifacts / "stamps/edit.lock"
                with pytest.raises(Busy, match=words), locked(lock):
                    pass
            assert cancel().exit_code == 0
            with pytest.raises(machines.UserError, match="was cancelled"):
                running.result(5)
        started.clear()


SLOW_PMAG = """
import sys
from pocketmagpie import render, tools
from pocketmagpie.cli import app

def render_cut(*args, **kwargs):
    script = 'sleep 0.5; echo $$ > "$0"; exec /bin/sleep 60'
    tools._run("sh", ["/bin/sh", "-c", script, sys.argv[1]], 120, env={"PATH": "/bin:/usr/bin"})

render.render_cut = render_cut
app(["render"])
"""


def test_a_terminated_render_is_cancelled_and_leaves_no_tool(folder, tmp_path):
    pid_file = tmp_path / "tool.pid"
    command = [sys.executable, "-c", SLOW_PMAG, str(pid_file)]
    with subprocess.Popen(command, stdout=subprocess.DEVNULL) as running:
        try:
            end = time.monotonic() + 20
            while not (pid_file.exists() and pid_file.read_text().endswith("\n")):
                assert time.monotonic() < end and running.poll() is None
                time.sleep(0.02)
            running.terminate()
            assert running.wait(10) == 128 + signal.SIGTERM
        finally:
            running.kill()
    assert jobs(folder) == ["cancelled"]
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_cancel_ends_a_render_that_waits_for_memory(folder, monkeypatch):
    waiting = threading.Event()

    def light():
        waiting.set()
        return health.Light("critical", 0.0)

    monkeypatch.setattr(health, "light", light)
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render.render, folder, final=False)
        assert waiting.wait(5)
        found = machines.cancel_render(folder.artifacts / "stamps")
        assert found == (True, None, "The render was cancelled.")
        with pytest.raises(machines.UserError, match="was cancelled"):
            running.result(1)


def test_cancel_says_when_nothing_renders(folder):
    render.render(folder, final=False)
    assert json.loads(cancel().stdout) == {"cancelled": False, "step": None}
    assert "Nothing is rendering." in pmag("render", "--cancel").stdout


def test_cancel_says_when_the_render_ended_first(folder, monkeypatch):
    asked = folder.artifacts / "stamps/render-cancel"

    started, _ = rendering_with(monkeypatch, lambda: wait_for(asked))
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render.render, folder, final=False)
        assert started.wait(5)
        found = machines.cancel_render(folder.artifacts / "stamps")
        assert running.result(5).revision == 1
    words = "The draft render ended by itself before it could be cancelled."
    assert found == (False, "draft", words)


def test_cancel_gives_up_on_a_render_that_does_not_end(folder, monkeypatch):
    monkeypatch.setattr(machines, "CANCEL_WAIT_SECONDS", 0.2)
    release = threading.Event()
    started, _ = rendering_with(monkeypatch, lambda: release.wait(10))
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render.render, folder, final=False)
        assert started.wait(5)
        found = cancel()
        release.set()
        running.result(5)
    assert found.exit_code == 3
    assert "still ending. Fix: see pmag status" in found.stderr


@pytest.mark.parametrize("other", ["--final", "--dry-run"])
def test_cancel_takes_no_other_render_option(folder, other):
    refused = cancel(other)
    assert refused.exit_code == 1
    assert "--cancel goes without" in refused.stderr


def test_a_ctrl_c_or_the_apps_stop_passes_on_and_leaves_no_stop_behind(folder):
    with pytest.raises(KeyboardInterrupt), cancellable(folder.state / "stamps"):
        raise KeyboardInterrupt
    assert tools.stop.get() is None


def test_a_rebuild_of_a_recipe_can_be_cancelled(folder, monkeypatch):
    active = folder.artifacts / "stamps/render-active.lock"

    def make(*args, **kwargs):
        assert is_locked(active, fcntl.LOCK_EX)
        return folder.root / "made", []

    monkeypatch.setattr(pipeline, "render_cut", make)
    recipe = SimpleNamespace(video=SimpleNamespace(final=False, format="wide"))
    pipeline._render_again(folder, recipe, None)


def test_cancel_does_not_wait_for_a_render_that_starts_after_it(folder, monkeypatch):
    monkeypatch.setattr(machines, "CANCEL_WAIT_SECONDS", 3)
    stamps = folder.artifacts / "stamps"
    asked = stamps / "render-cancel"
    release = threading.Event()

    def later_render():
        wait_for(asked)
        with cancellable(stamps):
            release.wait(10)

    started, _ = rendering_with(monkeypatch, lambda: sleeping(60))
    with ThreadPoolExecutor() as pool:
        pool.submit(render.render, folder, final=False)
        assert started.wait(5)
        later = pool.submit(later_render)
        found = machines.cancel_render(stamps)
        release.set()
        later.result(5)
    assert found == (True, "draft", "The draft render was cancelled.")


def test_cancel_does_not_claim_a_rebuild_that_ended_by_itself(folder):
    stamps = folder.artifacts / "stamps"
    asked, inside = stamps / "render-cancel", threading.Event()

    def rebuild():
        with cancellable(stamps):
            inside.set()
            wait_for(asked)

    with ThreadPoolExecutor() as pool:
        pool.submit(rebuild)
        assert inside.wait(5)
        found = machines.cancel_render(stamps)
    words = "The render ended by itself before it could be cancelled."
    assert found == (False, None, words)


def test_cancel_during_an_import_says_nothing_renders(folder):
    stamps = folder.artifacts / "stamps"
    with locked(stamps / "render-active.lock"):
        found = machines.cancel_render(stamps)
    assert found == (False, None, "Nothing is rendering.")


def test_cancel_names_no_finished_render_when_a_waiting_one_was_cancelled(
    folder, monkeypatch
):
    stamps = folder.artifacts / "stamps"
    obeyed = stamps / "render-cancelled"
    inside = threading.Event()

    def waiting_render():
        with cancellable(stamps):
            inside.set()
            tools.stop.get().wait(10)
            raise KeyboardInterrupt

    started, _ = rendering_with(monkeypatch, lambda: wait_for(obeyed))
    with ThreadPoolExecutor() as pool:
        waiting = pool.submit(waiting_render)
        assert inside.wait(5)
        pool.submit(render.render, folder, final=False)
        assert started.wait(5)
        found = machines.cancel_render(stamps)
        assert isinstance(waiting.exception(5), machines.UserError)
    assert found == (True, None, "The render was cancelled.")
    assert jobs(folder) == ["done"]


def test_two_cancels_at_once_both_say_the_waiting_render_was_cancelled(folder):
    stamps = folder.artifacts / "stamps"
    asked = stamps / "render-cancel"
    inside, both_asked = threading.Event(), threading.Event()

    def waiting_render():
        with cancellable(stamps):
            inside.set()
            tools.stop.get().wait(10)
            both_asked.wait(10)
            raise KeyboardInterrupt

    with ThreadPoolExecutor() as pool:
        pool.submit(waiting_render)
        assert inside.wait(5)
        first = pool.submit(machines.cancel_render, stamps)
        wait_for(asked)
        first_token = asked.read_bytes()
        second = pool.submit(machines.cancel_render, stamps)
        while asked.read_bytes() == first_token:
            time.sleep(0.01)
        both_asked.set()
        assert first.result(5).cancelled
        assert second.result(5).cancelled


def test_a_refused_render_leaves_the_last_job_as_the_answer(
    folder, tmp_path, monkeypatch
):
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    step = state.Step("draft", tmp_path / "stamps", dict)
    step.stamps.mkdir()
    with machines.job(folder, step):
        pass

    with ThreadPoolExecutor(1) as pool, locked(step.lock), pytest.raises(Busy):
        pool.submit(machines.job(folder, step).__enter__).result()

    assert machines.last_job(step).state == "done"
