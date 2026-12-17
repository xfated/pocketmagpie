import http.client
import json
import os
import re
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright
from typer.testing import CliRunner

from pocketmagpie import edit, server, tools
from pocketmagpie.analyse import Shots, analyse
from pocketmagpie.assemble import (
    HISTORY,
    Clip,
    Edit,
    Head,
    Revision,
    assemble,
    load_revision,
)
from pocketmagpie.cli import app
from pocketmagpie.colour import Tone
from pocketmagpie.machines import Approval
from pocketmagpie.outings import (
    Entry,
    Outing,
    Outings,
    OutingSettings,
    change_settings,
    load_outings,
    outing_folder,
    outing_settings,
)
from pocketmagpie.presets import presets
from pocketmagpie.proxies import make_proxies, proxy_path
from pocketmagpie.render import Rendered, render, render_step
from pocketmagpie.scan import File, Library, Video, library, scan
from pocketmagpie.song import Bar, Song, add_song, analyse_song, song_step
from pocketmagpie.state import (
    FolderSettings,
    Stamp,
    active_folder,
    activities,
    config,
    folder_settings,
    open_folder,
)
from pocketmagpie.tools import ToolError

SYNTHETIC = Path(__file__).parent / "synthetic"
FACTS = dict.fromkeys(["primaries", "transfer", "matrix"]) | {"bit_depth": 8}
FACTS |= {"width": 64, "height": 36, "rotation": 0, "start": 0, "duration": 1}
VIDEO = Video(fps=30, nominal_fps=30, **FACTS)


@pytest.fixture
def address(monkeypatch):
    """A running server."""
    monkeypatch.setenv("PMAG_ACTOR", "you-terminal")
    listener = server.listen(0)
    running = server.create(listener, "key")
    thread = threading.Thread(target=running.run, args=[[listener]])
    thread.start()
    yield server.address(listener)
    running.should_exit = True
    thread.join()


FAST_POLL = """
const wait = window.setTimeout;
window.setTimeout = (run, ms, ...rest) => wait(run, ms === 1000 ? 50 : ms, ...rest);
"""


@pytest.fixture(scope="session")
def browser():
    """Starting Chrome takes seconds, so it is shared. Each test gets its own page."""
    with (
        sync_playwright() as playwright,
        # No computer of CI has a graphics chip, and no test needs one.
        playwright.chromium.launch(channel="chrome", args=["--disable-gpu"]) as chrome,
    ):
        yield chrome


@pytest.fixture
def chrome(browser):
    """A new page, and the errors that it raised."""
    with browser.new_context() as context:
        # The page asks for news once a second, and a test would wait for each ask.
        context.add_init_script(FAST_POLL)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        yield page, errors


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def ask(address, path, method="GET", body=None, **headers):
    """The status, headers and body of the answer. `_` stands for `-` in a header."""
    connection = http.client.HTTPConnection(address, timeout=10)
    headers = {name.replace("_", "-"): value for name, value in headers.items()}
    connection.request(method, path, body, headers)
    answer = connection.getresponse()
    body = answer.read()
    connection.close()
    return answer.status, answer.headers, body


def test_only_this_mac_can_connect():
    with server.listen(0) as listener:
        assert listener.getsockname()[0] == "127.0.0.1"


def test_a_port_in_use_says_what_to_do(address):
    port = address.split(":")[1]
    result = CliRunner().invoke(app, ["app", "--port", port])
    assert result.exit_code == 1
    assert "--port" in result.stderr


def test_other_websites_can_read_nothing(address, folder):
    assert ask(address, "/api/folder")[0] == 200
    for headers in (
        {"Host": "evil.example"},  # A site whose name was pointed at this Mac.
        {"Host": "127.0.0.1"},
        {"Sec_Fetch_Site": "cross-site"},  # An image or a frame in another site.
        {"Sec_Fetch_Site": "same-site"},  # Another server on this Mac.
    ):
        for path in ["/", "/api/folder", "/video/f_a"]:
            assert ask(address, path, **headers)[0] == 403


def test_only_our_own_page_can_change_anything(address, folder, tmp_path, monkeypatch):
    chosen = tmp_path / "Other"
    chosen.mkdir()
    monkeypatch.setattr(server, "choose_folder", lambda: chosen)
    ours = {"Origin": f"http://{address}", "Pmag_Key": "key"}
    port = address.split(":")[1]
    for headers in [
        {},
        {"Origin": "null"},
        {"Origin": "http://evil.example"},
        {"Origin": f"http://localhost:{port}"},
        ours | {"Host": "evil.example"},
        ours | {"Pmag_Key": "other"},  # Such as a command that Claude runs.
        {"Origin": ours["Origin"]},
    ]:
        assert ask(address, "/api/folder/choose", "POST", **headers)[0] == 403
    assert active_folder() == folder

    code, _, body = ask(address, "/api/folder/choose", "POST", **ours)
    both = {"folder": str(chosen), "recent": [str(chosen), str(folder.root)]}
    assert (code, json.loads(body)) == (200, both)
    assert active_folder().root == chosen
    monkeypatch.setattr(server, "choose_folder", lambda: None)  # Cancelled.
    _, _, body = ask(address, "/api/folder/choose", "POST", **ours)
    assert json.loads(body) == both
    assert post(address, "folder/open", path=str(folder.root))[0] == 200
    assert active_folder() == folder
    assert activities(folder)[-1].command == f"open {folder.root}"
    found = status(address)  # Nothing was done in this folder yet.
    assert (found["outings"], found["next"]) == ([], "pmag scan")


def test_a_problem_the_user_can_fix_is_explained(address, folder):
    folder.root.rename(folder.root.with_name("Gone"))
    assert ask(address, "/api/folder")[0] == 200  # So that you can choose another.
    status, _, body = ask(address, "/api/status")
    assert status == 400
    assert "is not a folder" in json.loads(body)["error"]


def test_the_page_is_served_and_cannot_be_framed(address, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    status, headers, body = ask(address, "/")
    assert (status, b"PocketMagpie" in body) == (200, True)
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-cache"
    # No folder is open yet.
    assert json.loads(ask(address, "/api/folder")[2]) == {"folder": None, "recent": []}


def add_clip(folder, file_id="f_a"):
    """Index a clip whose proxy is ten known bytes, and return the proxy's path."""
    facts = {"path": "a.mp4", "copies": [], "kind": "video", "video": VIDEO}
    file = File(id=file_id, **facts)
    Library(files=[file]).save(folder.state / "library.json")
    path = proxy_path(folder, file)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"0123456789")
    return path


def test_a_video_is_served_in_parts(address, folder):
    add_clip(folder)
    status, headers, body = ask(address, "/video/f_a", Range="bytes=2-4")
    assert (status, body) == (206, b"234")
    assert headers["Content-Range"] == "bytes 2-4/10"
    assert headers["Content-Type"] == "video/mp4"
    assert ask(address, "/video/f_a", Range="bytes=10-")[0] == 416


def test_only_proxies_are_served(address, folder, tmp_path):
    path = add_clip(folder)
    assert ask(address, "/video/f_b")[0] == 404
    path.unlink()
    assert ask(address, "/video/f_a")[0] == 404
    private = tmp_path / "private.mp4"
    private.write_bytes(b"private")
    path.symlink_to(private)
    assert ask(address, "/video/f_a")[0] == 404
    path.unlink()
    path.parent.rmdir()
    (tmp_path / "elsewhere").mkdir()
    path.parent.symlink_to(tmp_path / "elsewhere")
    add_clip(folder)
    assert ask(address, "/video/f_a")[0] == 404


def test_the_folder_dialog_returns_the_path_or_nothing(tmp_path, monkeypatch):
    # A space at the end is part of the name.
    monkeypatch.setattr(tools, "_run", lambda *_, **__: b"/Movies/Trip /\n")
    assert str(tools.choose_folder()) == "/Movies/Trip "

    def cancel(*_, **__):
        raise ToolError("osascript failed: execution error: User cancelled. (-128)")

    monkeypatch.setattr(tools, "_run", cancel)
    assert tools.choose_folder() is None


@pytest.fixture
def outings(folder):
    """Two outings on one day, a photo without a time, and a duplicate."""
    start = datetime.fromisoformat("2027-03-04T09:00:00-08:00")
    facts = {"copies": [], "kind": "video", "video": VIDEO}
    files = [
        File(id=f"f_{n}", clip=f"c00{n}", path=path, taken=start + hours(at), **facts)
        for n, (path, at) in enumerate(
            [("a.mp4", 0), ("<img src=x onerror=alert(1)>.mp4", 1), ("c.mp4", 8)], 1
        )
    ]
    files[0].copies = ["copy of a.mp4"]
    files[2].missing = True
    files.append(File(id="f_p", path="photo.jpg", copies=[], kind="photo"))
    entries = [Entry(id=file.id, path=file.path) for file in files]
    Library(files=files).save(folder.state / "library.json")
    groups = [("2027-03-04", entries[:2]), ("2027-03-04-2", entries[2:3])]
    Outings(
        outings=[Outing(id=i, label="", date=start.date(), files=f) for i, f in groups],
        ungrouped=entries[3:],
    ).save(folder.state / "outings.json")
    return folder


def hours(number):
    return timedelta(hours=number)


def grouped(folder):
    """The label or id of each outing, and its files."""
    saved = load_outings(folder)
    found = {o.label or o.id: [e.id for e in o.files] for o in saved.outings}
    return found | {"-": [entry.id for entry in saved.ungrouped]}


def post(address, name, /, **details):
    """Ask for a change the way the page does."""
    headers = {"Origin": f"http://{address}", "Pmag_Key": "key"}
    body = json.dumps(details)
    status, _, answer = ask(address, f"/api/{name}", "POST", body=body, **headers)
    return status, json.loads(answer)


def change(address, name, /, **details):
    return post(address, f"outings/{name}", **details)


def test_the_page_gets_the_facts_it_shows(address, outings):
    shown = json.loads(ask(address, "/api/outings")[2])
    [first, second] = shown["outings"]
    assert (first["id"], first["date"]) == ("2027-03-04", "2027-03-04")
    assert first["files"][0] == {
        "id": "f_1",
        "path": "a.mp4",
        "clip": "c001",
        "taken": "2027-03-04T09:00:00-08:00",
        "duration": 1,
        "missing": False,
        "playable": False,
    }
    assert second["files"][0]["missing"] is True
    assert shown["ungrouped"][0]["taken"] is None
    assert shown["duplicates"] == [{"path": "copy of a.mp4", "of": "a.mp4"}]
    assert shown["gap_hours"] == 3
    path = proxy_path(outings, library(outings).files[0])
    path.parent.mkdir()
    path.touch()
    shown = json.loads(ask(address, "/api/outings")[2])
    assert shown["outings"][0]["files"][0]["playable"] is True


def test_a_change_to_outings_that_moved_on_is_refused(address, outings):
    version = json.loads(ask(address, "/api/outings")[2])["version"]
    merge = {"outing": "2027-03-04", "others": ["2027-03-04-2"]}
    assert change(address, "merge", **merge)[0] == 400  # No version.
    status, shown = change(address, "merge", version=version, **merge)
    assert (status, len(shown["outings"])) == (200, 1)
    stamp = Stamp.load(outings.state / "stamps/outings.json")
    assert stamp.actor == "you-ui"
    logged = activities(outings)[-1]
    assert (logged.actor, "outings.json" in logged.changed) == ("you-ui", True)
    assert logged.command == "outings merge 2027-03-04 2027-03-04-2"
    split = {"outing": "2027-03-04", "file": "c002"}
    status, answer = change(address, "split", version=version, **split)
    assert (status, "nothing was done" in answer["error"]) == (400, True)
    assert grouped(outings) == {"2027-03-04": ["f_1", "f_2", "f_3"], "-": ["f_p"]}
    headers = {"Origin": f"http://{address}", "Pmag_Key": "key"}
    assert ask(address, "/api/outings/delete", "POST", **headers)[0] == 404


def test_scan_finds_the_first_outings_and_thumbnails(address, folder):
    shutil.copy(SYNTHETIC / "landscape.mp4", folder.root)
    (folder.root / "broken.mp4").write_bytes(b"not a video")
    status, shown = post(address, "scan")
    assert (status, shown["scan"]["videos"]) == (200, 1)
    assert list(shown["scan"]["unreadable"]) == ["broken.mp4"]
    [file] = shown["ungrouped"]
    status, headers, body = ask(address, f"/thumbnail/{file['id']}")
    assert (status, headers["Content-Type"]) == (200, "image/jpeg")
    assert body[:2] == b"\xff\xd8"


def add_cut(folder, revision):
    """Cut the first outing. The shot is its first clip."""
    clip = Clip(slot=1, shot="c001_w01", file="f_1", **{"in": 0.5, "out": 2}, why="")
    clip.speed = 0.5
    head = Head(alternative="a", revision=revision)
    edits = folder.state / "outings/2027-03-04/edits"
    facts = {"parent": None, "command": "assemble", "clips": [clip]}
    settings = OutingSettings(vibe="calm", formats=["square"])
    cut = Revision(**head.model_dump(), **facts, settings=settings)
    cut.save(edits / f"a/r{revision:04}.json")
    head.save(edits / "head.json")


def request(folder):
    """Claude asks to render the final video."""
    env = {"PMAG_ACTOR": "claude"}
    command = ["render", "2027-03-04", "--final"]
    assert CliRunner().invoke(app, command, env=env).exit_code == 4


def status(address):
    return json.loads(ask(address, "/api/status")[2])


def test_a_request_shows_the_cut_that_it_is_for(address, outings):
    add_cut(outings, 1)
    request(outings)
    [asked] = status(address)["approvals"]
    assert asked["inputs"] == asked["outing"]["cut"].pop("inputs")
    assert asked["outing"]["cut"] == {
        "alternative": "a",
        "revision": 1,
        "length": 3,
        "formats": ["square"],
        "look": "muted_film",
        "vibe": "calm",
        "shots": [{"file": "f_1", "clip": "c001", "at": 1.25}],
    }
    assert asked["outing"]["id"] == "2027-03-04"
    add_cut(outings, 2)  # Now the request is for an older cut.
    assert status(address)["approvals"] == []
    details = {"id": asked["id"], "approve": False}
    other = str(outings.root.parent)  # The page shows a folder that isn't open now.
    assert post(address, "approvals", folder=other, **details)[0] == 400
    root = str(outings.root)
    assert post(address, "approvals", folder=root, **details)[0] == 200
    last = Approval.load_lines(outings.state / "approvals.jsonl")[-1]
    assert (last.state, last.actor) == ("declined", "you-ui")
    render = ["render", "2027-03-04"]  # It fails, because the clip has no proxy.
    assert CliRunner().invoke(app, render).exit_code == 1
    jobs = [[job["state"] for job in o["jobs"]] for o in status(address)["outings"]]
    assert jobs == [["failed"], []]
    assert activities(outings)[-2].command == f"approve {asked['id']} --decline"


def test_only_videos_that_a_render_made_are_shown(address, outings, monkeypatch):
    add_cut(outings, 1)
    made = []

    def render(folder, outing, **how):
        made.append((outing.id, how))
        return Rendered(files=[], warnings=[])

    revealed = []
    monkeypatch.setattr(server, "render", render)
    monkeypatch.setattr(server, "show_in_finder", revealed.append)
    draft = "2027-03-04-square-r1-draft-0123abcd.mp4"
    final = "2027-03-04-2-reels_vertical-r12-0123abcd.mp4"
    old = "renamed-square-r3-0123abcd.mp4"
    exports, renders = outings.root / "Exports", outings.state / "renders"
    for n, path in enumerate(
        [renders / draft, exports / final, exports / old, exports / "my own.mp4"]
    ):
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"0123456789")
        os.utime(path, (n, n))
    step = render_step(outings, load_outings(outings).outings[0], final=False)
    step.run(lambda: (None, [renders / draft]))

    def shown():
        found = status(address)
        videos = [outing["videos"] for outing in found["outings"]]
        return [
            [
                (v["name"], v["format"], v["revision"], v["final"], v["current"])
                for v in o
            ]
            for o in [*videos, found["others"]]
        ]

    assert shown() == [
        [(draft, "square", 1, False, True)],
        [(final, "reels_vertical", 12, True, False)],
        [(old, "square", 3, True, False)],
    ]
    add_cut(outings, 2)
    assert shown()[0] == [(draft, "square", 1, False, False)]

    assert ask(address, f"/made/{draft}", Range="bytes=2-4")[2] == b"234"
    assert post(address, "reveal", name=final) == (200, {})
    assert revealed == [exports / final]
    assert ask(address, "/made/my%20own.mp4")[0] == 404
    assert ask(address, "/api/reveal", "POST", body="{}")[0] == 403
    (exports / old).unlink()
    (exports / old).symlink_to(exports / "my own.mp4")
    assert ask(address, f"/made/{old}")[0] == 404

    for confirmed in (None, "seen"):
        details = {"outing": "2027-03-04", "confirmed": confirmed}
        details["folder"] = str(outings.root)
        assert post(address, "render", **details)[0] == 200
    assert made == [
        ("2027-03-04", {"final": False, "confirmed": None}),
        ("2027-03-04", {"final": True, "confirmed": "seen"}),
    ]
    commands = [activity.command for activity in activities(outings)[-2:]]
    assert commands == ["render 2027-03-04 --draft", "render 2027-03-04 --final"]


def test_a_video_stays_with_its_reel_when_names_change(address, outings):
    add_cut(outings, 1)
    renders, exports = outings.state / "renders", outings.root / "Exports"
    draft = renders / "2027-03-04-square-r1-draft-0123abcd.mp4"
    final = exports / "2027-03-04-square-r1-0123abcd.mp4"
    renders.mkdir()
    exports.mkdir()
    (exports / "gone-square-r1-0123abcd.mp4").symlink_to("nothing")  # Not ours.
    [day, _] = load_outings(outings).outings
    for made, at in ((draft, 3), (final, 2)):
        made.touch()
        os.utime(made, (at, at))
        step = render_step(outings, day, final=made == final)
        step.run(lambda made=made: (None, [made]))

    def move(name, **details):
        version = json.loads(ask(address, "/api/outings")[2])["version"]
        assert change(address, name, version=version, **details)[0] == 200

    move("rename", outing="2027-03-04", label="Beach")
    move("split", outing="beach", file="c002")  # The new outing gets the free id.
    add_cut(outings, 7)
    reels = {o["id"]: o for o in status(address)["outings"]}
    assert reels["2027-03-04"]["cut"]["revision"] == 7
    assert reels["2027-03-04"]["videos"] == []
    newest_first = [(v["name"], v["current"]) for v in reels["beach"]["videos"]]
    assert newest_first == [(draft.name, True), (final.name, True)]


def wait_for(check):
    end = time.monotonic() + 5
    while not check():
        assert time.monotonic() < end
        time.sleep(0.02)


def test_proxies_are_made_and_can_be_stopped(address, outings, monkeypatch):
    shutil.copy(SYNTHETIC / "landscape.mp4", outings.root / "a.mp4")
    outing = {"outing": "2027-03-04", "folder": str(outings.root)}

    def first():
        return status(address)["outings"][0]

    def make(folder, file):
        path = proxy_path(folder, file)
        path.parent.mkdir(exist_ok=True)
        if file.id == "f_2":
            assert tools.stop.get().wait(5)
            raise KeyboardInterrupt
        path.touch()

    monkeypatch.setattr("pocketmagpie.proxies._make", make)
    idle = {"ready": 0, "total": 2, "working": False}
    assert (first()["clips"], first()["ours"]) == (idle, False)
    assert post(address, "stop", **outing)[0] == 400
    answers = []
    working = threading.Thread(
        target=lambda: answers.append(post(address, "proxies", **outing))
    )
    working.start()
    half = {"ready": 1, "total": 2, "working": True}
    wait_for(lambda: first()["clips"] == half)
    assert first()["ours"] is True
    assert post(address, "proxies", **outing)[0] == 400  # Only one at a time.
    assert post(address, "stop", **outing)[0] == 200
    working.join()
    assert answers == [(400, {"error": "Stopped."})]
    assert first()["clips"] == half | {"working": False}

    monkeypatch.setattr("pocketmagpie.proxies._make", lambda *_: None)
    code, made = post(address, "proxies", **outing)
    assert (code, made["ready"]) == (200, 2)
    shown = json.loads(ask(address, "/api/activity")[2])["commands"]
    last = shown[0]
    assert (last["command"], last["actor"]) == ("proxies 2027-03-04", "you-ui")
    assert [line["result"] for line in shown][::-1][-2:] == ["KeyboardInterrupt:", "ok"]


def test_outings_are_changed_in_chrome(address, outings, chrome):
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.get_by_role("link", name="Outings", exact=True).click()
    first, second = (page.locator("#outings section").nth(n) for n in range(2))
    # The name of the file is shown as text.
    expect(first.locator(".path").nth(1)).to_have_text(
        "<img src=x onerror=alert(1)>.mp4"
    )
    expect(second).to_contain_text("Missing from the folder")
    expect(page.locator("#folder")).to_have_text(str(outings.root))
    expect(page.locator("#outings details")).to_contain_text("copy of a.mp4")

    first.get_by_role("button", name="Rename").click()
    page.get_by_label("New name").fill("Ocean Beach")
    page.keyboard.press("Enter")
    expect(first.locator("h2")).to_have_text("Ocean Beach")
    assert load_outings(outings).outings[0].id == "ocean-beach"

    first.get_by_role("button", name="Split here").click()
    expect(page.locator("#outings section")).to_have_count(4)
    assert grouped(outings) == {
        "Ocean Beach": ["f_1"],
        "2027-03-04": ["f_2"],
        "2027-03-04-2": ["f_3"],
        "-": ["f_p"],
    }
    second.get_by_label("Merge into…").select_option("Ocean Beach, Thu, Mar 4, 2027")
    expect(page.locator("#outings section")).to_have_count(3)
    photo = page.locator("article", has_text="photo.jpg")
    photo.get_by_label("Move to…").select_option("Ocean Beach, Thu, Mar 4, 2027")
    expect(page.get_by_role("status")).to_contain_text("Moved photo.jpg")
    second.get_by_label("Move to…").select_option("Ungrouped")
    changed = {"Ocean Beach": ["f_1", "f_2", "f_p"], "-": ["f_3"]}
    expect(page.locator("#outings h2")).to_have_text(["Ocean Beach", "Ungrouped"])
    assert grouped(outings) == changed

    page.reload()
    expect(page.locator("#outings h2")).to_have_text(["Ocean Beach", "Ungrouped"])
    # A new grouping is only shown until it is saved.
    page.get_by_label("Start a new outing").fill("0.5")
    page.get_by_role("button", name="Preview").click()
    expect(page.locator("#outings h2")).to_have_count(3)
    assert grouped(outings) == changed
    page.get_by_label("Start a new outing").fill("100")  # Not previewed.
    page.get_by_role("button", name="Save this grouping").click()
    expect(page.get_by_role("status")).to_have_text("Saved the new grouping.")
    expect(page.locator("#preview")).to_be_hidden()
    assert load_outings(outings).gap_hours == 0.5
    assert errors == []


def test_claude_is_answered_in_chrome(address, outings, chrome, monkeypatch):
    add_cut(outings, 1)

    def make(*_):
        assert tools.stop.get().wait(5)
        raise KeyboardInterrupt

    monkeypatch.setattr("pocketmagpie.proxies._make", make)
    page, errors = chrome
    page.goto(f"http://{address}")  # By hand, so without the key.
    page.get_by_role("button", name="Make playable copies").first.click()
    expect(page.get_by_role("status")).to_contain_text("can only look")

    page.goto(f"http://{address}/#key=key")
    page.reload()
    assert page.url == f"http://{address}/"
    request(outings)  # The page shows it by itself.
    page.get_by_role("button", name="Look and decide…").click()
    dialog = page.locator("#decide")
    expect(dialog).to_contain_text("alternative a, revision 1, 1 shot, 3.0 s")
    expect(dialog).to_contain_text("square")
    add_cut(outings, 2)
    request(outings)
    expect(page.locator("#requests")).to_contain_text("revision 2")
    # It still answers what it shows.
    still = dialog.locator("video")
    expect(still).to_have_attribute("src", "/video/f_1#t=1.25")
    dialog.get_by_role("button", name="Approve once").click()
    expect(page.get_by_role("status")).to_contain_text("Approved.")
    assert "--decline" not in activities(outings)[-1].command
    lines = Approval.load_lines(outings.state / "approvals.jsonl")
    assert [line.revision for line in lines if line.state == "approved"] == [1]

    # The cut is another one now, but an undo would make the approval count again.
    allowed = page.locator("#requests section", has_text="(revision 1)")
    allowed.get_by_role("button", name="Take back").click()
    expect(allowed).to_have_count(0)
    lines = Approval.load_lines(outings.state / "approvals.jsonl")
    assert (lines[-1].revision, lines[-1].state) == (1, "declined")

    page.get_by_role("button", name="Look and decide…").click()
    dialog.get_by_role("button", name="Decline").click()
    expect(page.get_by_role("status")).to_contain_text("Declined.")
    lines = Approval.load_lines(outings.state / "approvals.jsonl")
    assert (lines[-1].revision, lines[-1].state) == (2, "declined")

    page.get_by_role("button", name="Make playable copies").first.click()
    page.get_by_role("button", name="Stop", exact=True).click()
    expect(page.get_by_role("status")).to_have_text("Stopped.")

    # You confirm a final of your own in the same way.
    page.get_by_role("link", name="Exports").click()
    reel = page.locator("#made section")
    expect(reel).to_have_count(1)  # The other outing has no cut.
    reel.get_by_role("button", name="Render final…").click()
    expect(dialog).to_contain_text("revision 2")
    dialog.get_by_role("button", name="Not now").click()
    expect(dialog).to_be_hidden()
    add_cut(outings, 3)
    expect(reel).to_contain_text("revision 3")
    reel.get_by_role("button", name="Render final…").click()
    add_cut(outings, 4)
    dialog.get_by_role("button", name="Render final").click()
    expect(page.get_by_role("status")).to_contain_text("changed after you saw it")

    page.get_by_role("link", name="Activity").click()
    commands = page.locator("#commands tr", has_text="You, here")
    expect(commands).to_contain_text(
        ["--final", "proxies", "--decline", "--decline", "pmag approve"]
    )
    assert errors == []


def test_a_broken_file_hides_only_its_own_details(address, outings):
    def details():
        return json.loads(ask(address, "/api/details")[2])

    known = library(outings)
    known.files[0].camera = "dji"
    known.save(outings.state / "library.json")
    first, second = outings.state / "outings/2027-03-04", details()["outings"][1]
    (outings.state / "folder.json").write_text("{")
    first.mkdir(parents=True)
    (first / "outing.json").write_text("{")
    found = details()
    assert "folder.json" in found["settings"]["error"]
    assert "outing.json" in found["outings"][0]["saved"]["error"]
    assert "folder.json" in found["outings"][0]["warnings"]["error"]
    footage = {"kinds": {"video": 3, "photo": 1}, "cameras": {"dji": 1}, "seconds": 3}
    footage |= {"days": ["2027-03-04"] * 2, "duplicates": 1, "missing": 1}
    assert found["footage"] == footage
    assert found["outings"][1] == second
    (outings.state / "library.json").write_text("{")
    (outings.state / "folder.json").unlink()
    assert details()["settings"]["clock_offsets"] == {}
    (outings.state / "cache").mkdir()
    (outings.state / "cache/part").write_bytes(b"12345")
    sizes = {"proxies": 0, "cache": 5, "renders": 0, "Exports": 0}
    assert details()["storage"] == sizes


def test_settings_are_changed_in_chrome(address, outings, chrome):
    add_cut(outings, 1)
    known = library(outings)
    known.files[0].camera = "dji"
    known.save(outings.state / "library.json")
    place = outings.state / "outings/2027-03-04"
    OutingSettings(vibe="calm", formats=["square"]).save(place / "outing.json")
    day = load_outings(outings).find("2027-03-04")
    bar = Bar(start=0, end=9, energy=0, band="low")
    Song(duration=9, beats=[1], downbeats=[1], bars=[bar]).save(place / "beats.json")
    song_step(outings, day).run(lambda: (None, []))
    flat = {known.files[0].id: [Tone(light=0.4, black=0.2, white=0.5)]}
    Shots(shots=[], lengths={}, tones=flat).save(place / "shots.json")
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.get_by_role("link", name="Details").click()
    message = page.get_by_role("status")
    card = page.locator("#saved section").nth(1)
    card.get_by_text("Settings", exact=True).click()
    save = card.get_by_role("button", name="Save", exact=True)
    save.click()
    expect(message).to_have_text("Nothing was changed.")
    card.get_by_label(re.compile("^Look")).select_option("None")
    card.get_by_label("feed portrait").check()
    slow = card.get_by_role("group", name="slow motion").get_by_role("checkbox")
    assert [box.is_checked() for box in slow.all()] == [True, True, False]
    save.click()
    expect(message).to_have_text("Saved the settings.")
    found = outing_settings(outings, day)
    assert (found.look.preset, found.vibe) == (None, "calm")
    assert found.formats == ["feed_portrait", "square"]
    assert activities(outings)[-1].command == (
        "set 2027-03-04 look.preset=null formats=feed_portrait,square"
    )

    # A wrong value is explained, and what you typed stays.
    expect(card).to_contain_text("revision 2")
    card.get_by_label("Strength of the look").fill("7")
    save.click()
    expect(message).to_contain_text("look.strength is wrong")
    expect(card.get_by_label("Strength of the look")).to_have_value("7")

    card.get_by_label("as a vibe named").fill("mine")
    card.get_by_role("button", name="Save as vibe").click()
    expect(message).to_contain_text("Saved the vibe.")
    # What you typed elsewhere stays.
    expect(card.get_by_label(re.compile("^Vibe"))).to_contain_text("mine")
    expect(card.get_by_label("Strength of the look")).to_have_value("7")
    assert config().vibes["mine"]["look"]["preset"] is None

    other = load_revision(outings, day).model_dump(by_alias=True)
    other |= {"alternative": "b", "revision": 1}
    other["settings"]["length"] = 25
    Revision.model_validate(other).save(place / "edits/b/r0001.json")
    facts = {"at": datetime.now(UTC), "actor": "claude", "command": "assemble"}
    line = Edit(alternative="b", revision=1, **facts)
    (place / HISTORY).write_text(
        f"{line.model_dump_json()}\n{(place / HISTORY).read_text()}"
    )
    page.reload()
    card.get_by_text("History (2)").click()
    expect(card.locator("code")).to_have_text([re.compile("^set "), "assemble"])
    card.get_by_text("Settings", exact=True).click()
    length = card.get_by_label("Length, in seconds")
    length.fill("12")
    length.fill("30")  # Put back, so the restored length must show.
    card.get_by_role("button", name="Restore b, 1").click()
    expect(message).to_have_text("Went back to alternative b, 1.")
    expect(length).to_have_value("25")
    expect(card).to_contain_text("alternative b, revision 1")
    restore = "edit restore 2027-03-04 1 --alternative b"
    assert activities(outings)[-1].command == restore

    folder_card = page.locator("#saved section", has_text="Settings of this folder")
    folder_card.get_by_text("Sizes and quality").click()
    edge = folder_card.get_by_label("square, long edge")
    edge.fill("720")
    folder_card.get_by_role("button", name="Save").last.click()
    expect(message).to_have_text("Saved the settings.")
    assert presets(outings).formats["square"].long_edge == 720
    # An emptied field shows its value again, also if that didn't change.
    high = folder_card.get_by_label("draft, long edge")
    high.fill("")
    folder_card.get_by_label("dji").first.fill("-1")
    folder_card.get_by_role("button", name="Save").last.click()
    expect(high).to_have_value("1280")
    expect(folder_card.get_by_label("dji").first).to_have_value("-1")
    assert folder_settings(outings).clock_offsets == {}
    # The file says nothing about its colour, until you do.
    expect(card).to_contain_text("c001: there is so little contrast")
    folder_card.get_by_label("dji").last.select_option("dlog")
    folder_card.get_by_role("button", name="Save").nth(2).click()
    expect(card).not_to_contain_text("colour_profiles.dji")
    assert folder_settings(outings).colour_profiles == {"dji": "dlog"}
    assert errors == []


def test_a_draft_plays_with_its_timeline_in_chrome(
    address, folder, chrome, monkeypatch
):
    for name in ("landscape.mp4", "late_start.mp4"):
        shutil.copy(SYNTHETIC / name, folder.root)
    tiny = {
        "long_edge": 160
    }  # The timeline doesn't depend on the size of the pictures.
    FolderSettings(presets={"proxy": tiny, "draft": tiny}).save(
        folder.state / "folder.json"
    )
    scan(folder)
    files = [Entry(id=file.id, path=file.path) for file in library(folder).files]
    outing = Outing(id="day", files=files, label="", date="2027-03-04")
    other = Outing(id="other", files=[], label="", date="2027-03-05")
    Outings(outings=[outing, other], ungrouped=[]).save(folder.state / "outings.json")
    # Apple's code crashes in the processes of the mutation tests.
    monkeypatch.setattr("pocketmagpie.analyse.find_subjects", lambda _: [])
    beats = [n / 2 for n in range(32)]
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda _: (beats, beats[::4]))
    make_proxies(folder, outing)
    analyse(folder, outing)
    add_song(folder, outing, SYNTHETIC / "clicks.flac")
    analyse_song(folder, outing)
    # It starts on the third beat of a bar.
    change_settings(
        folder, outing, {"length": 4, "song": {"start": 1}, "formats": ["square"]}
    )
    assemble(folder, outing, alternatives=2)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review/{outing.id}")
    expect(page.locator("#review")).to_contain_text("There is no draft yet")
    render(folder, outing, final=False)
    video = page.locator("#draft")
    expect(video).to_have_attribute("src", re.compile("-r1-draft-"))
    expect(video).to_have_js_property("readyState", 4)
    cut = load_revision(folder, outing)
    assert page.locator("#clips li").count() == len(cut.clips) > 1

    shown = json.loads(ask(address, f"/api/review?id={outing.id}")[2])
    song = shown["timeline"]["song"]
    assert song["beats"] == [n / 2 for n in range(9)]
    assert song["downbeats"] == [1, 3]
    assert [(b["start"], b["end"]) for b in song["bands"]] == [
        (0, 1),
        (1, 3),
        (3, 4),
    ]
    assert len(song["peaks"]) == 4 * song["peaks_per_second"]

    # Without an outing in the address, a chosen draft and the video stay too.
    page.get_by_role("link", name="Review").click()
    page.get_by_role("button", name="Play", exact=True).click()
    page.wait_for_timeout(200)  # Two more answers, polled every 50 ms.
    expect(page.get_by_role("button", name="Pause")).to_be_visible()
    page.get_by_role("button", name="Pause").click()
    video.evaluate("video => (video.currentTime = 0)")

    assert json.loads(ask(address, "/api/review?id=other")[2])["drafts"] == []
    # The pictures on the timeline, also of a moment after the end.
    still = f"/still/{cut.clips[0].file}?at="
    for at in ("0", "99"):
        assert ask(address, still + at)[2].startswith(b"\xff\xd8")
    assert ask(address, still + "x")[0] == 404

    page.locator("body").press("ArrowRight")
    expect(page.locator("#clock")).to_have_text("0.5 / 4.0 s")
    page.locator("#clips button").first.press("Enter")
    expect(page.locator("#clock")).to_have_text("0.0 / 4.0 s")
    strip = page.locator("#song").bounding_box()
    page.locator("#song").click(position={"x": strip["width"] * 0.9, "y": 10})
    expect(page.locator("#clock")).to_have_text("3.6 / 4.0 s")
    last = cut.clips[-1]
    expect(page.locator("#clip")).to_contain_text(f"Clip {last.slot}: {last.shot}")
    page.locator("body").press("ArrowLeft")
    expect(page.locator("#clock")).to_have_text("3.5 / 4.0 s")
    page.get_by_role("button", name="Export…").click()
    expect(page.locator("#decide")).to_contain_text("alternative a, revision 1")
    page.get_by_role("button", name="Not now").click()

    # Another program switches to the other alternative, which has its own drafts.
    edit.pick(folder, outing, "b")
    older = page.locator("#review")
    expect(older).to_contain_text("This draft is of an earlier cut.")
    expect(page.get_by_role("button", name="Export…")).to_be_hidden()
    render(folder, outing, final=False)
    expect(video).to_have_attribute("src", re.compile("-r1b-draft-"))
    expect(page.locator("#clock")).to_have_text("3.5 / 4.0 s")
    other = load_revision(folder, outing)
    expect(page.locator("#clip")).to_contain_text(other.clips[-1].why)
    edit.pick(folder, outing, "a")
    render(folder, outing, final=False)
    expect(video).to_have_attribute("src", re.compile("-r1-draft-"))
    page.get_by_label("Draft").select_option(index=0)
    expect(video).to_have_attribute("src", re.compile("-r1b-draft-"))
    edit.pick(folder, outing, "b")
    render(folder, outing, final=False)
    expect(older).not_to_contain_text("This draft is of an earlier cut.")
    page.get_by_label("Draft").select_option(index=1)
    expect(video).to_have_attribute("src", re.compile("-r1-draft-"))
    expect(older).to_contain_text("This draft is of an earlier cut.")
    # Play from just before the end, rather than wait for all of it.
    video.evaluate("video => (video.currentTime = video.duration - 0.2)")
    page.locator("body").press(" ")
    expect(page.get_by_role("button", name="Pause")).to_be_visible()
    expect(page.locator("#clock")).to_have_text("4.0 / 4.0 s")

    broken = outing_folder(folder, outing) / "edits/a/r0001.json"
    broken.write_text("{")
    expect(page.locator("#review-empty")).to_contain_text("r0001.json")
    # The other drafts can still be chosen.
    page.get_by_label("Draft").select_option(index=0)
    expect(video).to_have_attribute("src", re.compile("-r1b-draft-"))
    assert errors == []
