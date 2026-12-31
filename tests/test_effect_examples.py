import errno
import hashlib
import io
import urllib.error
from datetime import date

import pytest
from helpers import fails, pmag

from pocketmagpie import effect_examples, effects_fit
from pocketmagpie.effect_examples import Pinned
from pocketmagpie.state import UserError

VIDEO = b"a video"
STILL = b"a still"


def pinned(body):
    return Pinned(len(body), hashlib.sha256(body).hexdigest())


@pytest.fixture
def site(monkeypatch):
    bodies = {"flash.mp4": VIDEO, "flash.jpg": STILL}
    asked = []

    def urlopen(url, timeout):
        assert timeout <= 10
        name = url.removeprefix(effect_examples.ADDRESS)
        asked.append(name)
        if isinstance(bodies[name], Exception):
            raise bodies[name]
        return io.BytesIO(bodies[name])

    pins = {"flash.mp4": pinned(VIDEO), "flash.jpg": pinned(STILL)}
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(effect_examples, "pins", lambda: pins)
    monkeypatch.setattr(effect_examples, "_paused_until", 0.0)
    return bodies, asked


def on_disk():
    return sorted(path.name for path in effect_examples.folder().rglob("*"))


def test_every_example_is_an_effect_of_the_index_with_its_files_pinned():
    listed = effect_examples.examples()

    assert not set(listed) - set(effects_fit.index())
    assert len(listed) > 100
    pins = effect_examples.pins()
    assert len(pins) == 2 * sum(1 + len(each.ways) for each in listed.values())
    for name, (size, sha256) in pins.items():
        assert size > 0 and len(sha256) == 64, name
    assert effect_examples.files("Flash", "In two halves").video in pins


def test_a_file_is_fetched_once_and_then_read_from_the_disk(site):
    _, asked = site

    first = effect_examples.kept("flash.mp4")
    again = effect_examples.kept("flash.mp4")

    assert first == again
    assert first.read_bytes() == VIDEO
    assert asked == ["flash.mp4"]


@pytest.mark.parametrize(
    "body, said",
    [(b"a other", "is not the pinned"), (VIDEO + b" and more", "is longer than")],
)
def test_a_file_that_is_not_the_pinned_one_leaves_nothing_and_stops_no_other(
    site, body, said
):
    bodies, _ = site
    bodies["flash.mp4"] = body

    with pytest.raises(UserError, match=said):
        effect_examples.kept("flash.mp4")

    assert on_disk() == []
    assert effect_examples.kept("flash.jpg").read_bytes() == STILL


def test_after_the_site_was_not_reached_it_is_not_tried_again_for_30_seconds(
    site, monkeypatch
):
    bodies, asked = site
    now = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    effect_examples.kept("flash.jpg")
    bodies["flash.mp4"] = urllib.error.URLError("offline")
    for at in (100.0, 129.0):
        now[0] = at
        with pytest.raises(effect_examples.Unreachable, match="need the internet"):
            effect_examples.kept("flash.mp4")
    assert effect_examples.kept("flash.jpg").read_bytes() == STILL
    assert asked == ["flash.jpg", "flash.mp4"]

    bodies["flash.mp4"] = VIDEO
    now[0] = 131.0

    assert effect_examples.kept("flash.mp4").read_bytes() == VIDEO


def test_a_fetch_that_failed_after_try_again_was_pressed_sets_no_pause(
    site, monkeypatch
):
    def fails_late(url, timeout):
        effect_examples.try_again_now()
        raise urllib.error.URLError("offline")

    with monkeypatch.context() as hanging:
        hanging.setattr("urllib.request.urlopen", fails_late)
        with pytest.raises(effect_examples.Unreachable):
            effect_examples.kept("flash.mp4")

    assert effect_examples.kept("flash.mp4").read_bytes() == VIDEO


@pytest.mark.parametrize(
    "error, said",
    [
        (urllib.error.HTTPError("", 404, "gone", None, None), r"\(404\)"),
        (OSError(errno.ENOSPC, "No space left on device"), "No space left"),
    ],
)
def test_a_missing_file_or_a_full_disk_says_so_and_stops_no_other(site, error, said):
    bodies, _ = site
    bodies["flash.mp4"] = error

    with pytest.raises(UserError, match=said):
        effect_examples.kept("flash.mp4")

    assert effect_examples.kept("flash.jpg").read_bytes() == STILL


def test_a_name_that_is_not_listed_is_refused(site):
    _, asked = site

    with pytest.raises(UserError, match="no example file"):
        effect_examples.kept("../config.json")

    assert asked == []


def test_the_commands_fetch_examples_and_say_where_they_are(site):
    assert pmag("effect-examples", "fetch")["files"] == 2
    for path in effect_examples.folder().iterdir():
        path.unlink()
    before = pmag("effect-examples")["effects"]
    flash = next(row for row in before if row["name"] == "Flash")
    assert flash["video"] is None

    bodies, _ = site
    pins = effect_examples.pins()
    for way in effect_examples.examples()["Flash"].ways:
        for name in effect_examples.files("Flash", way.name):
            bodies[name], pins[name] = VIDEO, pinned(VIDEO)
    for name in effect_examples.files("Whip"):
        bodies[name], pins[name] = VIDEO, pinned(VIDEO)
    assert pmag("effect-examples", "fetch", "flash", "Whip")["files"] == 6

    after = next(
        row for row in pmag("effect-examples")["effects"] if row["name"] == "Flash"
    )
    assert after["still"] == str(effect_examples.folder() / "flash.jpg")
    assert after["ways"][0]["name"] == "In two halves"
    assert after["ways"][0]["video"].endswith("flash-in-two-halves.mp4")
    assert "No example of Nope" in fails("effect-examples", "fetch", "Nope")
    bodies["flash.mp4"] = urllib.error.URLError("offline")
    (effect_examples.folder() / "flash.mp4").unlink()
    said = fails("effect-examples", "fetch", "Flash")
    assert "1 of 4 files weren't fetched. The example videos need the internet" in said


def test_an_example_is_new_for_30_days():
    added = date(2026, 12, 1)

    assert effect_examples.is_new(added, date(2026, 12, 30))
    assert not effect_examples.is_new(added, date(2026, 12, 31))
    assert not effect_examples.is_new(None, added)
