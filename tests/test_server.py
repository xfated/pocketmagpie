import http.client
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from unittest.mock import ANY

import pytest
from helpers import add_question_of, ffmpeg, look_at_every_clip
from playwright.sync_api import expect, sync_playwright
from test_talk import claude
from typer.testing import CliRunner

from pocketmagpie import (
    cards,
    chat,
    edit,
    health,
    questions,
    samples,
    server,
    talk,
    techniques,
    tools,
    tracks,
)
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
from pocketmagpie.comments import add_comment, comments, finish_comment, sort_comment
from pocketmagpie.health import Health
from pocketmagpie.notes import set_brief, set_note
from pocketmagpie.pipeline import set_settings
from pocketmagpie.pitches import Pitch, Pitches, StoryShot, pitches
from pocketmagpie.project import (
    ProjectSettings,
    SongSettings,
    change_settings,
    project_folder,
    project_settings,
)
from pocketmagpie.proxies import make_proxies, proxy_path
from pocketmagpie.reference import references_folder
from pocketmagpie.render import Rendered, render, render_step
from pocketmagpie.scan import File, Library, Video, library, scan
from pocketmagpie.song import Bar, Song, Waveform, analyse_song, song_step
from pocketmagpie.songs import take
from pocketmagpie.state import (
    Brief,
    FolderSettings,
    Moment,
    Moments,
    UserError,
    active_folder,
    activities,
    open_folder,
    recorded,
)
from pocketmagpie.taste import add_taste, taste_rows
from pocketmagpie.tools import ToolError
from pocketmagpie.variants import add_variant
from pocketmagpie.vet import Vetting
from pocketmagpie.watch import ClipNotes, ClipResult, Event

__all__ = ["claude"]

SYNTHETIC = Path(__file__).parent / "synthetic"
FACTS = dict.fromkeys(["primaries", "transfer", "matrix"]) | {"bit_depth": 8}
FACTS |= {"width": 64, "height": 36, "rotation": 0, "start": 0, "duration": 1}
VIDEO = Video(fps=30, nominal_fps=30, **FACTS)


@pytest.fixture
def address(monkeypatch):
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
    with (
        sync_playwright() as playwright,
        # No computer of CI has a graphics chip, and no test needs one.
        playwright.chromium.launch(channel="chrome", args=["--disable-gpu"]) as chrome,
    ):
        yield chrome


@pytest.fixture
def chrome(browser):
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


def test_a_port_in_use_says_what_to_do():
    with server.listen(0) as listener:
        port = str(listener.getsockname()[1])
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
    monkeypatch.setattr(server, "choose_folder", lambda: None)
    _, _, body = ask(address, "/api/folder/choose", "POST", **ours)
    assert json.loads(body) == both
    assert post(address, "folder/open", path=str(folder.root))[0] == 200
    assert active_folder() == folder
    assert activities(folder)[-1].command == f"open {folder.root}"
    found = status(address)
    assert (found["project"]["clips"]["total"], found["next"]) == (0, "pmag scan")


def test_the_page_is_opened_again_with_the_key_but_only_for_this_app(
    address, monkeypatch
):
    opened = []
    monkeypatch.setattr(
        server.tools, "open_page", lambda url: opened.append(url) or True
    )
    for headers in (
        {"Origin": "http://evil.example"},
        {"Origin": f"http://{address}", "Host": "evil.example"},
        {"Origin": f"http://{address}", "Sec_Fetch_Site": "cross-site"},
        {},
    ):
        assert ask(address, "/api/page", "POST", **headers)[0] == 403
    assert opened == []

    code, _, body = ask(address, "/api/page", "POST", Origin=f"http://{address}")
    assert (code, json.loads(body)) == (200, {"opened": True})
    assert opened == [f"http://{address}/#key=key"]
    assert b"key" not in body.replace(b"opened", b"")


def test_a_problem_the_user_can_fix_is_explained(address, folder):
    folder.root.rename(folder.root.with_name("Gone"))
    assert ask(address, "/api/folder")[0] == 200
    status, _, body = ask(address, "/api/status")
    assert status == 400
    assert "is not a folder" in json.loads(body)["error"]


def test_the_page_is_served_and_cannot_be_framed(address, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    status, _, body = ask(address, "/")
    assert (status, b"PocketMagpie" in body) == (200, True)
    assert json.loads(ask(address, "/api/folder")[2]) == {"folder": None, "recent": []}


SAFETY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-cache",
}


@pytest.mark.parametrize(
    ("path", "method", "headers", "status"),
    [
        ("/api/folder", "GET", {}, 200),
        ("/api/folder", "GET", {"Host": "evil.example"}, 403),
        ("/api/folder/choose", "POST", "no key", 403),
    ],
    ids=["allowed", "bad host", "missing key"],
)
def test_every_answer_carries_the_safety_headers(
    address, path, method, headers, status
):
    if headers == "no key":
        headers = {"Origin": f"http://{address}"}
    code, answer, _ = ask(address, path, method, **headers)
    assert code == status
    assert {name: answer[name] for name in SAFETY_HEADERS} == SAFETY_HEADERS


def add_clip(folder, file_id="f_a"):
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
    monkeypatch.setattr(tools, "_run", lambda *_, **__: b"/Movies/Trip /\n")
    assert str(tools.choose_folder()) == "/Movies/Trip "

    def cancel(*_, **__):
        raise ToolError("osascript failed: execution error: User cancelled. (-128)")

    monkeypatch.setattr(tools, "_run", cancel)
    assert tools.choose_folder() is None


@pytest.fixture
def trip(folder):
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
    Library(files=files).save(folder.state / "library.json")
    return folder


def hours(number):
    return timedelta(hours=number)


def post(address, name, /, **details):
    headers = {"Origin": f"http://{address}", "Pmag_Key": "key"}
    body = json.dumps(details)
    status, _, answer = ask(address, f"/api/{name}", "POST", body=body, **headers)
    return status, json.loads(answer)


def test_a_thumbnail_is_made_for_each_clip_that_a_scan_finds(address, folder):
    shutil.copy(SYNTHETIC / "landscape.mp4", folder.root)
    (folder.root / "broken.mp4").write_bytes(b"not a video")
    found = scan(folder)
    assert (found.videos, list(found.unreadable)) == (1, ["broken.mp4"])
    [file] = library(folder).files
    status, headers, body = ask(address, f"/thumbnail/{file.id}")
    assert (status, headers["Content-Type"]) == (200, "image/jpeg")
    assert body[:2] == b"\xff\xd8"


def add_cut(folder, revision):
    clip = Clip(slot=1, shot="c001_w01", file="f_1", **{"in": 0.5, "out": 2}, why="")
    clip.speed = 0.5
    head = Head(alternative="a", revision=revision)
    edits = folder.state / "project/edits"
    facts = {"parent": None, "command": "assemble", "clips": [clip]}
    settings = ProjectSettings(vibe="calm", formats=["square"])
    cut = Revision(**head.model_dump(), **facts, settings=settings)
    cut.save(edits / f"a/r{revision:04}.json")
    head.save(edits / "head.json")


def status(address):
    return json.loads(ask(address, "/api/status")[2])


def test_status_says_claude_is_working_with_its_last_command_of_this_chat(
    address, trip, monkeypatch
):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    with recorded("brief"):
        pass
    assert status(address)["claude"] is None
    with chat.chat_lock():
        assert status(address)["claude"] == {"last": None}
        with recorded("notes"):
            pass
        monkeypatch.setenv("PMAG_ACTOR", "you-terminal")
        with recorded("status"):
            pass
        last = status(address)["claude"]["last"]
        unknown_start = chat.RunningChat(pid=0, pane=None)
        monkeypatch.setattr(chat, "running_chat", lambda: unknown_start)
        assert status(address)["claude"] == {"last": None}
    assert last["command"] == "notes"
    assert datetime.fromisoformat(last["at"]) == activities(trip)[-2].at


def test_status_shows_the_cut(address, trip):
    add_cut(trip, 1)
    shown = status(address)["project"]["cut"]
    assert shown.pop("inputs")
    assert shown == {
        "alternative": "a",
        "revision": 1,
        "length": 3,
        "formats": ["square"],
        "look": "muted_film",
        "vibe": "calm",
        "shots": [{"file": "f_1", "clip": "c001", "at": 1.25}],
    }


def test_only_videos_that_a_render_made_are_shown(address, trip, monkeypatch):
    add_cut(trip, 1)
    made = []

    def render(folder, **how):
        made.append(how)
        return Rendered(files=[], revision=1, warnings=[])

    revealed = []
    monkeypatch.setattr(server, "render", render)
    monkeypatch.setattr(server, "show_in_finder", revealed.append)
    draft = "2027-03-04-square-r1-draft-0123abcd.mp4"
    final = "2027-03-04-reels_vertical-r12-0123abcd.mp4"
    old = "renamed-square-r3-0123abcd.mp4"
    exports, renders = trip.root / "Exports", trip.state / "renders"
    for n, path in enumerate(
        [renders / draft, exports / final, exports / old, exports / "my own.mp4"]
    ):
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"0123456789")
        os.utime(path, (n, n))
    step = render_step(trip, final=False)
    step.run(lambda: (None, [renders / draft]))

    def shown():
        return [
            (v["name"], v["format"], v["revision"], v["final"], v["current"])
            for v in status(address)["project"]["videos"]
        ]

    assert shown() == [
        (old, "square", 3, True, False),
        (final, "reels_vertical", 12, True, False),
        (draft, "square", 1, False, True),
    ]
    add_cut(trip, 2)
    assert shown()[2] == (draft, "square", 1, False, False)

    assert ask(address, f"/made/{draft}", Range="bytes=2-4")[2] == b"234"
    assert post(address, "reveal", name=final) == (200, {})
    assert revealed == [exports / final]
    assert ask(address, "/made/my%20own.mp4")[0] == 404
    assert ask(address, "/api/reveal", "POST", body="{}")[0] == 403
    (exports / old).unlink()
    (exports / old).symlink_to(exports / "my own.mp4")
    assert ask(address, f"/made/{old}")[0] == 404

    for confirmed in (None, "seen"):
        details = {"confirmed": confirmed, "folder": str(trip.root)}
        assert post(address, "render", **details)[0] == 200
    assert made == [
        {"final": False, "confirmed": None},
        {"final": True, "confirmed": "seen"},
    ]
    commands = [activity.command for activity in activities(trip)[-2:]]
    assert commands == ["render --draft", "render --final"]


def test_a_draft_and_a_final_belong_to_the_cut_that_made_them(address, trip):
    add_cut(trip, 1)
    renders, exports = trip.state / "renders", trip.root / "Exports"
    draft = renders / "trip-square-r1-draft-0123abcd.mp4"
    final = exports / "trip-square-r1-0123abcd.mp4"
    renders.mkdir()
    exports.mkdir()
    (exports / "gone-square-r1-0123abcd.mp4").symlink_to("nothing")
    for made, at in ((draft, 3), (final, 2)):
        made.touch()
        os.utime(made, (at, at))
        step = render_step(trip, final=made == final)
        step.run(lambda made=made: (None, [made]))

    def videos():
        shown = status(address)["project"]
        return [(v["name"], v["current"]) for v in shown["videos"]], shown["cut"]

    assert videos()[0] == [(draft.name, True), (final.name, True)]
    add_cut(trip, 7)
    found, cut = videos()
    assert (found, cut["revision"]) == ([(draft.name, False), (final.name, False)], 7)


def test_the_final_video_is_shown_on_the_project_and_first_in_exports(
    address, trip, chrome, monkeypatch
):
    revealed = []
    monkeypatch.setattr(server, "show_in_finder", revealed.append)
    add_cut(trip, 1)
    renders, exports = trip.state / "renders", trip.root / "Exports"
    renders.mkdir()
    exports.mkdir()
    older = exports / "trip-square-r1-1111aaaa.mp4"
    final = exports / "trip-square-r1-2222bbbb.mp4"
    draft = renders / "trip-square-r1-draft-3333cccc.mp4"
    for at, made in enumerate((older, final, draft), 1):
        made.touch()
        os.utime(made, (at, at))
    render_step(trip, final=True).run(lambda: (None, [final]))
    render_step(trip, final=False).run(lambda: (None, [draft]))

    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    shown = page.locator("#reels .finals")
    expect(shown).to_contain_text("Final video")
    expect(shown.locator("li")).to_have_count(1)
    expect(shown).to_contain_text("current cut")
    shown.get_by_role("button", name="Reveal in Finder").click()
    expect(page.locator("body")).not_to_have_attribute("inert", "")
    assert revealed == [final]

    add_cut(trip, 2)
    expect(shown).not_to_contain_text("current cut")
    page.get_by_role("link", name="Exports", exact=True).click()
    finals = page.locator("#made .finals")
    expect(finals.locator("li")).to_have_count(2)
    expect(page.locator("#made li").first).to_contain_text(final.name)
    expect(page.locator("#made summary")).to_have_text("Earlier drafts (1)")
    assert errors == []


def test_a_part_comment_on_an_older_revision_is_saved_with_both_and_can_be_reopened(
    address, trip
):
    add_cut(trip, 1)
    add_cut(trip, 2)
    body = {"folder": str(trip.root), "text": "x", "start": 0.5, "end": 2.0}
    body |= {"alternative": "a", "revision": 1}
    assert post(address, "comment", **body)[0] == 200
    [saved] = comments(trip)
    assert (saved.start, saved.end, saved.revision) == (0.5, 2.0, 1)
    finish_comment(trip, saved.id, "Done")
    assert post(address, "reopen", folder=str(trip.root), id=saved.id)[0] == 200
    assert comments(trip)[0].done is None


def test_a_spot_comment_is_saved_and_recorded_as_the_command_that_makes_it(
    address, trip
):
    add_cut(trip, 1)
    add_cut(trip, 2)
    body = {"folder": str(trip.root), "text": "x", "start": 0.5, "end": None}
    body |= {"alternative": "a", "revision": 1}
    body["spot"] = {"x": 0.25, "y": 0.75, "format": "square"}
    assert post(address, "comment", **body)[0] == 200
    [saved] = comments(trip)
    assert (saved.revision, saved.x, saved.y, saved.format) == (1, 0.25, 0.75, "square")
    assert [line.command for line in activities(trip)][-1] == (
        "comment --at 0.5 --revision 1 --alternative a "
        "--x 0.25 --y 0.75 --format <name> -- <text>"
    )


def test_a_spot_format_that_is_not_a_name_is_refused_unread(address, trip):
    add_cut(trip, 1)
    body = {"folder": str(trip.root), "text": "x", "start": 0.5, "end": None}
    body |= {"alternative": "a", "revision": 1}
    body["spot"] = {"x": 0.5, "y": 0.5, "format": "Q" * 5000}
    status, answer = post(address, "comment", **body)
    assert status == 400 and "Q" * 41 not in json.dumps(answer)


def wait_for(check):
    end = time.monotonic() + 5
    while not check():
        assert time.monotonic() < end
        time.sleep(0.02)


def test_proxies_are_made_and_can_be_stopped(address, trip, monkeypatch):
    shutil.copy(SYNTHETIC / "landscape.mp4", trip.root / "a.mp4")
    project = {"folder": str(trip.root)}

    def first():
        return status(address)["project"]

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
    assert post(address, "stop", **project)[0] == 400
    answers = []
    working = threading.Thread(
        target=lambda: answers.append(post(address, "proxies", **project))
    )
    working.start()
    half = {"ready": 1, "total": 2, "working": True}
    wait_for(lambda: first()["clips"] == half)
    assert first()["ours"] is True
    assert post(address, "proxies", **project)[0] == 400
    assert post(address, "tracks/new", **project, name="Grand")[0] == 200
    assert first()["ours"] is True
    assert post(address, "stop", **project)[0] == 200
    working.join()
    assert answers == [(400, {"error": "Stopped."})]
    assert first()["clips"] == half | {"working": False}

    monkeypatch.setattr("pocketmagpie.proxies._make", lambda *_: None)
    code, made = post(address, "proxies", **project)
    assert (code, made["ready"]) == (200, 2)
    shown = json.loads(ask(address, "/api/activity")[2])["commands"]
    last = shown[0]
    assert (last["command"], last["actor"]) == ("proxies", "you-ui")
    assert [line["result"] for line in shown][::-1][-2:] == ["stopped", "ok"]


def test_a_render_started_outside_the_app_can_be_stopped_in_chrome(
    address, trip, chrome, monkeypatch
):
    add_cut(trip, 1)
    started = threading.Event()

    def make(*_, **__):
        started.set()
        tools._run("sleep", ["/bin/sleep", "60"], 120)

    monkeypatch.setattr("pocketmagpie.render.render_cut", make)
    page, errors = chrome
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render, trip, final=False)
        assert started.wait(5)
        assert status(address)["project"]["ours"] is False
        page.goto(f"http://{address}/#key=key")
        page.get_by_role("link", name="Exports", exact=True).click()
        exports = page.locator("#exports")
        exports.get_by_role("button", name="Stop", exact=True).click()
        with pytest.raises(UserError, match="was cancelled"):
            running.result(10)
    code, answer = post(address, "stop", folder=str(trip.root))
    assert (code, answer) == (400, {"error": "Nothing is rendering."})
    shown = json.loads(ask(address, "/api/activity")[2])["commands"]
    assert shown[-1]["command"] == "render --cancel"
    assert errors == []


def test_chrome_can_only_look_until_it_has_the_key(address, trip, chrome, monkeypatch):
    add_cut(trip, 1)

    def make(*_):
        assert tools.stop.get().wait(5)
        raise KeyboardInterrupt

    monkeypatch.setattr("pocketmagpie.proxies._make", make)
    page, errors = chrome
    page.goto(f"http://{address}")
    page.get_by_role("button", name="Make playable copies").first.click()
    expect(page.get_by_role("status")).to_contain_text("can only look")

    page.goto(f"http://{address}/#key=key")
    page.reload()
    assert page.url == f"http://{address}/"
    page.get_by_role("button", name="Make playable copies").first.click()
    page.get_by_role("button", name="Stop", exact=True).click()
    expect(page.get_by_role("status")).to_have_text("Stopped.")

    page.get_by_role("link", name="Exports", exact=True).click()
    add_cut(trip, 2)
    dialog = page.locator("#decide")
    reel = page.locator("#made section")
    expect(reel).to_contain_text("revision 2")
    reel.get_by_role("button", name="Render final…").click()
    expect(dialog).to_contain_text("revision 2")
    dialog.get_by_role("button", name="Not now").click()
    expect(dialog).to_be_hidden()
    add_cut(trip, 3)
    expect(reel).to_contain_text("revision 3")
    reel.get_by_role("button", name="Render final…").click()
    add_cut(trip, 4)
    dialog.get_by_role("button", name="Render final").click()
    expect(page.get_by_role("status")).to_contain_text("changed after you saw it")

    page.get_by_role("link", name="Activity").click()
    commands = page.locator("#commands tr", has_text="You, here")
    expect(commands).to_contain_text(["--final", "proxies"])
    assert errors == []


def test_home_says_claude_is_working_and_where_the_next_step_is_in_chrome(
    address, folder, chrome, monkeypatch
):
    page, errors = chrome
    page.goto(f"http://{address}")
    expect(page.locator("#next")).to_contain_text("Next, in a terminal: pmag scan")
    expect(page.locator("#claude")).to_be_empty()
    with chat.chat_lock():
        expect(page.locator("#claude")).to_contain_text("Claude is working.")
        expect(page.locator("#claude")).to_contain_text("hasn't run a command yet")
        monkeypatch.setenv("PMAG_ACTOR", "claude")
        with recorded("notes"):
            pass
        expect(page.locator("#claude")).to_contain_text("Last: pmag notes at ")
        expect(page.locator("#next")).to_contain_text("Next, in the chat: pmag scan")
    expect(page.locator("#claude")).to_be_empty()
    expect(page.locator("#next")).to_contain_text("Next, in a terminal: pmag scan")
    assert errors == []


def test_a_broken_file_hides_only_its_own_details(address, trip):
    def details():
        return json.loads(ask(address, "/api/details")[2])

    known = library(trip)
    known.files[0].camera = "dji"
    known.save(trip.state / "library.json")
    first = trip.state / "project"
    (trip.state / "folder.json").write_text("{")
    first.mkdir(parents=True)
    (first / "project.json").write_text("{")
    found = details()
    assert "folder.json" in found["settings"]["error"]
    assert "project.json" in found["project"]["saved"]["error"]
    assert "folder.json" in found["project"]["warnings"]["error"]
    footage = {"kinds": {"video": 3, "photo": 1}, "cameras": {"dji": 1}, "seconds": 3}
    footage |= {"days": ["2027-03-04"] * 2, "duplicates": 1, "missing": 1}
    assert found["footage"] == footage
    (trip.state / "library.json").write_text("{")
    (trip.state / "folder.json").unlink()
    assert details()["settings"]["colour_profiles"] == {}
    (trip.state / "cache").mkdir()
    (trip.state / "cache/part").write_bytes(b"12345")
    sizes = {"proxies": 0, "cache": 5, "renders": 0, "Exports": 0}
    assert details()["storage"] == sizes


def test_details_show_the_settings_and_the_history_and_change_nothing_in_chrome(
    address, trip, chrome
):
    add_cut(trip, 1)
    known = library(trip)
    known.files[0].camera = "dji"
    known.save(trip.state / "library.json")
    place = trip.state / "project"
    ProjectSettings(vibe="calm", formats=["square"]).save(place / "project.json")
    bar = Bar(start=0, end=9, energy=0, band="low")
    Song(duration=9, beats=[1], downbeats=[1], bars=[bar]).save(place / "beats.json")
    song_step(trip).run(lambda: (None, []))
    flat = {known.files[0].id: [Tone(light=0.4, black=0.2, white=0.5)]}
    Shots(shots=[], lengths={}, tones=flat).save(place / "shots.json")
    FolderSettings(colour_profiles={"dji": "dlog"}).save(trip.state / "folder.json")
    formats = ["feed_portrait", "square"]
    set_settings(trip, {"formats": formats}, "set formats=feed_portrait,square")
    other = load_revision(trip).model_dump(by_alias=True)
    other |= {"alternative": "b", "revision": 1}
    Revision.model_validate(other).save(place / "edits/b/r0001.json")
    facts = {"at": datetime.now(UTC), "actor": "claude", "command": "assemble"}
    line = Edit(alternative="b", revision=1, **facts)
    (place / HISTORY).write_text(
        f"{line.model_dump_json()}\n{(place / HISTORY).read_text()}"
    )
    before = activities(trip)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.get_by_role("link", name="Details").click()
    card = page.locator("#saved section").nth(1)
    expect(card).to_contain_text("revision 2")
    card.get_by_text("Settings", exact=True).click()
    expect(card.get_by_text("Length, in seconds")).to_be_visible()
    expect(card.get_by_text("Formats", exact=True)).to_be_visible()
    card.get_by_text("History (2)").click()
    expect(card.locator("code")).to_have_text([re.compile("^set "), "assemble"])
    folder_card = page.locator("#saved section", has_text="Settings of this folder")
    expect(folder_card.get_by_text("dji")).to_be_visible()
    expect(page.locator("#details form")).to_have_count(0)
    expect(
        page.locator("#details input, #details select, #details button")
    ).to_have_count(0)
    assert project_settings(trip).formats == formats
    assert activities(trip) == before
    assert errors == []


def test_a_draft_plays_with_its_timeline_in_chrome(
    address, folder, chrome, monkeypatch
):
    for name in ("landscape.mp4", "late_start.mp4"):
        shutil.copy(SYNTHETIC / name, folder.root)
    tiny = {"long_edge": 160}
    FolderSettings(presets={"proxy": tiny, "draft": tiny}).save(
        folder.state / "folder.json"
    )
    scan(folder)
    # Apple's code crashes in the processes of the mutation tests.
    monkeypatch.setattr("pocketmagpie.analyse.find_subjects", lambda _: [])
    beats = [n / 2 for n in range(32)]
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda _: (beats, beats[::4]))
    make_proxies(folder)
    analyse(folder)
    take(folder, SYNTHETIC / "clicks.flac", None)
    analyse_song(folder)
    change_settings(folder, {"length": 4, "song": {"start": 1}, "formats": ["square"]})
    assemble(folder, alternatives=2)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review")
    expect(page.locator("#review")).to_contain_text("There is no draft yet")
    render(folder, final=False)
    video = page.locator("#draft")
    expect(video).to_have_attribute("src", re.compile("-r1-draft-"))
    expect(video).to_have_js_property("readyState", 4)
    cut = load_revision(folder)
    assert page.locator("#clips li").count() == len(cut.clips) > 1

    shown = json.loads(ask(address, "/api/review")[2])
    song = shown["timeline"]["song"]
    assert song["beats"] == [n / 2 for n in range(9)]
    assert song["downbeats"] == [1, 3]
    assert [(b["start"], b["end"]) for b in song["bands"]] == [
        (0, 1),
        (1, 3),
        (3, 4),
    ]
    assert len(song["peaks"]) == 4 * song["peaks_per_second"]

    page.get_by_role("link", name="Review").click()
    page.get_by_role("button", name="Play", exact=True).click()
    page.wait_for_timeout(200)  # Two more answers, polled every 50 ms.
    expect(page.get_by_role("button", name="Pause")).to_be_visible()
    page.get_by_role("button", name="Pause").click()
    video.evaluate("video => (video.currentTime = 0)")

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

    page.locator("body").press("c")
    page.keyboard.type("- too long on the boats")
    page.keyboard.press("Enter")
    listed = page.locator("#comments li")
    expect(listed).to_contain_text("3.5 s")
    read = ["comments", "--json"]
    said = json.loads(CliRunner().invoke(app, read).stdout)["comments"][0]
    assert (said["text"], said["start"], said["end"], said["revision"]) == (
        "- too long on the boats",
        3.5,
        None,
        1,
    )
    assert [clip["slot"] for clip in said["clips"]] == [last.slot]
    assert said["clips"][0]["clip"].startswith("c")
    recorded = [
        line.command
        for line in activities(folder)
        if line.command.startswith("comment ")
    ]
    assert recorded[-1] == "comment --at 3.5 --revision 1 --alternative a -- <text>"
    done = ["--done", "1", "--note", "Cut it shorter"]
    assert CliRunner().invoke(app, [*read, *done]).exit_code == 0
    expect(listed).to_contain_text("Done: Cut it shorter")
    page.get_by_role("button", name="Open again").click()
    expect(listed).to_contain_text("Open")
    video.evaluate("video => (video.currentTime = 0)")
    page.get_by_role("button", name="3.5 s").click()
    expect(page.locator("#clock")).to_have_text("3.5 / 4.0 s")
    strip = page.locator("#song").bounding_box()
    page.mouse.move(strip["x"] + strip["width"] * 0.25, strip["y"] + 10)
    page.mouse.down()
    page.mouse.move(strip["x"] + strip["width"] * 0.5, strip["y"] + 10)
    page.mouse.up()
    expect(page.locator("#moment")).to_have_text("From 1.0 s to 2.0 s")
    page.keyboard.type("This part drags")
    page.keyboard.press("Enter")
    expect(listed).to_have_count(2)
    second = json.loads(CliRunner().invoke(app, read).stdout)["comments"][1]
    assert (second["start"], second["end"]) == pytest.approx((1, 2), abs=0.05)

    video.evaluate("video => (video.currentTime = 1)")
    expect(page.locator("#clock")).to_have_text("1.0 / 4.0 s")
    box = video.bounding_box()
    size = video.evaluate("video => [video.videoWidth, video.videoHeight]")
    scale = min(box["width"] / size[0], box["height"] / size[1])
    width, height = size[0] * scale, size[1] * scale
    left = (box["width"] - width) / 2
    top = (box["height"] - height) / 2
    video.click(position={"x": left + width * 0.25, "y": top + height * 0.75})
    expect(page.locator("#moment")).to_have_text("At 1.0 s, on this spot")
    marker = page.locator("#spots span")
    expect(marker).to_have_count(1)
    page.keyboard.type("This buoy")
    page.keyboard.press("Enter")
    expect(listed).to_have_count(3)
    expect(listed.filter(has_text="This buoy")).to_contain_text("1.0 s, on a spot")
    third = json.loads(CliRunner().invoke(app, read).stdout)["comments"][2]
    assert (third["x"], third["y"]) == pytest.approx((0.25, 0.75), abs=0.01)
    assert (third["start"], third["format"]) == (1, "square")
    assert third["still"].endswith("comment-3.jpg")
    expect(marker).to_have_attribute("title", "This buoy")
    at = marker.bounding_box()
    assert at["x"] + at["width"] / 2 == pytest.approx(
        box["x"] + left + width * 0.25, abs=2
    )
    assert at["y"] + at["height"] / 2 == pytest.approx(
        box["y"] + top + height * 0.75, abs=2
    )
    video.evaluate("video => (video.currentTime = 3)")
    expect(marker).to_have_count(0)

    listing = project_folder(folder) / "comments.json"
    listing.write_text("{")
    expect(page.locator("#review-empty")).to_contain_text("comments.json")
    expect(video).to_be_visible()
    expect(page.locator("#clips li")).not_to_have_count(0)
    listing.unlink()
    expect(page.locator("#review-empty")).to_be_empty()
    video.evaluate("video => (video.currentTime = 3.5)")
    expect(page.locator("#clock")).to_have_text("3.5 / 4.0 s")

    page.get_by_role("button", name="Export…").click()
    expect(page.locator("#decide")).to_contain_text("alternative a, revision 1")
    page.get_by_role("button", name="Not now").click()

    edit.pick(folder, "b")
    older = page.locator("#review")
    expect(older).to_contain_text("This draft is of an earlier cut.")
    expect(page.get_by_role("button", name="Export…")).to_be_hidden()
    render(folder, final=False)
    expect(video).to_have_attribute("src", re.compile("-r1b-draft-"))
    expect(page.locator("#clock")).to_have_text("3.5 / 4.0 s")
    other = load_revision(folder)
    expect(page.locator("#clip")).to_contain_text(cards.plain_why(other.clips[-1].why))
    edit.pick(folder, "a")
    render(folder, final=False)
    expect(video).to_have_attribute("src", re.compile("-r1-draft-"))
    page.get_by_label("Draft", exact=True).select_option(index=0)
    expect(video).to_have_attribute("src", re.compile("-r1b-draft-"))
    edit.pick(folder, "b")
    render(folder, final=False)
    expect(older).not_to_contain_text("This draft is of an earlier cut.")
    page.get_by_label("Draft", exact=True).select_option(index=1)
    expect(video).to_have_attribute("src", re.compile("-r1-draft-"))
    expect(older).to_contain_text("This draft is of an earlier cut.")
    video.evaluate("video => (video.currentTime = video.duration - 0.2)")
    page.locator("body").press(" ")
    expect(page.get_by_role("button", name="Pause")).to_be_visible()
    expect(page.locator("#clock")).to_have_text("4.0 / 4.0 s")

    broken = project_folder(folder) / "edits/a/r0001.json"
    broken.write_text("{")
    expect(page.locator("#review-empty")).to_contain_text("r0001.json")
    page.get_by_label("Draft", exact=True).select_option(index=0)
    expect(video).to_have_attribute("src", re.compile("-r1b-draft-"))
    assert errors == []


def keep_pitches(folder, *numbers):
    shot = StoryShot(clip="c001", start=0, end=1, see="Waves", why="Opens")
    facts = {"idea": "Idea.", "shape": "slow", "length": 10, "formats": ["square"]}
    kept = [
        Pitch(
            id=number,
            title=f"Pitch {number}",
            actor="claude",
            at=datetime.now(UTC),
            storyboard=[shot],
            **facts,
        )
        for number in numbers
    ]
    path = folder.state / "project/pitches/pitches.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    Pitches(pitches=kept).save(path)


def draft_tracks(trip):
    keep_pitches(trip, 1, 2)
    add_cut(trip, 1)
    first = load_revision(trip)
    edits = trip.state / "project/edits"
    for letter, number, pitch in (
        ("a", 2, 2), ("b", 1, 2), ("a", 3, None), ("a", 4, 2)
    ):  # fmt: skip
        head = Head(alternative=letter, revision=number)
        new = first.model_copy(update={**head.model_dump(), "pitch": pitch})
        new.save(edits / f"{letter}/r{number:04}.json")
    renders = trip.state / "renders"
    renders.mkdir()
    for at, name in enumerate(("r1", "r2", "r1b", "r3", "r4", "r1d")):
        path = renders / f"trip-square-{name}-draft-0123abcd.mp4"
        path.write_bytes(b"0123456789")
        os.utime(path, (at, at))
    add_variant(trip, "pacing", "2", "fast", "1b", "slow")


def test_drafts_are_grouped_in_one_track_per_pitch_and_a_variant_is_picked(
    address, trip
):
    draft_tracks(trip)

    def tracks():
        return json.loads(ask(address, "/api/pitches")[2])["tracks"]

    shown = tracks()
    assert [track["pitch"] for track in shown] == [2, None]
    [two, loose] = shown
    assert [d["name"] for d in two["drafts"]] == ["trip-square-r4-draft-0123abcd.mp4"]
    assert all("pitch" not in d for d in two["drafts"])
    assert [d["name"] for d in loose["drafts"]] == [
        "trip-square-r1-draft-0123abcd.mp4",
        "trip-square-r3-draft-0123abcd.mp4",
        "trip-square-r1d-draft-0123abcd.mp4",
    ]
    [compared] = two["variants"]
    assert [side["draft"]["name"] for side in compared["sides"]] == [
        "trip-square-r2-draft-0123abcd.mp4",
        "trip-square-r1b-draft-0123abcd.mp4",
    ]

    details = {"folder": str(trip.root), "id": 1, "side": 2, "why": "Calmer"}
    assert post(address, "variant/pick", **details) == (200, {})
    picked = tracks()[0]["variants"][0]
    assert (picked["picked"], picked["why"]) == (2, "Calmer")
    assert activities(trip)[-1].command == "variant pick 1 2 --why <text>"
    assert post(address, "variant/pick", **details | {"side": 3})[0] == 400


def revise_pitch_one(trip):
    path = trip.state / "project/pitches/pitches.json"
    kept = Pitches.load(path)
    kept.pitches[0].state = "revised"
    kept.pitches[2].revises = 1
    kept.pitches[2].changes = "Slower"
    kept.save(path)


def revised_drafts(trip, pitch_of_each):
    keep_pitches(trip, 1, 2, 3)
    revise_pitch_one(trip)
    add_cut(trip, 1)
    first = load_revision(trip)
    renders = trip.state / "renders"
    renders.mkdir()
    for number, pitch in pitch_of_each:
        head = Head(alternative="a", revision=number)
        new = first.model_copy(update={**head.model_dump(), "pitch": pitch})
        new.save(trip.state / f"project/edits/a/r{number:04}.json")
        (renders / f"trip-square-r{number}-draft-0123abcd.mp4").write_bytes(b"0123")


def test_cards_are_the_newest_versions_and_drafts_sit_on_their_track(address, trip):
    revised_drafts(trip, ((2, 1), (3, 3), (4, 1)))
    add_variant(trip, "pacing", "2", "fast", "3", "slow")
    shown = json.loads(ask(address, "/api/pitches")[2])
    assert [card["id"] for card in shown["pitches"]] == [2, 3]
    assert shown["pitches"][1]["earlier"] == [
        {"id": 1, "title": "Pitch 1", "changes": "", "at": ANY}
    ]
    assert shown["pitches"][1]["behind"] == {"taste": [], "comments": [], "moments": []}
    assert shown["pitches"][0]["earlier"] == []
    [track] = shown["tracks"]
    assert track["pitch"] == 3
    assert [d["name"] for d in track["drafts"]] == ["trip-square-r4-draft-0123abcd.mp4"]
    [compared] = track["variants"]
    assert compared["pitch"] == 3


def test_the_home_lists_only_the_newest_versions_of_the_pitches(address, trip):
    keep_pitches(trip, 1, 2, 3)
    revise_pitch_one(trip)
    home = json.loads(ask(address, "/api/project")[2])
    assert [each["id"] for each in home["pitches"]] == [2, 3]


def test_drafts_under_a_pitch_and_its_revision_are_compared_as_one_pitch(trip):
    revised_drafts(trip, ((2, 1), (3, 3), (4, 2)))
    assert add_variant(trip, "pacing", "2", "fast", "3", "slow").pitch == 3
    with pytest.raises(UserError, match="same pitch"):
        add_variant(trip, "pacing", "2", "fast", "4", "slow")


def test_each_pitch_has_a_track_of_drafts_to_compare_in_chrome(address, trip, chrome):
    draft_tracks(trip)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#pitches")
    tracks = page.locator("#ideas .track")
    expect(tracks).to_have_count(3)
    expect(tracks.nth(2)).to_contain_text("Drafts with no pitch")
    expect(tracks.nth(0).locator(".strip > .card")).to_have_count(0)
    expect(tracks.nth(1).locator(".strip > .draft")).to_have_count(1)
    shown = tracks.nth(1).locator(".strip > .variant")
    expect(shown.locator(".half").first).to_contain_text("Revision 2, square")
    expect(shown.locator(".half").last).to_contain_text("Revision 1b, square")
    pitch = tracks.nth(1).locator(".track-pitch")
    before = pitch.bounding_box()
    tracks.nth(1).locator(".strip").evaluate("each => each.scrollLeft = 9999")
    assert pitch.bounding_box() == before

    shown.get_by_label("Your words (optional)").fill("Calmer")
    shown.get_by_role("button", name="Pick this").nth(1).click()
    expect(shown).to_contain_text("Picked")
    expect(shown).to_contain_text("Your words: Calmer")

    name = "trip-square-r1b-draft-0123abcd.mp4"
    shown.get_by_role("link", name="Review").last.click()
    expect(page.locator("#review-which select")).to_have_value(name)
    page.get_by_label("Draft", exact=True).select_option(index=1)
    expect(page.locator("#draft")).to_have_attribute("src", re.compile("-r4-draft-"))
    page.goto(f"http://{address}/#pitches")
    shown.get_by_role("link", name="Review").last.click()
    expect(page.locator("#review-which select")).to_have_value(name)
    assert errors == []


def readable_drafts(trip):
    draft_tracks(trip)
    (trip.state / "renders/trip-square-r1d-draft-0123abcd.mp4").unlink()


def test_the_review_lists_only_the_comments_on_the_open_draft_in_chrome(
    address, trip, chrome
):
    readable_drafts(trip)
    for revision, words in ((4, "Newest"), (3, "Third"), (3, "Third, fixed")):
        about = {"text": words, "start": 0.5, "end": None, "revision": revision}
        said = {"folder": str(trip.root), "alternative": "a", **about}
        assert post(address, "comment", **said)[0] == 200
    finish_comment(trip, 3, "Cut it")
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review/trip-square-r4-draft-0123abcd.mp4")
    listed = page.locator("#comments .words")
    earlier = page.get_by_role("button", name="Earlier draft")
    newer = page.get_by_role("button", name="Newer draft")
    choices = page.get_by_label("Draft", exact=True).locator("option")
    expect(listed).to_have_text(["Newest"])
    expect(page.locator("#comments-on")).to_have_text("Comments on revision 4")
    expect(choices.filter(has_text="Revision 3")).to_contain_text(", 1 open comment")
    expect(choices.filter(has_text="Revision 2")).not_to_contain_text("comment")
    earlier.click()
    expect(page.locator("#draft")).to_have_attribute("src", re.compile("-r3-draft-"))
    expect(listed).to_have_text(["Third", "Third, fixed"])
    expect(page.locator("#comments-on")).to_have_text("Comments on revision 3")
    newer.click()
    expect(listed).to_have_text(["Newest"])
    earlier.dblclick()
    expect(page.locator("#draft")).to_have_attribute("src", re.compile("-r1b-draft-"))
    page.get_by_label("Draft", exact=True).select_option(index=choices.count() - 1)
    expect(earlier).to_be_disabled()
    expect(newer).to_be_enabled()
    expect(listed).to_have_count(0)
    page.get_by_label("Draft", exact=True).select_option(index=0)
    expect(newer).to_be_disabled()
    assert errors == []


def test_keep_marks_a_moment_as_liked_until_it_is_stopped_in_chrome(
    address, trip, chrome
):
    readable_drafts(trip)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review/trip-square-r4-draft-0123abcd.mp4")
    listed = page.locator("#comments li")

    page.get_by_role("button", name="Keep", exact=True).dblclick()

    expect(listed).to_contain_text("Keep this")
    expect(listed).to_contain_text("Kept")
    expect(listed).not_to_contain_text("Open")
    choices = page.get_by_label("Draft", exact=True).locator("option")
    expect(choices.first).not_to_contain_text("open comment")
    [kept] = json.loads(ask(address, "/api/taste")[2])["kept"]
    assert (kept["text"], kept["liked"]) == ("Keep this", True)
    commands = [line.command for line in activities(trip)]
    assert "comment --at 0.0 --revision 4 --alternative a --like -- <text>" in commands
    page.get_by_role("link", name="Taste").click()
    expect(page.locator("#taste .kind").filter(has_text="kept")).to_be_visible()
    page.get_by_role("link", name="Review").click()
    expect(listed).to_have_count(1)
    listed.get_by_role("button", name="Stop keeping").click()
    expect(listed).to_contain_text("Not kept")
    listed.get_by_role("button", name="Keep again").click()
    expect(listed.get_by_role("button", name="Stop keeping")).to_be_visible()
    assert comments(trip)[0].sort.keep is True
    assert errors == []


def add_reference_file(folder, name, seconds_long, added):
    path = folder.state / f"references/{name}.mp4"
    path.parent.mkdir(exist_ok=True)
    source = f"color=c=red:s=64x36:r=30:d={seconds_long}"
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", path)
    os.utime(path, (added, added))


def test_the_review_names_the_reference_that_was_added_last(address, trip):
    assert json.loads(ask(address, "/api/review")[2])["reference"] is None
    add_reference_file(trip, "zebra", 1, added=1)
    add_reference_file(trip, "ant", 1, added=2)
    assert json.loads(ask(address, "/api/review")[2])["reference"] == "ant"


def test_the_reference_covers_the_draft_only_while_r_is_held_in_chrome(
    address, trip, chrome
):
    readable_drafts(trip)
    draft = trip.state / "renders/trip-square-r4-draft-0123abcd.mp4"
    shutil.copy(SYNTHETIC / "landscape.mp4", draft)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review/{draft.name}")
    video, inspo = page.locator("#draft"), page.locator("#inspo")
    button = page.get_by_role("button", name="Inspo (R)")
    expect(video).to_have_js_property("readyState", 4)
    expect(button).to_be_hidden()

    add_reference_file(trip, "ref", 1, added=1)
    expect(button).to_be_visible()
    assert inspo.get_attribute("src") is None
    video.evaluate("video => (video.currentTime = 0.5)")
    page.keyboard.down("r")
    expect(inspo).to_be_visible()
    expect(inspo).to_have_js_property("currentTime", 0.5)
    page.keyboard.down("Shift")
    page.keyboard.up("Shift")
    expect(inspo).to_be_visible()
    page.keyboard.up("r")
    expect(inspo).to_be_hidden()
    expect(video).to_have_js_property("currentTime", 0.5)

    video.evaluate("video => (video.currentTime = 2)")
    button.hover()
    page.mouse.down()
    expect(inspo).to_have_js_property("currentTime", 1)
    page.mouse.up()
    expect(inspo).to_be_hidden()

    video.evaluate("video => { video.currentTime = 0; video.play(); }")
    page.keyboard.down("r")
    expect(inspo).to_have_js_property("paused", False)
    page.evaluate("window.dispatchEvent(new Event('blur'))")
    expect(inspo).to_be_hidden()
    expect(video).to_have_js_property("paused", False)

    page.locator("#words").press("r")
    expect(inspo).to_be_hidden()
    assert errors == []


def cut_in_shots(trip, revision, lengths):
    path = trip.state / f"project/edits/a/r{revision:04}.json"
    cut = Revision.load(path)
    cut.clips = [
        Clip(slot=n, shot="s", file="f_1", **{"in": 0, "out": length}, why="")
        for n, length in enumerate(lengths, 1)
    ]
    cut.save(path)


PICTURES = """() => [...document.querySelectorAll("#clips img")]
    .filter((picture) => getComputedStyle(picture).visibility === "visible")
    .map((picture) => picture.getBoundingClientRect())
    .map(({ left, right }) => [left, right])"""


def test_crowded_shots_show_only_the_pictures_that_have_room_in_chrome(
    address, trip, chrome
):
    readable_drafts(trip)
    cut_in_shots(trip, 4, [0.1] * 60)
    cut_in_shots(trip, 3, [1, 1, 1])
    page, errors = chrome
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="160"/>'
    page.route(
        "**/still/**",
        lambda route: route.fulfill(body=svg, content_type="image/svg+xml"),
    )
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review/trip-square-r4-draft-0123abcd.mp4")
    expect(page.locator("#clips li.bare").first).to_be_attached()

    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(200)
        shown = page.evaluate(PICTURES)
        strip = page.locator("#clips").bounding_box()
        assert 1 < len(shown) < 60
        assert all(a[1] <= b[0] + 0.5 for a, b in pairwise(shown))
        assert shown[-1][1] <= strip["x"] + strip["width"] + 0.5

    page.locator("#clips button").nth(1).press("Enter")
    expect(page.locator("#clips li.here")).to_have_class(re.compile("bare"))
    expect(page.locator("#clips li.here img")).to_be_visible()

    page.get_by_role("button", name="Earlier draft").click()
    expect(page.locator("#clips li")).to_have_count(3)
    expect(page.locator("#clips li.bare")).to_have_count(0)
    assert errors == []


def test_a_picture_that_fails_to_load_does_not_crowd_the_timeline_in_chrome(
    address, trip, chrome
):
    readable_drafts(trip)
    cut_in_shots(trip, 4, [1, 1, 1])
    page, _ = chrome
    page.route("**/still/**", lambda route: route.fulfill(status=404))
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review/trip-square-r4-draft-0123abcd.mp4")
    expect(page.locator("#clips li")).to_have_count(3)
    page.wait_for_timeout(200)
    expect(page.locator("#clips")).not_to_have_class(re.compile("crowded"))


def test_nothing_on_review_runs_off_a_narrow_window_in_chrome(address, trip, chrome):
    readable_drafts(trip)
    add_reference_file(trip, "ref", 1, added=1)
    long = {"text": "a" * 200, "start": 0.5, "end": None, "revision": 4}
    post(address, "comment", folder=str(trip.root), alternative="a", **long)
    page, errors = chrome
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review/trip-square-r4-draft-0123abcd.mp4")
    expect(page.locator("#comments li")).to_have_count(1)
    expect(page.get_by_role("button", name="Inspo (R)")).to_be_visible()

    off = page.evaluate(
        """[...document.querySelectorAll("body *")]
            .filter((part) => !part.closest("#timeline"))
            .filter((part) => part.getBoundingClientRect().right > innerWidth + 0.5)
            .map((part) => part.outerHTML.slice(0, 60))"""
    )

    assert off == []
    assert errors == []


def test_the_review_says_whether_a_current_draft_was_checked_in_chrome(
    address, trip, chrome, monkeypatch
):
    readable_drafts(trip)
    found = {"not_vetted": 1, "bad": 1}
    drafts = server._unfinished

    def newest_cut_is_current(folder):
        return [
            video.model_copy(update={"current": video.revision == 4})
            for video in drafts(folder)
        ]

    monkeypatch.setattr(server, "_unfinished", newest_cut_is_current)

    def counted(_):
        if not found:
            raise UserError("The proxies are gone.")
        return Vetting(places=3, **found)

    monkeypatch.setattr("pocketmagpie.vet.vetting", counted)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review")
    choices = page.get_by_label("Draft", exact=True).locator("option")
    current = choices.filter(has_text="Revision 4")
    expect(current).to_contain_text("not checked yet")
    expect(choices.filter(has_text="Revision 3")).not_to_contain_text("checked")
    found["not_vetted"] = 0
    expect(current).to_contain_text("has a place judged bad")
    found["bad"] = 0
    expect(current).to_contain_text(", checked")
    found.clear()
    expect(current).not_to_contain_text("checked")
    expect(page.locator("#draft")).to_have_attribute("src", re.compile("-r4-draft-"))
    assert errors == []


def test_the_review_says_why_nothing_can_be_read_in_chrome(
    address, trip, chrome, monkeypatch
):
    def fail(_):
        raise UserError("The state is broken. Fix: ask for help")

    monkeypatch.setattr(server.pipeline, "status", fail)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review")
    expect(page.locator("#review-empty")).to_contain_text("The state is broken")
    assert errors == []


def test_escape_leaves_the_comment_box_and_keeps_the_words_in_chrome(
    address, trip, chrome
):
    readable_drafts(trip)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review")
    words = page.get_by_label("Comment", exact=True)
    expect(page.locator("#timeline")).to_be_visible()
    strip = page.locator("#timeline").bounding_box()
    page.mouse.move(strip["x"] + strip["width"] * 0.25, strip["y"] + 10)
    page.mouse.down()
    page.mouse.move(strip["x"] + strip["width"] * 0.5, strip["y"] + 10)
    page.mouse.up()
    expect(words).to_be_focused()
    expect(page.locator("#part")).to_be_visible()
    page.keyboard.type("Too long")
    page.keyboard.press("Escape")
    expect(words).not_to_be_focused()
    expect(page.locator("#part")).to_be_hidden()
    expect(words).to_have_value("Too long")
    page.keyboard.press("c")
    expect(words).to_be_focused()
    assert errors == []


def test_a_revised_pitch_shows_its_version_and_what_it_is_behind_on_in_chrome(
    address, trip, chrome
):
    keep_pitches(trip, 1, 2, 3)
    revise_pitch_one(trip)
    add_taste("like", "Slow cuts", "pacing")
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#pitches")
    cards = page.locator("#ideas .track-pitch .pitch")
    expect(cards).to_have_count(2)
    revised = cards.nth(1)
    expect(revised).to_contain_text("Version 2 · Slower")
    expect(revised).to_contain_text("Since this version: 1 taste note")
    revised.get_by_text("Earlier versions (1)").click()
    expect(revised).to_contain_text("Pitch 1: Pitch 1")
    expect(cards.nth(0)).not_to_contain_text("Version")
    assert errors == []


def test_the_taste_screen_keeps_what_is_being_typed_while_it_refreshes_in_chrome(
    address, trip, chrome
):
    add_taste("like", "Slow cuts", "pacing")
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#taste")
    expect(page.locator("#taste")).to_contain_text("Slow cuts")
    page.get_by_role("button", name="Edit").click()
    editing = page.locator("#taste li").get_by_label("Text")
    editing.fill("Slower cuts")
    add_taste("like", "Calm music", "sound")
    page.wait_for_timeout(2500)
    expect(editing).to_have_value("Slower cuts")
    page.get_by_role("button", name="Cancel").click()
    expect(page.locator("#taste")).to_contain_text("Calm music", timeout=5000)
    assert errors == []


def test_a_technique_is_renamed_and_deleted_after_a_question_in_chrome(
    address, trip, chrome
):
    def keep(name):
        techniques.folder().mkdir(parents=True, exist_ok=True)
        techniques.Technique(
            name=name,
            by="claude",
            at=datetime.now().astimezone(),
            length=1.5,
            shots=2,
            holes=[],
            fragment={"clips": []},
        ).save(techniques.folder() / f"{name}.json")

    keep("grid")
    keep("other")
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#taste")
    row = page.locator("#taste li").first
    expect(row).to_contain_text("grid")
    row.get_by_role("button", name="Rename").click()
    row.get_by_label("New name").fill("other")
    row.get_by_role("button", name="Rename").click()
    expect(page.locator("#message")).to_contain_text("already used")
    row.get_by_label("New name").fill("cells")
    keep("late")
    page.wait_for_timeout(2500)
    expect(row.get_by_label("New name")).to_have_value("cells")
    row.get_by_role("button", name="Rename").click()
    expect(row).to_contain_text("cells")
    expect(page.locator("#message")).to_have_text("")
    assert techniques.names() == ["cells", "late", "other"]
    row.get_by_role("button", name="Delete").click()
    question = row.get_by_text("Delete cells? It can't be brought back.")
    expect(question).to_be_visible()
    keep("zeta")
    page.wait_for_timeout(2500)
    expect(question).to_be_visible()
    row.get_by_role("button", name="Keep it").click()
    expect(row.get_by_role("button", name="Delete")).to_be_visible()
    assert techniques.names() == ["cells", "late", "other", "zeta"]
    row.get_by_role("button", name="Delete").click()
    row.get_by_role("button", name="Delete").click()
    expect(page.locator("#taste")).not_to_contain_text("cells")
    assert techniques.names() == ["late", "other", "zeta"]
    assert errors == []


def test_a_pitch_is_chosen_or_sent_back_in_chrome(address, folder, chrome):
    for name in ("landscape.mp4", "late_start.mp4"):
        shutil.copy(SYNTHETIC / name, folder.root)
    tiny = {"long_edge": 160}
    FolderSettings(presets={"proxy": tiny, "draft": tiny}).save(
        folder.state / "folder.json"
    )
    scan(folder)
    make_proxies(folder)
    look_at_every_clip(folder)
    [first, second] = [file.clip for file in library(folder).files]
    shots = [
        {"clip": first, "start": 0, "end": 0.5, "see": "Waves", "why": "Opens"},
        {
            "clip": second,
            "start": 0.2,
            "end": 0.8,
            "still": 0.5,
            "see": "People",
            "why": "Turns",
            "link": "The sea again",
            "text": "Hello",
            "tools": ["fade"],
        },
    ]
    for title in ("Tide", "Wind"):
        draft = {
            "title": title,
            "idea": f"{title} idea.",
            "shape": "slow",
            "length": 20,
            "formats": ["reels_vertical"],
            "storyboard": shots,
        }
        text = json.dumps(draft)
        assert CliRunner().invoke(app, ["pitch", "add", text]).exit_code == 0
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#pitches")
    columns = page.locator("#ideas .track-pitch > section")
    expect(columns).to_have_count(2)
    expect(columns.first).to_contain_text("Pitch 1: Tide")
    expect(page.locator("#ideas img")).to_have_count(4)
    for n in range(4):
        picture = page.locator("#ideas img").nth(n)
        expect(picture).to_have_js_property("complete", True)
        assert picture.evaluate("image => image.naturalWidth") > 0

    def last_pitch_line():
        lines = [
            line.command
            for line in activities(folder)
            if line.command.startswith("pitch ")
        ]
        return lines[-1]

    columns.nth(1).get_by_role("button", name="Choose").click()
    expect(columns.nth(1).locator(".who")).to_have_text("Chosen")
    assert [each.state for each in pitches(folder)] == ["open", "chosen"]
    assert last_pitch_line() == "pitch choose 2"

    columns.first.get_by_role("button", name="Send back…").click()
    page.keyboard.type("Too")
    rain = json.dumps(draft | {"title": "Rain"})
    assert CliRunner().invoke(app, ["pitch", "add", rain]).exit_code == 0
    expect(columns).to_have_count(3)
    page.keyboard.type(" slow")
    expect(columns.nth(1).get_by_label("Your words (optional)")).to_be_hidden()
    columns.first.get_by_role("button", name="Send back", exact=True).click()
    expect(page.locator("#ideas > details")).to_contain_text("Sent back (1)")
    expect(page.locator("#ideas > details")).to_contain_text("Your words: Too slow")
    [one, two, _] = pitches(folder)
    assert (one.state, one.answer, two.state) == ("sent_back", "Too slow", "chosen")
    assert last_pitch_line() == "pitch back 1 --why <text>"

    page.get_by_text("Sent back (1)").click()
    page.locator("#ideas > details").get_by_role("button", name="Choose").click()
    expect(page.locator("#ideas > details")).to_be_hidden()
    expect(columns).to_have_count(3)
    assert [each.state for each in pitches(folder)] == ["chosen", "open", "open"]

    (folder.state / "library.json").write_text("{")
    expect(page.locator("#ideas img")).to_have_count(0)
    expect(columns.first).to_contain_text("Pitch 1: Tide")

    path = project_folder(folder) / "pitches/pitches.json"
    path.write_text("{")
    expect(page.locator("#pitches")).to_contain_text("pitches.json")
    assert errors == []


SHEETS = {
    "top.jpg": "contact",
    "c001-scenes.jpg": "scenes",
    "comment-1.jpg": "comment",
    "reference-ref.jpg": "reference",
    "grade-a-1.jpg": "grade",
    "pitch-1.jpg": "storyboard",
    "c001-0.00-1.00-9.jpg": "frames",
}


def project(address):
    return json.loads(ask(address, "/api/project")[2])


@pytest.fixture
def kept(trip):
    set_note(trip, "c001", "Sunrise at the pier")
    seen = ClipNotes(
        action_arc="Waves roll in",
        camera="static",
        mood="calm",
        events=[Event(start=0.2, end=0.8, what="A wave breaks.", sure=False)],
    )
    result = ClipResult(clip="c001", start=0, end=1, watched=True, notes=seen)
    result.save(trip.state / "cache/watch/f_1-0.000-1.000-local.json")
    at = datetime.now().astimezone()
    moment = Moment(
        id="m1",
        file="f_1",
        start=0.1,
        end=0.5,
        tags=["wave"],
        text="Big",
        actor="x",
        at=at,
    )
    Moments(moments=[moment]).save(trip.state / "moments.json")
    place = trip.state / "project"
    (place / "sheets").mkdir(parents=True)
    (place / "pitches").mkdir()
    for name in SHEETS:
        where = "pitches" if name.startswith("pitch-") else "sheets"
        (place / where / name).write_bytes(b"\xff\xd8jpg")
    (place / "audio").mkdir()
    (place / "audio/song.flac").write_bytes(b"flac")
    (trip.state / "references").mkdir()
    shutil.copy(SYNTHETIC / "landscape.mp4", trip.state / "references/ref.mp4")
    Brief(mood="calm", at=at, actor="claude").save(trip.state / "brief.json")
    return trip


def test_the_project_lists_what_the_engine_made(address, kept):
    found = project(address)
    assert found["brief"]["mood"] == "calm"
    assert found["song"]["kept"] is None
    assert found["song"]["tempo"] is None
    first, second = found["clips"]
    assert (first["id"], first["clip"], first["proxy"]) == ("f_1", "c001", False)
    assert first["note"]["text"] == "Sunrise at the pier"
    [watched] = first["watched"]
    assert (watched["start"], watched["notes"]["mood"]) == (0, "calm")
    assert watched["notes"]["events"][0]["what"] == "A wave breaks."
    assert first["moments"][0]["tags"] == ["wave"]
    assert first["scenes"] == "c001-scenes.jpg"
    assert (second["note"], second["watched"], second["scenes"]) == (None, [], None)
    [reference] = found["references"]
    assert (reference["name"], reference["sheet"]) == ("ref", "reference-ref.jpg")
    assert {each["name"]: each["group"] for each in found["sheets"]} == SHEETS
    assert found["videos"] == []


def test_only_the_parts_of_the_newest_fingerprint_are_shown(address, kept):
    older = ClipResult(
        clip="c001",
        start=0,
        end=20,
        watched=True,
        notes=ClipNotes(action_arc="Old", camera="static", mood="old"),
    )
    place = kept.state / "cache/watch"
    older.save(place / "f_1-0.000-20.000-previous.json")
    os.utime(place / "f_1-0.000-20.000-previous.json", (1, 1))
    [only] = project(address)["clips"][0]["watched"]
    assert (only["start"], only["end"]) == (0, 1)


def test_a_broken_file_hides_only_its_own_part_of_the_project(address, kept):
    (kept.state / "notes.json").write_text("{")
    found = project(address)
    assert "notes.json" in found["clips"]["error"]
    assert found["brief"]["mood"] == "calm"
    assert len(found["sheets"]) == len(SHEETS)


def test_a_value_that_cannot_be_worked_out_hides_only_its_own_part(address, kept):
    bar = Bar(start=0, end=2, energy=0, band="low")
    Song(duration=2, beats=[1, 1], downbeats=[1], bars=[bar]).save(
        kept.state / "project/beats.json"
    )
    found = project(address)
    assert "error" in found["song"]
    assert found["brief"]["mood"] == "calm"


def test_a_link_to_nothing_is_not_a_sheet(address, kept):
    (kept.state / "project/sheets/gone.jpg").symlink_to(kept.root / "nowhere.jpg")
    assert {each["name"] for each in project(address)["sheets"]} == set(SHEETS)
    assert ask(address, "/sheet/top.jpg")[0] == 200


def test_a_sheet_a_reference_and_the_song_are_served_by_a_listed_name(address, kept):
    assert ask(address, "/sheet/top.jpg")[2] == b"\xff\xd8jpg"
    assert ask(address, "/song")[2] == b"flac"
    status, headers, body = ask(address, "/reference/ref")
    assert (status, headers["Content-Type"]) == (200, "video/mp4")
    assert body == (kept.state / "references/ref.mp4").read_bytes()
    for path in ("/sheet/missing.jpg", "/sheet/..", "/sheet/%2e%2e%2ffolder.json"):
        assert ask(address, path)[0] == 404
    for path in ("/reference/nope", "/reference/..%2fref", "/reference/.."):
        assert ask(address, path)[0] == 404
    (kept.state / "project/audio/song.flac").unlink()
    assert ask(address, "/song")[0] == 404


def open_project(address, kept, chrome):
    page, errors = chrome
    open_folder(kept.root)
    page.goto(f"http://{address}/#key=key")
    expect(page.locator("#project .tile")).not_to_have_count(0)
    return page, errors


def test_the_project_page_shows_its_sections_and_sheets_in_chrome(
    address, kept, chrome
):
    page, errors = open_project(address, kept, chrome)
    expect(page.locator("#project h2")).to_have_text(
        ["Brief", "Song", "Clips", "References", "Pitches", "Videos", "Sheets"]
    )
    expect(page.locator("#section-clips .tile")).to_have_count(2)
    tiles = page.locator("#section-sheets .tile")
    expect(tiles).to_have_count(len(SHEETS))
    page.locator("#section-sheets .chip", has_text="Storyboards").click()
    expect(tiles).to_have_text(["pitch-1"])
    page.locator("#section-sheets .chip", has_text="Contact").click()
    expect(tiles).to_have_text(["top"])
    tiles.first.click()
    expect(page.locator("#inspect img")).to_have_attribute("src", "/sheet/top.jpg")
    page.keyboard.press("Escape")
    expect(page.locator("#inspect")).to_be_hidden()
    assert errors == []


def test_a_clip_opens_with_what_claude_saved_in_chrome(address, kept, chrome):
    page, errors = open_project(address, kept, chrome)
    page.locator("#section-clips .tile", has_text="c001").click()
    dialog = page.locator("#inspect")
    expect(dialog.locator("h3")).to_have_text(
        ["Note", "What the video model saw", "Moments", "Scenes"]
    )
    expect(dialog).to_contain_text("Sunrise at the pier")
    expect(dialog).to_contain_text("Waves roll in")
    expect(dialog).to_contain_text("wave")
    dialog.get_by_role("button", name="Open the scenes large").click()
    expect(dialog.locator("img")).to_have_attribute("src", "/sheet/c001-scenes.jpg")
    assert errors == []


def test_the_recent_folders_open_from_a_menu_in_chrome(address, kept, chrome, tmp_path):
    (tmp_path / "Other").mkdir()
    open_folder(tmp_path / "Other")
    page, errors = open_project(address, kept, chrome)
    expect(page.locator("#recent")).to_be_empty()
    page.get_by_role("button", name="Choose folder…").click()
    expect(page.locator("#folders")).to_contain_text("Other")
    page.keyboard.press("Escape")
    expect(page.locator("#folders")).to_be_hidden()
    assert errors == []


def test_the_song_player_stays_when_its_facts_change_in_chrome(address, kept, chrome):
    page, errors = open_project(address, kept, chrome)
    song = page.locator("#project audio")
    expect(song).to_have_js_property("paused", True)
    page.evaluate("document.querySelector('#project audio').dataset.same = 'yes'")
    song_facts = page.locator("#song-facts")
    expect(song_facts).to_contain_text("Not analysed yet")
    bar = Bar(start=0, end=2, energy=0, band="low")
    Song(duration=2, beats=[0, 0.5, 1], downbeats=[0], bars=[bar]).save(
        kept.state / "project/beats.json"
    )
    expect(song_facts).to_contain_text("beats a minute")
    expect(song).to_have_attribute("data-same", "yes")
    assert errors == []


def test_status_gives_the_memory_line_and_its_pressure(address, folder, monkeypatch):
    short = Health.unknown().model_copy(
        update={"pressure": "warn", "swap_used_gb": 9.1}
    )
    monkeypatch.setattr(health, "read", lambda: short)
    assert status(address)["health"] == {
        "pressure": "warn",
        "line": "Mac: memory warn, swap 9.1 GB",
    }


def kept_comment(trip, text="slow down"):
    add_cut(trip, 1)
    saved = add_comment(trip, text, 0.5)
    sort_comment(trip, saved.id, keep=True, tastes=["t1"])
    return saved


def test_taste_is_listed_added_edited_and_removed_by_the_app(address, trip):
    assert ask(address, "/api/taste")[0] == 200
    assert post(address, "taste/add", kind="like", topic="pacing", text="Slow cuts")[
        1
    ] == {"id": "t1"}
    saved = kept_comment(trip)
    _, _, body = ask(address, "/api/taste")
    shown = json.loads(body)
    assert [row["id"] for row in shown["taste"]] == ["t1"]
    assert "pacing" in shown["topics"] and "habit" in shown["kinds"]
    assert shown["kept"] == [
        {
            "id": saved.id,
            "text": "slow down",
            "start": 0.5,
            "end": None,
            "done": False,
            "tastes": ["t1"],
        }
    ]
    edit = {"id": "t1", "text": "Slower cuts", "kind": "habit", "topic": "story"}
    assert post(address, "taste/edit", **edit)[0] == 200
    [row] = taste_rows([])
    assert (row["text"], row["kind"], row["topic"], row["changed_by"]) == (
        "Slower cuts",
        "habit",
        "story",
        "you-ui",
    )
    assert (
        post(address, "comment/keep", folder=str(trip.root), id=saved.id, keep=False)[0]
        == 200
    )
    assert comments(trip)[0].sort.keep is False and comments(trip)[0].sort.tastes == [
        "t1"
    ]
    assert post(address, "taste/remove", id="t1")[1] == {}
    assert taste_rows([]) == []
    commands = [line.command for line in activities(trip)]
    assert "comments --sort 1 --taste t1" in commands
    assert post(address, "taste/remove", id="t9")[0] == 400


def test_techniques_are_listed_with_their_example_and_a_link_is_not_followed(
    address, trip, tmp_path
):
    kept = techniques.folder()
    kept.mkdir(parents=True)
    facts = {"length": 1.5, "shots": 2, "holes": [], "fragment": {"clips": []}}
    for name in ("grid", "linked"):
        techniques.Technique(
            name=name,
            about="cells land one by one",
            by="claude",
            at=datetime.now().astimezone(),
            **facts,
        ).save(kept / f"{name}.json")
    (kept / "grid.mp4").write_bytes(b"example")
    (tmp_path / "private.mp4").write_bytes(b"private")
    (kept / "linked.mp4").symlink_to(tmp_path / "private.mp4")
    _, _, body = ask(address, "/api/taste")
    [grid, _] = json.loads(body)["techniques"]
    assert (grid["name"], grid["about"], grid["shots"]) == (
        "grid",
        "cells land one by one",
        2,
    )
    assert ask(address, "/technique/grid")[2] == b"example"
    assert ask(address, "/technique/linked")[0] == 404
    assert ask(address, "/technique/..%2Fgrid")[0] == 404
    moved = tmp_path / "moved"
    kept.rename(moved)
    kept.symlink_to(moved)
    assert ask(address, "/technique/grid")[0] == 404


def test_a_technique_is_renamed_and_removed_by_the_app_and_each_is_recorded(
    address, trip
):
    kept = techniques.folder()
    kept.mkdir(parents=True)
    facts = {"length": 1.5, "shots": 2, "holes": [], "fragment": {"clips": []}}
    for name in ("grid", "taken"):
        techniques.Technique(
            name=name,
            by="claude",
            at=datetime.now().astimezone(),
            **facts,
        ).save(kept / f"{name}.json")
    assert post(address, "technique/rename", name="grid", to="cells")[1] == {}
    assert techniques.names() == ["cells", "taken"]
    assert post(address, "technique/rename", name="cells", to="taken")[0] == 400
    assert post(address, "technique/remove", name="cells")[1] == {}
    assert techniques.names() == ["taken"]
    commands = [line.command for line in activities(trip)]
    assert commands == ["<text>", "<text>", "<text> remove"]


@pytest.fixture
def few_small_samples(monkeypatch):
    kinds = {
        "transition": {"cut": samples.KINDS["transition"]["cut"]},
        "effect": {key: samples.KINDS["effect"][key] for key in ("blur", "overlay")},
    }
    monkeypatch.setattr(samples, "KINDS", kinds)
    monkeypatch.setattr(samples, "HEIGHT", 64)
    monkeypatch.setattr(samples, "WIDTH", 36)


def test_a_sample_is_listed_and_sent_unknown_names_are_not_found_and_a_missing_picture_is_said(
    address, few_small_samples
):
    _, _, body = ask(address, "/api/taste")
    assert [(each["name"], each["kind"]) for each in json.loads(body)["samples"]] == [
        ("cut", "transition"),
        ("blur", "effect"),
        ("overlay", "effect"),
    ]
    status, headers, video = ask(address, "/sample/cut")
    assert (status, headers["content-type"], video[4:8]) == (200, "video/mp4", b"ftyp")
    assert ask(address, "/sample/nothing")[0] == 404
    assert ask(address, "/sample/..%2Fcut")[0] == 404
    status, _, body = ask(address, "/sample/overlay")
    error = json.loads(body)["error"]
    assert status == 400 and "picture" in error and "pmag" not in error


def test_the_built_in_sections_make_their_videos_only_when_opened_and_keep_them_in_chrome(
    address, trip, chrome, few_small_samples
):
    page, errors = chrome
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#taste")
    effects_section = page.locator("#taste details").filter(has_text="Built-in effects")
    expect(page.locator("#taste details")).to_have_count(2)
    assert not [url for url in asked if "/sample/" in url]
    expect(page.locator("#taste video")).to_have_count(0)
    effects_section.get_by_text("Built-in effects").click()
    expect(effects_section.locator("video")).to_have_count(1)
    expect(effects_section).to_contain_text("needs a picture")
    expect(effects_section.locator("video")).to_have_js_property("readyState", 4)
    expect(effects_section.locator("video")).to_have_js_property("loop", True)
    expect(effects_section.locator("video")).to_have_js_property("muted", True)
    page.evaluate("document.querySelector('#taste video').dataset.same = 'yes'")
    add_taste("like", "Slow cuts", "pacing")
    expect(page.locator("#taste")).to_contain_text("Slow cuts")
    expect(effects_section).to_have_js_property("open", True)
    expect(effects_section.locator("video")).to_have_attribute("data-same", "yes")
    effects_section.get_by_text("Built-in effects").click()
    expect(effects_section).to_have_js_property("open", False)
    with page.expect_request("**/sample/overlay"):
        effects_section.get_by_text("Built-in effects").click()
    expect(effects_section).to_have_js_property("open", True)
    expect(effects_section.locator("video")).to_have_attribute("data-same", "yes")
    expect(effects_section).to_contain_text("needs a picture")
    asked_for = [url.rsplit("/", 1)[-1] for url in asked if "/sample/" in url]
    assert sorted(asked_for) == ["blur", "blur", "overlay", "overlay"]
    assert errors == []


def test_stop_keeping_logs_the_live_note_a_merge_left(address, trip):
    add_taste("like", "Slow cuts", "pacing")
    add_taste("like", "Slow", "pacing")
    kept_comment(trip)
    add_taste("like", "Calm", "pacing", replaces=["t1", "t2"])
    assert (
        post(address, "comment/keep", folder=str(trip.root), id=1, keep=False)[0] == 200
    )
    assert comments(trip)[0].sort.tastes == ["t3"]
    assert "comments --sort 1 --taste t3" in [x.command for x in activities(trip)]


def test_the_taste_page_saves_an_edit_and_stops_keeping_a_comment_in_chrome(
    address, trip, chrome
):
    add_taste("like", "Slow cuts", "pacing")
    kept_comment(trip)
    page, errors = chrome
    page.goto(f"http://{address}/#key=key")
    page.get_by_role("link", name="Taste").click()
    note = page.locator("#taste li").first
    note.get_by_role("button", name="Edit").click()
    note.get_by_label("Text").fill("Slower cuts")
    note.get_by_label("Topic").select_option("story")
    note.get_by_role("button", name="Save").click()
    expect(page.locator("#taste h2").nth(1)).to_have_text("story")
    assert taste_rows([])[0]["text"] == "Slower cuts"
    page.get_by_role("button", name="Stop keeping").click()
    expect(page.locator("#taste")).to_contain_text("Nothing is kept for this video")
    assert comments(trip)[0].sort.keep is False
    assert errors == []


def test_the_taste_page_opens_with_no_folder_in_chrome(address, chrome):
    add_taste("like", "Slow cuts", "pacing")
    page, errors = chrome
    page.goto(f"http://{address}/#taste")
    expect(page.locator("#taste")).to_contain_text("Slow cuts")
    assert page.url.endswith("#taste")
    assert errors == []


def test_a_clip_says_it_is_left_out_or_why_its_watch_failed(address, kept):
    set_settings(kept, {"exclude_clips": ["c002"]}, "set exclude_clips=c002")
    watch_queue = {
        "started": None,
        "total": 2,
        "done": 2,
        "failed": {"c001": "No JSON."},
    }
    (kept.state / "watch-queue.json").write_text(json.dumps(watch_queue))
    first, second = project(address)["clips"]
    assert (first["left_out"], first["watch_failed"]) == (False, "No JSON.")
    assert (second["left_out"], second["watch_failed"]) == (True, None)


def test_the_timeline_wave_and_beats_start_after_the_silence(folder):
    project_folder(folder).mkdir(parents=True, exist_ok=True)
    bar = Bar(start=0, end=16, energy=0.1, band="high")
    Song(duration=16, beats=[2, 2.5, 3], downbeats=[2], bars=[bar]).save(
        project_folder(folder) / "beats.json"
    )
    Waveform(peaks_per_second=2, peaks=[0.1 * n for n in range(32)]).save(
        project_folder(folder) / "waveform.json"
    )
    heard = server._heard(folder, SongSettings(start=2, delay=1), 2)
    assert heard["peaks"] == pytest.approx([0, 0, 0.4, 0.5])
    assert (heard["beats"], heard["downbeats"]) == ([1, 1.5, 2], [1])
    assert heard["bands"] == [
        {"band": "silence", "start": 0, "end": 1},
        {"band": "high", "start": 1, "end": 2},
    ]
    silent = server._heard(folder, SongSettings(start=2, delay=5), 2)
    assert silent["peaks"] == [0, 0, 0, 0]
    assert silent["bands"] == [{"band": "silence", "start": 0, "end": 2}]


TWO_COLOURS = {
    "ask": "Which colours?",
    "options": [{"label": "Warm"}, {"label": "Cool"}],
}


def test_the_page_sends_a_pick_and_words_alone_and_keeps_what_is_typed_in_chrome(
    address, chrome, folder, claude, monkeypatch
):
    page, errors = chrome
    send = server.talk.Talk.send

    def slow_to_tell(*args):
        time.sleep(0.5)
        send(*args)

    monkeypatch.setattr(server.talk.Talk, "send", slow_to_tell)
    add_question_of(folder, TWO_COLOURS)
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#ask")
    box = page.get_by_placeholder("Type your own answer")
    box.fill("green")
    page.wait_for_timeout(300)
    assert box.input_value() == "green"
    box.fill("")
    page.get_by_text("Cool").click()
    page.get_by_role("button", name="Send answer").click()
    page.locator(".ask-next").wait_for()
    assert questions.question(folder, 1).answer.picked == [2]

    add_question_of(folder, TWO_COLOURS)
    page.get_by_placeholder("Type your own answer").fill("Something greener")
    page.get_by_role("button", name="Send answer").click()
    page.locator(".ask-next").nth(1).wait_for()
    assert questions.question(folder, 2).answer.words == "Something greener"
    assert not errors


def test_the_page_says_what_became_of_each_answer_and_keeps_a_closed_one_in_chrome(
    address, chrome, folder, monkeypatch
):
    page, errors = chrome
    refusals = [None, None, UserError(talk.NOT_SIGNED_IN)]

    def send(*args):
        if refusal := refusals.pop(0):
            raise refusal

    monkeypatch.setattr(server.talk.Talk, "send", send)
    for _ in range(4):
        add_question_of(folder, TWO_COLOURS)
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#ask")
    cards = page.locator(".ask-question")

    def pick_on(card):
        card.get_by_text("Cool").click()
        card.get_by_role("button", name="Send answer").click()

    telling = [True]
    monkeypatch.setattr(server, "_is_telling", lambda folder: telling[0])
    pick_on(cards.nth(0))
    expect(cards.nth(0)).to_contain_text("Saved. Telling Claude…")
    with questions._changed(folder) as kept:
        kept[0].read = True
    expect(cards.nth(0)).to_contain_text("Claude has your answer.")

    pick_on(cards.nth(1))
    expect(cards.nth(1)).to_contain_text("Telling Claude")
    talk._add(folder, talk._line("you", server.ANSWERED_MESSAGE.format(2)))
    talk._add(folder, talk._line("pmag", talk.ENDED_EARLY))
    telling[0] = False
    expect(cards.nth(1)).to_contain_text(
        f"Your answer is saved, but Claude didn't get it: {talk.ENDED_EARLY}"
    )
    telling[0] = True
    expect(cards.nth(1)).to_contain_text("Telling Claude")
    with questions._changed(folder) as kept:
        kept[1].read = True
    expect(cards.nth(1)).to_contain_text("Claude has your answer.")

    pick_on(cards.nth(2))
    expect(cards.nth(2)).to_contain_text(f"Your answer is saved. {talk.NOT_SIGNED_IN}")

    words = cards.nth(3).get_by_placeholder("Type your own answer")
    words.fill("greener")
    tracks.new_track(folder.root, "Reel", copy=False, chat_running=False)
    expect(cards.nth(3)).to_contain_text("Claude closed this question.")
    tracks.switch_track(folder.root, "First track", chat_running=False)
    expect(cards.nth(3).get_by_role("button", name="Send answer")).to_be_enabled()
    expect(words).to_have_value("greener")
    questions.withdraw_question(folder, 4)
    expect(cards.nth(3)).to_contain_text("Claude closed this question.")
    expect(cards.nth(3).get_by_role("button", name="Send answer")).to_be_disabled()
    words.press("End")
    expect(words).to_have_value("greener")
    assert not errors


def test_the_page_makes_and_switches_tracks_and_refuses_a_stale_one(address, folder):
    here = str(folder.root)
    assert status(address)["track"] == {
        "id": "first",
        "name": "First track",
        "count": 1,
    }
    code, made = post(address, "tracks/new", folder=here, track="first", name="Grand")
    assert (code, made["current"]["id"]) == (200, "grand")
    assert status(address)["track"] == {"id": "grand", "name": "Grand", "count": 2}
    code, answer = post(
        address, "tracks/switch", folder=here, track="first", name="grand"
    )
    assert (code, "reload the page" in answer["error"]) == (400, True)
    code, _ = post(address, "tracks/switch", folder=here, track="grand", name="first")
    assert code == 200
    post(address, "tracks/rename", folder=here, name="grand", to="Big")
    post(address, "tracks/remove", folder=here, name="Big")
    post(address, "tracks/restore", folder=here, name="Big", to="Bigger")
    post(address, "tracks/new", folder=here, name="Copy", copy=True)
    listed = json.loads(ask(address, "/api/tracks")[2])
    assert [each["name"] for each in listed["tracks"]] == [
        "First track",
        "Bigger",
        "Copy",
    ]
    assert [line.command for line in activities(folder)][:2] == [
        "track new <text>",
        "track switch <text>",
    ]


def test_a_long_running_app_follows_every_switch(folder):
    with recorded("app"):
        server._follow_the_users_track()
        assert active_folder().track == "first"
        tracks.new_track(folder.root, "Grand", copy=False, chat_running=False)
        assert active_folder().track == "grand"


def test_the_inspo_shown_is_the_one_the_brief_of_the_track_names(folder, monkeypatch):
    place = references_folder(folder)
    place.mkdir(parents=True, exist_ok=True)
    (place / "couple.mp4").touch()
    monkeypatch.setattr(server, "newest_reference", lambda _: "scenic")
    assert server._followed_reference(folder) == "scenic"
    set_brief(folder, {"reference": "couple"})
    assert server._followed_reference(folder) == "couple"
    set_brief(folder, {"reference": "a film I like"})
    assert server._followed_reference(folder) == "scenic"
    (folder.own / "brief.json").write_text("{")
    assert server._followed_reference(folder) == "scenic"
