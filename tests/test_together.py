import http.client
import json
import multiprocessing
import os
import signal
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from typer.testing import CliRunner

from pocketmagpie import pitches as pitch_module
from pocketmagpie import project, server, state
from pocketmagpie.assemble import Clip, add_revision
from pocketmagpie.cli import app
from pocketmagpie.comments import add_comment, comments, finish_comment
from pocketmagpie.machines import Approval, NeedsApproval, check_approval
from pocketmagpie.pitches import add_pitch, pitches
from pocketmagpie.project import project_folder
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.state import Activity, locked, open_folder, recorded

FORK = multiprocessing.get_context("fork")
EACH = 12
BUSY = "Another command is still working on this"
VIDEO_FACTS = {"rotation": 0, "fps": 30, "nominal_fps": 30, "start": 0, "bit_depth": 8}
NO_COLOUR = dict.fromkeys(("primaries", "transfer", "matrix"))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    monkeypatch.setattr(pitch_module, "storyboard_sheet", lambda f, shots, path: path)
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    video = Video(width=1920, height=1080, duration=7.5, **VIDEO_FACTS, **NO_COLOUR)
    files = [
        File(id=f"f{n}", path=f"{n}.mp4", copies=[], kind="video", video=video)
        for n in (1, 2)
    ]
    for number, file in enumerate(files, 1):
        file.clip = f"c00{number}"
    Library(files=files).save(folder.state / "library.json")
    shot = Clip(slot=1, shot="s1", file="f1", **{"in": 0}, out=2, why="")
    add_revision(folder, None, "build", [shot])
    return folder


@pytest.fixture
def address():
    listener = server.listen(0)
    running = server.create(listener, "key")
    thread = threading.Thread(target=running.run, args=[[listener]])
    thread.start()
    yield server.address(listener)
    running.should_exit = True
    thread.join()


def post(address, name, **details):
    connection = http.client.HTTPConnection(address, timeout=20)
    headers = {"Origin": f"http://{address}", "Pmag-Key": "key"}
    connection.request("POST", f"/api/{name}", json.dumps(details), headers)
    answer = connection.getresponse()
    body = json.loads(answer.read())
    connection.close()
    return answer.status, body


def claude_does(work, *, count=1, command="claude"):
    ready, go = FORK.Event(), FORK.Event()

    def run(share):
        os.environ["PMAG_ACTOR"] = "claude"
        ready.set()
        go.wait()
        for item in share:
            with recorded(command):
                work(item)

    processes = [
        FORK.Process(target=run, args=[range(n, EACH, count)]) for n in range(count)
    ]
    for process in processes:
        process.start()
    ready.wait()

    def release():
        go.set()
        for process in processes:
            process.join(30)
            assert process.exitcode == 0

    return release


def hold(path, seconds):
    held, release = FORK.Event(), FORK.Event()

    def run():
        with locked(path):
            held.set()
            release.wait(seconds)

    process = FORK.Process(target=run)
    process.start()
    assert held.wait(10)

    def let_go():
        release.set()
        process.join(10)

    return let_go


def activity_lines(folder):
    lines = (folder.state / "activity.jsonl").read_text().splitlines()
    assert len(Activity.load_lines(folder.state / "activity.jsonl")) == len(lines)
    return lines


def test_comments_added_in_the_app_and_marked_done_by_claude_are_all_kept(
    folder, address, monkeypatch
):
    for number in range(EACH):
        add_comment(folder, f"first {number}", number / 10)
    shot = Clip(slot=1, shot="s1", file="f1", **{"in": 0}, out=3, why="")
    add_revision(folder, None, "edit", [shot])
    seeded = [comment.id for comment in comments(folder)]
    release = claude_does(
        lambda n: finish_comment(folder, seeded[n], f"done {n}"),
        count=3,
        command="comments --done",
    )
    where = {"folder": str(folder.root), "alternative": "a", "revision": 2}

    def comment(number):
        return post(
            address, "comment", **where, text=f"app {number}", start=0.5, end=None
        )

    with ThreadPoolExecutor(3) as pool:
        answers = pool.map(comment, range(EACH))
        release()
        assert [status for status, _ in answers] == [200] * EACH
    kept = comments(folder)
    assert len({comment.id for comment in kept}) == 2 * EACH
    assert sorted(comment.text for comment in kept if not comment.done) == sorted(
        f"app {n}" for n in range(EACH)
    )
    assert sorted(comment.done.note for comment in kept if comment.done) == sorted(
        f"done {n}" for n in range(EACH)
    )
    assert len(activity_lines(folder)) == 2 * EACH


def pitch_text(title):
    shot = {"clip": "c001", "start": 0, "end": 1, "see": "A", "why": "x"}
    return json.dumps(
        {
            "title": title,
            "idea": "Waves.",
            "shape": "slow",
            "length": 30,
            "formats": ["reels_vertical"],
            "storyboard": [shot],
        }
    )


def test_pitches_chosen_in_the_app_and_added_by_claude_are_all_kept(folder, address):
    for number in range(3):
        add_pitch(folder, pitch_text(f"seed {number}"))
    release = claude_does(
        lambda n: add_pitch(folder, pitch_text(f"claude {n}")),
        count=3,
        command="pitch add",
    )
    where = {"folder": str(folder.root)}

    def answer():
        return [
            post(address, "pitch/back", **where, id=1, why="warmer")[0],
            post(address, "pitch/choose", **where, id=2)[0],
            post(address, "pitch/choose", **where, id=3)[0],
        ]

    with ThreadPoolExecutor(1) as pool:
        answered = pool.submit(answer)
        release()
        assert answered.result() == [200] * 3
    kept = pitches(folder)
    assert sorted(each.id for each in kept) == list(range(1, 3 + EACH + 1))
    states = {each.id: (each.state, each.answer) for each in kept}
    assert states[1] == ("sent_back", "warmer")
    assert states[2][0] == "open"
    assert states[3][0] == "chosen"
    assert [each.state for each in kept].count("chosen") == 1
    assert len(activity_lines(folder)) == 3 + EACH


def ask_for_final(folder, number):
    with pytest.raises(NeedsApproval):
        check_approval(
            folder, command="render --final", revision=1, inputs=f"claude {number}"
        )


def test_an_approval_answered_in_the_app_and_a_final_asked_for_by_claude_are_both_kept(
    folder, address
):
    for number in range(EACH):
        ask_for_final(folder, f"seed {number}")
    seeded = [each.id for each in Approval.load_lines(folder.state / "approvals.jsonl")]
    release = claude_does(
        lambda n: ask_for_final(folder, n), count=3, command="render --final"
    )
    where = {"folder": str(folder.root)}

    def approve(id):
        return post(address, "approvals", **where, id=id, approve=True)

    with ThreadPoolExecutor(3) as pool:
        answers = pool.map(approve, seeded)
        release()
        assert [status for status, _ in answers] == [200] * EACH
    latest = {}
    for each in Approval.load_lines(folder.state / "approvals.jsonl"):
        latest[each.id] = each
    assert len(latest) == 2 * EACH
    assert [latest[id].state for id in seeded] == ["approved"] * EACH
    others = [each for id, each in latest.items() if id not in seeded]
    assert {each.state for each in others} == {"pending"}
    assert len(activity_lines(folder)) == 2 * EACH


COMMENT = {"alternative": "a", "revision": 1, "text": "x", "start": 0.5, "end": None}
BUSY_ROUTES = [
    ("comment", COMMENT, "project/stamps/comments.lock"),
    ("reopen", {"id": 1}, "project/stamps/comments.lock"),
    ("pitch/choose", {"id": 1}, "project/stamps/pitches.lock"),
    ("pitch/back", {"id": 1, "why": "no"}, "project/stamps/pitches.lock"),
    ("approvals", {"id": "aaaaaa", "approve": True}, "stamps/approvals.lock"),
    ("render", {"confirmed": "x"}, "project/stamps/edit.lock"),
]


@pytest.mark.parametrize(("route", "details", "lock"), BUSY_ROUTES)
def test_the_app_says_busy_and_changes_nothing_while_claude_holds_the_lock(
    folder, address, monkeypatch, route, details, lock
):
    monkeypatch.setattr(state, "PATIENCE", 0.3)
    add_pitch(folder, pitch_text("one"))
    add_comment(folder, "one", 0.1)
    before = {
        path.name: path.read_bytes()
        for path in project_folder(folder).glob("*/*.json")
        if path.is_file()
    }
    let_go = hold(folder.state / lock, 5)
    status, body = post(address, route, folder=str(folder.root), **details)
    let_go()
    assert (status, BUSY in body["error"]) == (400, True)
    after = {
        path.name: path.read_bytes()
        for path in project_folder(folder).glob("*/*.json")
        if path.is_file()
    }
    assert after == before
    assert len(comments(folder)) == 1
    assert [each.state for each in pitches(folder)] == ["open"]


def test_claude_exits_with_busy_and_changes_nothing_while_the_app_holds_the_lock(
    folder, monkeypatch
):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr(state, "PATIENCE", 0.3)
    let_go = hold(project_folder(folder) / "stamps/comments.lock", 5)
    result = CliRunner().invoke(app, ["comment", "--at", "0.5", "--", "late"])
    let_go()
    assert (result.exit_code, BUSY in result.stderr) == (3, True)
    assert comments(folder) == []
    assert (
        CliRunner().invoke(app, ["comment", "--at", "0.5", "--", "late"]).exit_code == 0
    )


def test_comments_are_not_held_up_by_an_edit_in_progress(folder, address, monkeypatch):
    monkeypatch.setattr(state, "PATIENCE", 0.3)
    let_go = hold(project_folder(folder) / "stamps/edit.lock", 5)
    where = {"folder": str(folder.root), **COMMENT}
    answer = post(address, "comment", **where)
    let_go()
    assert answer[0] == 200
    assert [each.text for each in comments(folder)] == ["x"]


def test_a_lock_is_free_after_the_process_holding_it_is_killed(folder):
    edit = project_folder(folder) / "stamps/edit.lock"
    held = FORK.Event()

    def run():
        with locked(edit):
            held.set()
            signal.pause()

    process = FORK.Process(target=run)
    process.start()
    assert held.wait(10)
    os.kill(process.pid, signal.SIGKILL)
    process.join(10)
    with locked(edit):
        pass


def test_clean_takes_the_locks_in_the_order_that_a_final_render_does(
    folder, monkeypatch
):
    taken = []
    real = project.locked

    @contextmanager
    def record(path):
        taken.append(path.name)
        with real(path):
            yield

    monkeypatch.setenv("PMAG_ACTOR", "you-terminal")
    monkeypatch.setattr(project, "locked", record)
    project.clean(folder, [], dry_run=False)
    assert taken == ["edit.lock", "video.lock"]
