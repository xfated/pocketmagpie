import json
import threading
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from pathlib import Path

import pytest
from helpers import fails, ffmpeg, pmag

from pocketmagpie import screens
from pocketmagpie.analyse import load_shots
from pocketmagpie.layers import text
from pocketmagpie.scan import library
from pocketmagpie.state import open_folder

ASK = {"from": None, "text": "make a reel of my trip", "at": 1, "typing": 2}
REPLY = {"from": "Claude", "text": "On it.", "at": 4}
CHAT = {"kind": "chat", "width": 320, "height": 360, "lines": [ASK, REPLY]}


@pytest.fixture
def folder(tmp_path, drawn):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


@pytest.fixture
def pages(monkeypatch):
    found = []
    stand_in = text._render

    def keep(work, fps, engine):
        found.append((work / "index.html").read_text())
        stand_in(work, fps, engine)

    monkeypatch.setattr(text, "_render", keep)
    return found


def draw(name, spec):
    return pmag("screens", "draw", name, json.dumps(spec))


def refused(spec, name="ask"):
    return fails("screens", "draw", name, json.dumps(spec))


def test_a_chat_becomes_a_clip_with_its_typing_times(folder):
    made = draw("ask", CHAT)
    assert made["clip"] == "c001"
    assert made["file"] == "Exports/Screens/ask.mp4"
    assert (made["width"], made["height"], made["fps"]) == (320, 360, 30)
    assert made["seconds"] == 5.5
    assert made["lines"] == [
        {"line": 1, "from": None, "typing": {"from": 1, "to": 3}, "sent": 3.5},
        {"line": 2, "from": "Claude", "typing": None, "sent": 4},
    ]
    [clip] = library(folder).files
    assert clip.video.duration == pytest.approx(5.5)
    assert clip.video.matrix == "bt709"
    assert list((folder.analysis / "proxies").glob("*.mp4"))
    [listed] = pmag("screens", "list")["screens"]
    assert (listed["name"], listed["clip"]) == ("ask", "c001")


def test_drawing_again_keeps_the_clip_and_a_change_makes_a_new_one(folder, drawn):
    draw("ask", CHAT)
    again = draw("ask", CHAT)
    assert (again["clip"], again["replaced"], len(drawn)) == ("c001", None, 1)
    changed = draw("ask", CHAT | {"seconds": 6})
    assert (changed["clip"], changed["replaced"]) == ("c002", "c001")


def test_of_the_exports_only_the_screens_are_clips(folder):
    graded = folder.root / "Exports/Graded/a.mp4"
    graded.parent.mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x36:d=1:r=10", graded)
    draw("ask", CHAT)
    assert [file.path for file in library(folder).files] == ["Exports/Screens/ask.mp4"]


def test_a_file_pmag_did_not_make_is_not_overwritten(folder):
    own = folder.root / "Exports/Screens/ask.mp4"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"mine")
    assert "not made by pmag screens" in refused(CHAT)
    assert own.read_bytes() == b"mine"
    own.unlink()
    draw("ask", CHAT)
    own.write_bytes(b"changed since")
    assert "Fix:" in refused(CHAT)
    assert own.read_bytes() == b"changed since"


def test_keys_are_uneven_in_the_same_way_every_time():
    times = screens.key_times("make it slower", 1, 2, seed=1)
    assert times == screens.key_times("make it slower", 1, 2, seed=1)
    assert times != screens.key_times("make it slower", 1, 2, seed=2)
    gaps = [b - a for a, b in pairwise(times)]
    assert (times[0], times[-1]) == (1, pytest.approx(3))
    assert min(gaps) > 0 and max(gaps) > 1.3 * min(gaps)


def test_words_cannot_end_the_script_of_the_page(folder, pages):
    draw("ask", CHAT | {"title": "</script><b>"})
    assert "</script><b>" not in pages[0]


@pytest.fixture
def filmed(folder):
    for number in range(2):
        ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=64x36:d={number + 1}:r=10",
               folder.root / f"IMG_private{number}.mp4")  # fmt: skip
    pmag("scan")
    pmag("proxies")
    return folder


def test_a_folder_shows_small_pictures_and_names_only_when_asked(filmed, pages):
    grid = {"kind": "folder", "width": 320, "clips": ["c001", "c002"]}
    made = draw("grid", grid)
    assert made["clip"] == "c003" and made["lines"] == []
    assert "IMG_private" not in pages[0] and ".jpg" in pages[0]
    draw("named", grid | {"names": True})
    assert "IMG_private0.mp4" in pages[1]


def test_a_piece_that_starts_past_the_end_of_its_clip_is_refused(filmed):
    piece = {"clip": "c001", "in": 1.5, "length": 1}
    message = refused({"kind": "timeline", "clips": [piece]}, name="strip")
    assert "c001 is 1.00 s long" in message and "Fix:" in message


def test_a_timeline_lasts_until_its_last_move(filmed):
    strip = {
        "kind": "timeline",
        "width": 320,
        "clips": [{"clip": "c001", "length": 1}, {"clip": "c002", "length": 1}],
        "stretch": {"clip": 2, "length": 2, "from": 1, "to": 3},
        "levels": [0, 0.5, 1],
    }
    assert draw("strip", strip)["seconds"] == 4.5


@pytest.mark.parametrize(
    "spec, said",
    [
        ({"kind": "desktop"}, "kind"),
        (CHAT | {"widht": 3}, "widht"),
        (CHAT | {"width": 321}, "width"),
        (CHAT | {"seconds": 2}, "after the screen ends"),
        (CHAT | {"lines": [ASK, ASK | {"at": 2}]}, "while line 1 is being typed"),
        (CHAT | {"lines": [ASK | {"send": 2}]}, "before it is typed"),
        (CHAT | {"lines": [ASK | {"at": 119}]}, "lasts at most 120 s. Fix: start"),
        (
            {
                "kind": "timeline",
                "clips": [{"clip": "c001", "length": 1}],
                "stretch": {"clip": 2, "length": 2, "from": 1, "to": 3},
            },
            "the strip has 1 clips",
        ),
        ({"kind": "folder", "clips": ["c009"]}, "c009 isn't a clip"),
        ({"kind": "folder", "clips": ["c001"] * 61}, "clips"),
    ],
)
def test_a_screen_that_cannot_be_drawn_says_how_to_fix_it(folder, spec, said):
    message = refused(spec)
    assert said in message and "Fix:" in message
    assert not Path(folder.root / "Exports").exists()


def test_a_name_that_is_a_path_is_refused(folder):
    assert "Fix:" in refused(CHAT, name="../ask")


def test_a_drawn_screen_is_analysed_when_the_project_was_before(folder):
    draw("ask", CHAT)
    assert not (folder.analysis / "shots.json").exists()
    pmag("analyse")
    draw("later", CHAT | {"seconds": 6})
    assert set(load_shots(folder).lengths) == {
        file.id for file in library(folder).files
    }


def test_two_renders_that_draw_the_same_page_at_once_both_get_it(tmp_path, monkeypatch):
    both_draw = threading.Barrier(2, timeout=10)

    def draw_slowly(work, fps, engine):
        both_draw.wait()
        assert (work / "index.html").read_text() == "page"
        (work / "layer.mov").write_text("drawn")
        both_draw.wait()

    monkeypatch.setattr(text, "_render", draw_slowly)
    monkeypatch.setattr(text, "_check", lambda file, n: None)
    with ThreadPoolExecutor() as pool:
        made = [
            pool.submit(text.drawn_page, "page", [], 30, 2, tmp_path / "cache", "text")
            for _ in range(2)
        ]
        first, second = (each.result() for each in made)
    assert first == second
    assert first.read_text() == "drawn"
    assert [path.name for path in (tmp_path / "cache").iterdir()] == [first.name]
