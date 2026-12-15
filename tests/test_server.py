import http.client
import json
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright
from typer.testing import CliRunner

from pocketmagpie import server, tools
from pocketmagpie.cli import app
from pocketmagpie.outings import Entry, Outing, Outings, load_outings
from pocketmagpie.proxies import proxy_path
from pocketmagpie.scan import File, Library, Video, library
from pocketmagpie.state import Stamp, active_folder, activities, open_folder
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
    running = server.create(listener)
    thread = threading.Thread(target=running.run, args=[[listener]])
    thread.start()
    yield server.address(listener)
    running.should_exit = True
    thread.join()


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
    ours = {"Origin": f"http://{address}"}
    port = address.split(":")[1]
    for headers in [
        {},
        {"Origin": "null"},
        {"Origin": "http://evil.example"},
        {"Origin": f"http://localhost:{port}"},
        ours | {"Host": "evil.example"},
    ]:
        assert ask(address, "/api/folder/choose", "POST", **headers)[0] == 403
    assert active_folder() == folder

    status, _, body = ask(address, "/api/folder/choose", "POST", **ours)
    assert (status, json.loads(body)) == (200, {"folder": str(chosen)})
    assert active_folder().root == chosen
    monkeypatch.setattr(server, "choose_folder", lambda: None)  # Cancelled.
    _, _, body = ask(address, "/api/folder/choose", "POST", **ours)
    assert json.loads(body) == {"folder": str(chosen)}


def test_a_problem_the_user_can_fix_is_explained(address, folder):
    folder.root.rename(folder.root.with_name("Gone"))
    status, _, body = ask(address, "/api/folder")
    assert status == 400
    assert "is not a folder" in json.loads(body)["error"]


def test_the_page_is_served_and_cannot_be_framed(address, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    status, headers, body = ask(address, "/")
    assert (status, b"PocketMagpie" in body) == (200, True)
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-cache"
    # No folder is open yet.
    assert json.loads(ask(address, "/api/folder")[2]) == {"folder": None}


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


def change(address, name, **details):
    """Ask for a change the way the page does."""
    headers = {"Origin": f"http://{address}"}
    body = json.dumps(details)
    status, _, answer = ask(
        address, f"/api/outings/{name}", "POST", body=body, **headers
    )
    return status, json.loads(answer)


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
    headers = {"Origin": f"http://{address}"}
    assert ask(address, "/api/outings/delete", "POST", **headers)[0] == 404


def test_scan_finds_the_first_outings_and_thumbnails(address, folder):
    shutil.copy(SYNTHETIC / "landscape.mp4", folder.root)
    (folder.root / "broken.mp4").write_bytes(b"not a video")
    headers = {"Origin": f"http://{address}"}
    status, _, body = ask(address, "/api/scan", "POST", **headers)
    shown = json.loads(body)
    assert (status, shown["scan"]["videos"]) == (200, 1)
    assert list(shown["scan"]["unreadable"]) == ["broken.mp4"]
    [file] = shown["ungrouped"]
    status, headers, body = ask(address, f"/thumbnail/{file['id']}")
    assert (status, headers["Content-Type"]) == (200, "image/jpeg")
    assert body[:2] == b"\xff\xd8"


def test_outings_are_changed_in_chrome(address, outings):
    with (
        sync_playwright() as playwright,
        playwright.chromium.launch(channel="chrome") as chrome,
    ):
        page = chrome.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.goto(f"http://{address}")
        first, second = (page.locator("section").nth(n) for n in range(2))
        # The name of the file is shown as text.
        expect(first.locator(".path").nth(1)).to_have_text(
            "<img src=x onerror=alert(1)>.mp4"
        )
        expect(second).to_contain_text("Missing from the folder")
        expect(page.locator("#folder")).to_have_text(str(outings.root))
        expect(page.locator("details")).to_contain_text("copy of a.mp4")

        first.get_by_role("button", name="Rename").click()
        page.get_by_label("New name").fill("Ocean Beach")
        page.keyboard.press("Enter")
        expect(first.locator("h2")).to_have_text("Ocean Beach")
        assert load_outings(outings).outings[0].id == "ocean-beach"

        first.get_by_role("button", name="Split here").click()
        expect(page.locator("section")).to_have_count(4)
        assert grouped(outings) == {
            "Ocean Beach": ["f_1"],
            "2027-03-04": ["f_2"],
            "2027-03-04-2": ["f_3"],
            "-": ["f_p"],
        }
        second.get_by_label("Merge into…").select_option(
            "Ocean Beach, Thu, Mar 4, 2027"
        )
        expect(page.locator("section")).to_have_count(3)
        photo = page.locator("article", has_text="photo.jpg")
        photo.get_by_label("Move to…").select_option("Ocean Beach, Thu, Mar 4, 2027")
        expect(page.get_by_role("status")).to_contain_text("Moved photo.jpg")
        second.get_by_label("Move to…").select_option("Ungrouped")
        changed = {"Ocean Beach": ["f_1", "f_2", "f_p"], "-": ["f_3"]}
        expect(page.locator("h2")).to_have_text(["Ocean Beach", "Ungrouped"])
        assert grouped(outings) == changed

        page.reload()
        expect(page.locator("h2")).to_have_text(["Ocean Beach", "Ungrouped"])
        # A new grouping is only shown until it is saved.
        page.get_by_label("Start a new outing").fill("0.5")
        page.get_by_role("button", name="Preview").click()
        expect(page.locator("h2")).to_have_count(3)
        assert grouped(outings) == changed
        page.get_by_label("Start a new outing").fill("100")  # Not previewed.
        page.get_by_role("button", name="Save this grouping").click()
        expect(page.get_by_role("status")).to_have_text("Saved the new grouping.")
        expect(page.locator("#preview")).to_be_hidden()
        assert load_outings(outings).gap_hours == 0.5
        assert errors == []
