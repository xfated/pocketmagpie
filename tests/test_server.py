import http.client
import json
import threading

import pytest
from typer.testing import CliRunner

from pocketmagpie import server, tools
from pocketmagpie.cli import app
from pocketmagpie.proxies import proxy_path
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.state import active_folder, open_folder
from pocketmagpie.tools import ToolError

FACTS = dict.fromkeys(["primaries", "transfer", "matrix"]) | {"bit_depth": 8}
FACTS |= {"width": 64, "height": 36, "rotation": 0, "start": 0, "duration": 1}
VIDEO = Video(fps=30, nominal_fps=30, **FACTS)


@pytest.fixture
def address(monkeypatch):
    """A running server."""
    monkeypatch.setenv("PMAG_ACTOR", "")
    listener = server.listen(0)
    running = server.create(listener)
    thread = threading.Thread(target=running.run, args=[[listener]])
    thread.start()
    yield server.address(listener)
    running.should_exit = True
    thread.join()


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def ask(address, path, method="GET", **headers):
    """The status, headers and body of the answer. `_` stands for `-` in a header."""
    connection = http.client.HTTPConnection(address, timeout=10)
    headers = {name.replace("_", "-"): value for name, value in headers.items()}
    connection.request(method, path, headers=headers)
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


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},  # A site whose name was pointed at this Mac.
        {"Host": "127.0.0.1"},
        {"Sec_Fetch_Site": "cross-site"},  # An image or a frame in another site.
        {"Sec_Fetch_Site": "same-site"},  # Another server on this Mac.
    ],
)
def test_other_websites_can_read_nothing(address, folder, headers):
    assert ask(address, "/api/folder")[0] == 200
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
