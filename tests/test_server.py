import http.client
import json
import os
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import ANY

import pytest
from helpers import ffmpeg
from typer.testing import CliRunner

from pocketmagpie import (
    chat,
    health,
    reference,
    samples,
    server,
    techniques,
    tools,
    workflows,
)
from pocketmagpie.assemble import (
    Clip,
    Head,
    Revision,
    load_revision,
)
from pocketmagpie.cli import app
from pocketmagpie.comments import add_comment, comments, finish_comment, sort_comment
from pocketmagpie.health import Health
from pocketmagpie.notes import set_brief, set_note
from pocketmagpie.pipeline import set_settings
from pocketmagpie.pitches import Pitch, Pitches, StoryShot
from pocketmagpie.project import (
    Look,
    ProjectSettings,
    SongSettings,
)
from pocketmagpie.proxies import make_proxies, proxy_path
from pocketmagpie.reference import references_folder
from pocketmagpie.render import Rendered, render_step
from pocketmagpie.scan import File, Library, Video, library, scan
from pocketmagpie.sheets import LookPair, LookPairs
from pocketmagpie.song import Bar, Song, Waveform
from pocketmagpie.state import (
    Brief,
    ColourChoice,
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
from pocketmagpie.watch import ClipNotes, ClipResult, Event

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
    recent = [str(chosen), str(folder.root)]
    workflow = {"id": "first", "name": "First workflow", "count": 1}
    both = {"folder": str(chosen), "workflow": workflow, "recent": recent}
    assert (code, json.loads(body)) == (200, both)
    assert active_folder().root == chosen
    monkeypatch.setattr(server, "choose_folder", lambda: None)
    _, _, body = ask(address, "/api/folder/choose", "POST", **ours)
    assert json.loads(body) == both
    assert post(address, "folder/open", path=str(folder.root))[0] == 200
    assert active_folder() == folder
    assert activities(folder)[-1].command == f"open {folder.root}"
    found = status(address)
    assert found["project"]["clips"]["total"] == 0
    assert found["steps"]["scan"]["status"] == "missing"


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
    found = json.loads(ask(address, "/api/folder")[2])
    assert found == {"folder": None, "workflow": None, "recent": []}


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
    Library(files=[file]).save(folder.analysis / "library.json")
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
    Library(files=files).save(folder.analysis / "library.json")
    return folder


def hours(number):
    return timedelta(hours=number)


def post(address, name, /, **details):
    headers = {"Origin": f"http://{address}", "Pmag_Key": "key"}
    body = json.dumps(details)
    status, _, answer = ask(address, f"/api/{name}", "POST", body=body, **headers)
    return status, json.loads(answer)


def test_the_wishes_are_saved_and_logged_without_the_words(address, trip):
    named = {"folder": str(trip.root), "workflow": "first"}
    assert post(address, "wishes", **named, mood="Cliffs\nand sea")[0] == 200
    choices = {"director": "ad", "colours": "soft_and_pale", "guiding_light": False}
    assert post(address, "wishes", **named, **choices)[0] == 200
    found = json.loads(ask(address, "/api/wishes")[2])
    assert found == choices | {
        "mood": "Cliffs\nand sea",
        "length": "",
        "length_before": "",
        "waiting": [],
        "begun": False,
        "has_cut": False,
        "story": None,
        "next_draft": 1,
        "song": None,
        "inspo": None,
        "clips": 0,
    }
    commands = [each.command for each in activities(trip)]
    assert "brief set --mood <text>" in commands
    logged = "brief set --director ad --colours soft_and_pale --no-guiding-light"
    assert logged in commands
    for name, change in (("another", {"mood": "x"}), ("first", {})):
        status, answer = post(
            address, "wishes", folder=str(trip.root), workflow=name, **change
        )
        assert (status, "pmag" in answer["error"]) == (400, False)


def test_a_thumbnail_is_made_for_each_clip_that_a_scan_finds(address, folder):
    shutil.copy(SYNTHETIC / "landscape.mp4", folder.root)
    (folder.root / "broken.mp4").write_bytes(b"not a video")
    found = scan(folder)
    assert (found.videos, list(found.unreadable)) == (1, ["broken.mp4"])
    [file] = library(folder).files
    status, headers, body = ask(address, f"/thumbnail/{file.id}")
    assert (status, headers["Content-Type"]) == (200, "image/jpeg")
    assert body[:2] == b"\xff\xd8"


def test_colour_choices_name_files_whose_tinted_picture_is_served(address, folder):
    shutil.copy(SYNTHETIC / "landscape.mp4", folder.root)
    scan(folder)
    make_proxies(folder)
    Brief(colours=ColourChoice.soft_and_pale).save(folder.artifacts / "brief.json")
    [file] = library(folder).files
    rows = json.loads(ask(address, "/api/colour-choices")[2])["choices"]
    [row] = [each for each in rows if each["choice"] == "soft_and_pale"]
    assert row["files"] == [file.id]
    tinted = f"/tinted/{file.id}?choice=soft_and_pale&hue={row['hue']}"
    status, headers, body = ask(address, tinted)
    assert (status, headers["Content-Type"]) == (200, "image/jpeg")
    assert body[:2] == b"\xff\xd8"
    for query in [
        "choice=sepia&hue=30",
        "choice=claude_picks&hue=30",
        "choice=soft_and_pale&hue=360",
        "choice=soft_and_pale",
    ]:
        assert ask(address, f"/tinted/{file.id}?{query}")[0] == 404, query
    assert ask(address, "/tinted/f_none?choice=soft_and_pale&hue=30")[0] == 404


def add_cut(folder, revision):
    clip = Clip(slot=1, shot="c001_w01", file="f_1", **{"in": 0.5, "out": 2}, why="")
    clip.speed = 0.5
    head = Head(alternative="a", revision=revision)
    edits = folder.artifacts / "edits"
    facts = {"parent": None, "command": "assemble", "clips": [clip]}
    look = Look(preset="muted_film")
    settings = ProjectSettings(vibe="calm", formats=["square"], look=look)
    cut = Revision(**head.model_dump(), **facts, settings=settings)
    cut.save(edits / f"a/r{revision:04}.json")
    head.save(edits / "head.json")


def status(address):
    return json.loads(ask(address, "/api/status")[2])


def test_status_says_whether_claude_is_working(address, trip):
    assert status(address)["claude"] is False
    with chat.chat_lock():
        assert status(address)["claude"] is True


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
    exports, renders = trip.root / "Exports", trip.output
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
    renders, exports = trip.output, trip.root / "Exports"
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


def test_a_loved_part_answers_its_number_and_reaches_the_page(address, trip):
    add_cut(trip, 1)
    body = {"folder": str(trip.root), "text": "x", "start": 0.5, "end": None}
    body |= {"alternative": "a", "revision": 1, "part": "clips/1", "loved": True}
    assert post(address, "comment", **body) == (200, {"id": 1})
    [shown] = json.loads(ask(address, "/api/review")[2])["comments"]
    assert (shown["part"], shown["loved"]) == ("clips/1", True)
    assert shown["about"]
    assert [line.command for line in activities(trip)][-1] == (
        "comment --at 0.5 --revision 1 --alternative a --part <text> --love -- <text>"
    )
    assert post(address, "comment", **body, replaces=1) == (200, {"id": 2})
    assert [each.id for each in comments(trip)] == [2]
    assert "--love --replaces 1 -- <text>" in activities(trip)[-1].command
    body["part"] = "Q" * 5000
    status_, answer = post(address, "comment", **body)
    assert status_ == 400 and "Q" * 41 not in json.dumps(answer)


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


def test_the_clips_are_prepared_and_the_preparing_can_be_stopped(
    address, trip, monkeypatch
):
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
    monkeypatch.setattr(server, "scan", lambda _: None)
    idle = {"ready": 0, "total": 2, "working": False}
    assert (first()["clips"], first()["ours"]) == (idle, False)
    assert post(address, "stop", **project)[0] == 400
    answers = []
    working = threading.Thread(
        target=lambda: answers.append(post(address, "prepare", **project))
    )
    working.start()
    half = {"ready": 1, "total": 2, "working": True}
    wait_for(lambda: first()["clips"] == half)
    assert first()["ours"] is True
    assert post(address, "prepare", **project)[0] == 400
    assert post(address, "workflows/new", **project, name="Grand")[0] == 200
    assert first()["ours"] is True
    assert post(address, "stop", **project)[0] == 400
    assert first()["clips"] == half
    assert post(address, "stop", **project, clips=True)[0] == 200
    working.join()
    assert answers == [(400, {"error": "Stopped."})]
    assert first()["clips"] == half | {"working": False}

    monkeypatch.setattr("pocketmagpie.proxies._make", lambda *_: None)
    code, made = post(address, "prepare", **project)
    assert (code, made["ready"]) == (200, 2)
    shown = activities(trip)
    assert (shown[-1].command, shown[-1].actor) == ("proxies", "you-ui")
    copying = [line.result for line in shown if line.command == "proxies"]
    assert copying[-2:] == ["stopped", "ok"]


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
    path = folder.artifacts / "pitches/pitches.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    Pitches(pitches=kept).save(path)


def draft_tracks(trip):
    keep_pitches(trip, 1, 2)
    add_cut(trip, 1)
    first = load_revision(trip)
    edits = trip.artifacts / "edits"
    for letter, number, pitch in (
        ("a", 2, 2), ("b", 1, 2), ("a", 3, None), ("a", 4, 2)
    ):  # fmt: skip
        head = Head(alternative=letter, revision=number)
        new = first.model_copy(update={**head.model_dump(), "pitch": pitch})
        new.save(edits / f"{letter}/r{number:04}.json")
    renders = trip.output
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
    path = trip.artifacts / "pitches/pitches.json"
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
    renders = trip.output
    renders.mkdir()
    for number, pitch in pitch_of_each:
        head = Head(alternative="a", revision=number)
        new = first.model_copy(update={**head.model_dump(), "pitch": pitch})
        new.save(trip.artifacts / f"edits/a/r{number:04}.json")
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


def test_drafts_under_a_pitch_and_its_revision_are_compared_as_one_pitch(trip):
    revised_drafts(trip, ((2, 1), (3, 3), (4, 2)))
    assert add_variant(trip, "pacing", "2", "fast", "3", "slow").pitch == 3
    with pytest.raises(UserError, match="same pitch"):
        add_variant(trip, "pacing", "2", "fast", "4", "slow")


def add_reference_file(folder, name, seconds_long, added):
    path = folder.state / f"references/{name}.mp4"
    path.parent.mkdir(exist_ok=True)
    source = f"color=c=red:s=64x36:r=30:d={seconds_long}"
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", path)
    os.utime(path, (added, added))


def test_the_review_shows_the_reference_that_was_added_last(address, trip):
    assert json.loads(ask(address, "/api/review")[2])["reference_facts"] is None
    add_reference_file(trip, "zebra", 1, added=1)
    add_reference_file(trip, "ant", 1, added=2)
    found = json.loads(ask(address, "/api/review")[2])
    assert found["reference_facts"]["name"] == "ant"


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
    result.save(trip.analysis / "watch/f_1-0.000-1.000-local.json")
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
    place = trip.artifacts
    (place / "sheets").mkdir(parents=True)
    (place / "pitches").mkdir()
    for name in SHEETS:
        where = "pitches" if name.startswith("pitch-") else "sheets"
        (place / where / name).write_bytes(b"\xff\xd8jpg")
    (place / "audio").mkdir()
    (place / "audio/song.flac").write_bytes(b"flac")
    (trip.state / "references").mkdir()
    shutil.copy(SYNTHETIC / "landscape.mp4", trip.state / "references/ref.mp4")
    Brief(mood="calm", at=at, actor="claude").save(trip.artifacts / "brief.json")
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
    assert (second["note"], second["watched"]) == (None, [])
    [reference] = found["references"]
    assert reference["name"] == "ref"
    assert set(found["sheets"]) == set(SHEETS)
    assert found["videos"] == []


def test_only_the_parts_of_the_newest_fingerprint_are_shown(address, kept):
    older = ClipResult(
        clip="c001",
        start=0,
        end=20,
        watched=True,
        notes=ClipNotes(action_arc="Old", camera="static", mood="old"),
    )
    place = kept.analysis / "watch"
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
        kept.artifacts / "beats.json"
    )
    found = project(address)
    assert "error" in found["song"]
    assert found["brief"]["mood"] == "calm"


def test_a_link_to_nothing_is_not_a_sheet(address, kept):
    (kept.artifacts / "sheets/gone.jpg").symlink_to(kept.root / "nowhere.jpg")
    assert set(project(address)["sheets"]) == set(SHEETS)
    assert ask(address, "/sheet/top.jpg")[0] == 200


def test_a_sheet_and_a_reference_are_served_by_a_listed_name(address, kept):
    assert ask(address, "/sheet/top.jpg")[2] == b"\xff\xd8jpg"
    status, headers, body = ask(address, "/reference/ref")
    assert (status, headers["Content-Type"]) == (200, "video/mp4")
    assert body == (kept.state / "references/ref.mp4").read_bytes()
    for path in ("/sheet/missing.jpg", "/sheet/..", "/sheet/%2e%2e%2ffolder.json"):
        assert ask(address, path)[0] == 404
    for path in ("/reference/nope", "/reference/..%2fref", "/reference/.."):
        assert ask(address, path)[0] == 404


def test_status_gives_the_memory_pressure(address, folder, monkeypatch):
    short = Health.unknown().model_copy(
        update={"pressure": "warn", "swap_used_gb": 9.1}
    )
    monkeypatch.setattr(health, "read", lambda: short)
    assert status(address)["health"] == {"pressure": "warn"}


def test_the_look_of_one_shot_is_of_the_draft_that_is_watched(
    address, trip, monkeypatch
):
    draft = trip.output / "trip-square-r3b-draft-0123abcd.mp4"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.touch()
    asked = []

    def drawn(folder, side, head, shot, format_, *, for_page):
        asked.append((head.revision, head.alternative, format_, shot, for_page))
        pair = LookPair(
            shot=shot,
            start=0,
            end=1,
            at=0.5,
            without=str(trip.artifacts / "sheets/plain.jpg"),
            drawn_with=str(trip.artifacts / "sheets/drawn.jpg"),
        )
        return LookPairs(shots=[pair], warnings=[])

    monkeypatch.setattr(server, "look_pairs", drawn)

    status, _, body = ask(address, f"/api/look?video={draft.name}&shot=2")

    assert (status, json.loads(body)) == (
        200,
        {"without": "plain.jpg", "with": "drawn.jpg"},
    )
    assert asked == [(3, "b", "square", 2, True)]
    assert ask(address, "/api/look?video=other.mp4&shot=2")[0] == 404
    assert ask(address, f"/api/look?video={draft.name}&shot=two")[0] == 400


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


def test_a_technique_is_removed_by_the_app_and_that_is_recorded(address, trip):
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
    assert post(address, "technique/remove", name="grid")[1] == {}
    assert techniques.names() == ["taken"]
    assert [line.command for line in activities(trip)] == ["<text> remove"]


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
    folder.artifacts.mkdir(parents=True, exist_ok=True)
    bar = Bar(start=0, end=16, energy=0.1, band="high")
    Song(duration=16, beats=[2, 2.5, 3], downbeats=[2], bars=[bar]).save(
        folder.artifacts / "beats.json"
    )
    Waveform(peaks_per_second=2, peaks=[0.1 * n for n in range(32)]).save(
        folder.artifacts / "waveform.json"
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


def test_the_page_makes_and_switches_workflows_and_refuses_a_stale_one(address, folder):
    here = str(folder.root)
    assert status(address)["workflow"] == {
        "id": "first",
        "name": "First workflow",
        "count": 1,
    }
    code, made = post(
        address, "workflows/new", folder=here, workflow="first", name="Grand"
    )
    assert (code, made["current"]["id"]) == (200, "grand")
    assert status(address)["workflow"] == {"id": "grand", "name": "Grand", "count": 2}
    code, answer = post(
        address, "workflows/switch", folder=here, workflow="first", name="grand"
    )
    assert (code, "reload the page" in answer["error"]) == (400, True)
    code, _ = post(
        address, "workflows/switch", folder=here, workflow="grand", name="first"
    )
    assert code == 200
    post(address, "workflows/rename", folder=here, name="grand", to="Big")
    post(address, "workflows/remove", folder=here, name="Big")
    post(address, "workflows/restore", folder=here, name="Big", to="Bigger")
    post(address, "workflows/new", folder=here, name="Copy", copy=True)
    listed = json.loads(ask(address, "/api/workflows")[2])
    assert [each["name"] for each in listed["workflows"]] == [
        "First workflow",
        "Bigger",
        "Copy",
    ]
    assert [line.command for line in activities(folder)][:2] == [
        "workflow new <text>",
        "workflow switch <text>",
    ]


def test_a_long_running_app_follows_every_switch(folder):
    with recorded("app"):
        server._follow_the_users_workflow()
        assert active_folder().workflow == "first"
        workflows.new_workflow(folder.root, "Grand", copy=False, chat_running=False)
        assert active_folder().workflow == "grand"


def test_the_inspo_shown_is_the_one_the_brief_of_the_workflow_names(
    folder, monkeypatch
):
    place = references_folder(folder)
    place.mkdir(parents=True, exist_ok=True)
    (place / "couple.mp4").touch()
    monkeypatch.setattr(reference, "newest_reference", lambda _: "scenic")
    assert reference.followed_reference(folder) == "scenic"
    set_brief(folder, {"reference": "couple"})
    assert reference.followed_reference(folder) == "couple"
    set_brief(folder, {"reference": "a film I like"})
    assert reference.followed_reference(folder) == "scenic"
    (folder.artifacts / "brief.json").write_text("{")
    assert reference.followed_reference(folder) == "scenic"


def test_two_workflows_render_from_the_page_at_once(address, trip, monkeypatch):
    project = {"folder": str(trip.root)}
    started, go_on = [], threading.Event()

    def make(folder, **_):
        started.append(folder.workflow)
        assert go_on.wait(5)
        raise UserError("Drawn.")

    monkeypatch.setattr(server, "render", make)
    answers = []

    def draft():
        answers.append(post(address, "render", **project, confirmed=None)[1]["error"])

    first = threading.Thread(target=draft)
    first.start()
    wait_for(lambda: len(started) == 1)
    assert (
        "already working"
        in post(address, "render", **project, confirmed=None)[1]["error"]
    )
    assert post(address, "workflows/new", **project, name="Grand")[0] == 200
    second = threading.Thread(target=draft)
    second.start()
    wait_for(lambda: len(started) == 2)
    go_on.set()
    first.join()
    second.join()
    assert (sorted(started), answers) == (["first", "grand"], ["Drawn."] * 2)
