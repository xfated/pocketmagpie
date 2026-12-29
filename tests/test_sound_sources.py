import hashlib
import http.client
import io
import json
import tarfile
import urllib.request
import urllib.response
from pathlib import Path

import numpy as np
import pytest
from helpers import ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie import machines, song, songs
from pocketmagpie.cli import app
from pocketmagpie.sound import extract, kit, library, online, recordings
from pocketmagpie.sound.facts import RATE, decode
from pocketmagpie.sound.library import sounds
from pocketmagpie.state import UserError, config, config_path, open_folder

FIXTURES = Path(__file__).parent / "synthetic"
KEY = "secret-key-123"
FIRST, SECOND, THIRD, FOURTH, FIFTH = (
    f"{n}0000000-0000-0000-0000-000000000000" for n in range(1, 6)
)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


@pytest.fixture(autouse=True)
def no_kit_sounds_in_a_search(monkeypatch):
    monkeypatch.setattr(kit, "named", lambda words: [])


def with_key(key=KEY):
    saved = config()
    saved.freesound_key = key
    saved.save(config_path())


def openverse_item(id, licence, **more):
    return {
        "id": id,
        "title": f"Title {id[:1]}",
        "creator": "Ann",
        "license": licence,
        "license_version": "4.0",
        "foreign_landing_url": f"https://example.org/{id[:1]}",
        "url": f"https://example.org/{id[:1]}.mp3",
        "duration": 1500,
    } | more


def freesound_item(id, licence):
    return {
        "id": id,
        "name": f"Sound {id}",
        "username": "bob",
        "license": licence,
        "duration": 2.5,
        "previews": {"preview-hq-mp3": f"https://cdn.example.org/{id}.mp3"},
        "url": f"https://freesound.org/s/{id}/",
    }


SEARCHES = {
    "openverse": {
        "results": [
            openverse_item(FIRST, "cc0"),
            openverse_item(SECOND, "pdm"),
            openverse_item(THIRD, "by"),
            openverse_item(FOURTH, "by-nc"),
            openverse_item(FIFTH, "by-sa"),
        ]
    },
    "freesound": {
        "results": [
            freesound_item(5, "Creative Commons 0"),
            freesound_item(6, "Attribution NonCommercial"),
            freesound_item(7, "Attribution"),
            freesound_item(8, "Sampling+"),
        ]
    },
}


@pytest.fixture
def asked(monkeypatch):
    urls = []

    def fetch(url):
        urls.append(url)
        name = "openverse" if "openverse" in url else "freesound"
        if isinstance(SEARCHES[name], Exception):
            raise SEARCHES[name]
        return SEARCHES[name]

    monkeypatch.setattr(online, "fetch_json", fetch)
    return urls


def test_find_merges_both_places_sends_only_the_words_and_keeps_licences_that_may_be_used(
    folder, asked
):
    with_key()
    found = pmag("sounds", "find", "camera", "click", "--licence", "any")
    ids = {row["id"] for row in found["sounds"]}
    assert ids == {
        f"openverse:{FIRST}",
        f"openverse:{SECOND}",
        f"openverse:{THIRD}",
        "freesound:5",
        "freesound:7",
    }
    by = {row["id"]: row for row in found["sounds"]}
    assert by[f"openverse:{THIRD}"]["credit"] == (
        "Title 3 by Ann, CC BY 4.0, https://example.org/3"
    )
    assert by["freesound:7"]["credit"].startswith("Sound 7 by bob, CC BY")
    assert by["freesound:5"]["credit"] is None
    assert by[f"openverse:{FIRST}"]["length"] == 1.5
    assert found["notes"] == []
    assert "q=camera+click" in asked[0] and "query=camera+click" in asked[1]
    assert "freesound.org/apiv2/search/" in asked[1]
    assert all(str(folder.root) not in url and "Trip" not in url for url in asked)
    assert KEY not in CliRunner().invoke(app, ["sounds", "find", "whoosh"]).output
    no_credit = pmag("sounds", "find", "x")["sounds"]
    assert {row["licence"] for row in no_credit} == {"cc0", "pdm"}
    assert len(no_credit) == 3


def test_find_says_when_freesound_is_skipped_for_want_of_a_key(folder, asked):
    found = pmag("sounds", "find", "whoosh")
    assert len(asked) == 1
    assert "Freesound was skipped" in found["notes"][0]
    assert "freesound_key" in found["notes"][0]


@pytest.mark.parametrize(
    "failure",
    [
        OSError(f"boom {KEY}"),
        http.client.IncompleteRead(b"x"),
        http.client.BadStatusLine(""),
    ],
)
def test_a_place_that_fails_becomes_a_note_and_the_other_still_answers(
    folder, asked, monkeypatch, failure
):
    with_key()
    monkeypatch.setitem(SEARCHES, "openverse", failure)
    found = pmag("sounds", "find", "whoosh")
    assert {row["source"] for row in found["sounds"]} == {"freesound"}
    [note] = found["notes"]
    assert "Openverse" in note and KEY not in note and "https" not in note


@pytest.fixture
def mp3(tmp_path):
    made = tmp_path / "served.mp3"
    ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=0.5", made)
    return made


@pytest.fixture
def served(monkeypatch, mp3):
    details = {"details": openverse_item(FIRST, "by")}
    downloads = []

    def fetch(url):
        return details["details"]

    def opened(url):
        downloads.append(url)
        return io.BytesIO(mp3.read_bytes())

    monkeypatch.setattr(online, "fetch_json", fetch)
    monkeypatch.setattr(online, "_open", opened)
    return details, downloads


def test_get_keeps_a_wav_with_its_record_and_credit(folder, served):
    got = pmag(
        "sounds", "get", f"openverse:{FIRST}", "--name", "click", "--role", "tick"
    )
    assert got["licence"] == "by" and got["cleared"] and got["quality"] == "original"
    assert got["credit"] == "Title 1 by Ann, CC BY 4.0, https://example.org/1"
    path = sounds.check("click")
    assert path.suffix == ".wav"
    [row] = pmag("sounds", "list")["sounds"]
    assert (row["source"], row["role"], row["url"]) == (
        "downloaded",
        "tick",
        "https://example.org/1",
    )
    assert sorted(path.parent.glob("*")) == [path.with_suffix(".json"), path]


def test_get_through_freesound_says_that_it_is_a_preview(folder, monkeypatch, served):
    with_key()
    monkeypatch.setattr(
        online, "fetch_json", lambda url: freesound_item(5, "Creative Commons 0")
    )
    got = pmag("sounds", "get", "freesound:5", "--name", "boom")
    assert got["quality"] == "preview" and got["credit"] is None


def test_get_refuses_a_licence_that_changed_and_a_bad_id(folder, served):
    details, downloads = served
    details["details"] = openverse_item(FIRST, "by-nc")
    refused = CliRunner().invoke(
        app, ["sounds", "get", f"openverse:{FIRST}", "--name", "a"]
    )
    assert "licence is not cc0, pdm or by" in refused.stderr
    bad = CliRunner().invoke(
        app, ["sounds", "get", "https://x.org/a.mp3", "--name", "a"]
    )
    assert "not a sound id" in bad.stderr
    assert downloads == [] and not sounds.names()


RISING = "aevalsrc='0.02*(1+floor(t))*sin(880*PI*t)':d=5"


def packed(sound, member, folder):
    archive = folder / "archive.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(sound, member)
    return archive.read_bytes()


@pytest.fixture
def recorded(tmp_path, monkeypatch, served):
    def serve(key, sha256=None, **changes):
        real = recordings.by_identifier(f"recorded:{key}")
        sound = tmp_path / "tone.ogg"
        ffmpeg("-f", "lavfi", "-i", RISING, sound)
        member = real.download.member
        body = packed(sound, member, tmp_path) if member else sound.read_bytes()
        digest = sha256 or hashlib.sha256(body).hexdigest()
        download = real.download._replace(sha256=digest)
        known = real._replace(download=download, **changes)
        monkeypatch.setattr(recordings, "RECORDINGS", (known,))
        other = online._open
        monkeypatch.setattr(
            online,
            "_open",
            lambda url: io.BytesIO(body) if url == download.address else other(url),
        )

    return serve


def test_find_lists_a_recording_first_and_by_a_search_word(folder, asked):
    first, *others = pmag("sounds", "find", "campfire")["sounds"]
    assert (first["id"], first["source"]) == ("recorded:fireplace", "recorded")
    assert others and all(row["source"] == "openverse" for row in others)


def test_a_recording_that_matches_only_one_of_the_words_is_left_out():
    assert recordings.search("crowd cheering") == []
    assert [each.key for each in recordings.search("river water")] == ["stream"]


def test_find_still_lists_recordings_when_no_place_answers(folder, asked, monkeypatch):
    monkeypatch.setitem(SEARCHES, "openverse", OSError("offline"))
    found = pmag("sounds", "find", "Campfire")
    assert [row["id"] for row in found["sounds"]] == ["recorded:fireplace"]


def test_no_recording_needs_a_credit():
    assert {each.licence for each in recordings.RECORDINGS} <= {"cc0", "pdm"}


def test_get_keeps_a_recording_louder_with_its_licence_and_page(folder, recorded):
    recorded("crickets")
    got = pmag("sounds", "get", "recorded:crickets", "--name", "night")
    page = "https://soundbible.com/2083-Crickets-Chirping-At-Night.html"
    assert (got["licence"], got["credit"], got["quality"]) == ("pdm", None, "original")
    [row] = pmag("sounds", "list")["sounds"]
    assert (row["source"], row["url"]) == ("downloaded", page)
    heard = np.abs(decode(sounds.check("night"))).max()
    assert heard == pytest.approx(0.1 * 10 ** (4.7 / 20), rel=0.05)


def test_get_keeps_only_the_good_part_of_a_long_recording(folder, recorded):
    recorded("thunder", start=2, length=1, gain_decibels=0)
    pmag("sounds", "get", "recorded:thunder", "--name", "thunder")
    heard = decode(sounds.check("thunder"))
    assert len(heard) == pytest.approx(RATE, rel=0.01)
    assert np.abs(heard).max() == pytest.approx(0.06, rel=0.05)


def test_get_keeps_a_raised_recording_from_clipping(folder, recorded):
    recorded("wind", gain_decibels=30)
    pmag("sounds", "get", "recorded:wind", "--name", "wind")
    assert np.abs(decode(sounds.check("wind"))).max() < 0.9


def test_get_cuts_what_is_below_a_recordings_lowest_hertz(folder, recorded):
    recorded("rain", gain_decibels=0, lowest_hertz=1500)
    pmag("sounds", "get", "recorded:rain", "--name", "rain")
    assert np.abs(decode(sounds.check("rain"))).max() < 0.02


def test_a_recording_with_a_wrong_checksum_leaves_nothing(folder, recorded):
    recorded("birds", sha256="0" * 64)
    failed = CliRunner().invoke(
        app, ["sounds", "get", "recorded:birds", "--name", "birds"]
    )
    assert failed.exit_code == 1 and "checksum" in failed.stderr
    assert "Fix:" in failed.stderr
    assert not list(sounds.folder.glob("*"))


def test_kinds_lists_the_recordings():
    listed = pmag("sounds", "kinds")["recordings"]
    by_id = {row["id"]: row for row in listed}
    assert len(by_id) == len(recordings.RECORDINGS)
    assert by_id["recorded:fireplace"] == {
        "id": "recorded:fireplace",
        "title": "Fireplace",
        "length": 25.55,
        "licence": "pdm",
    }


@pytest.mark.parametrize("identifier", [f"openverse:{FIRST}", "recorded:birds"])
def test_claude_needs_a_yes_for_each_get_and_it_works_once(
    folder, recorded, monkeypatch, identifier
):
    recorded("birds")
    command = ["sounds", "get", identifier, "--name", "click"]
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    asked_first = CliRunner().invoke(app, command)
    assert asked_first.exit_code == 4 and "pmag approve" in asked_first.stderr
    assert not sounds.names()
    request = asked_first.stderr.split("pmag approve ")[1].split()[0]
    monkeypatch.delenv("PMAG_ACTOR")
    assert CliRunner().invoke(app, ["approve", request]).exit_code == 0
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert CliRunner().invoke(app, command).exit_code == 0
    assert sounds.names() == ["click"]
    again = CliRunner().invoke(app, [*command[:-1], "click2"])
    assert again.exit_code == 4
    bad_role = CliRunner().invoke(app, [*command[:-1], "click3", "--role", "no way"])
    assert bad_role.exit_code == 1 and "role" in bad_role.stderr
    assert "pmag approve" not in bad_role.stderr


def test_a_yes_used_during_the_download_leaves_no_sound(folder, served, monkeypatch):
    command = ["sounds", "get", f"openverse:{FIRST}", "--name", "click"]
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    request = (
        CliRunner().invoke(app, command).stderr.split("pmag approve ")[1].split()[0]
    )
    monkeypatch.delenv("PMAG_ACTOR")
    CliRunner().invoke(app, ["approve", request])
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    store = online.get_sound

    def store_then_lose_the_yes(row, name, role, **more):
        made = store(row, name, role, **more)
        request = machines.check_approval(
            folder,
            command="sounds get",
            revision=machines.current_revision(folder),
            inputs=f"openverse:{FIRST}",
        )
        machines.mark_used(folder, request)
        return made

    monkeypatch.setattr(online, "get_sound", store_then_lose_the_yes)
    lost = CliRunner().invoke(app, command)
    assert lost.exit_code == 4 and "took back" in lost.stderr
    assert not sounds.names()
    assert not (sounds.folder / "click.json").exists()


def test_a_failed_download_keeps_the_yes(folder, served, monkeypatch):
    command = ["sounds", "get", f"openverse:{FIRST}", "--name", "click"]
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    asked_first = CliRunner().invoke(app, command)
    request = asked_first.stderr.split("pmag approve ")[1].split()[0]
    monkeypatch.delenv("PMAG_ACTOR")
    CliRunner().invoke(app, ["approve", request])
    monkeypatch.setenv("PMAG_ACTOR", "claude")

    def broken(url, target):
        raise http.client.IncompleteRead(b"x")

    with monkeypatch.context() as patch:
        patch.setattr(online, "download", broken)
        failed = CliRunner().invoke(app, command)
    assert failed.exit_code != 0 and "Openverse gave no answer" in failed.stderr
    assert not sounds.names()
    assert CliRunner().invoke(app, command).exit_code == 0


def test_a_download_that_is_not_sound_leaves_nothing_in_the_library(
    folder, served, monkeypatch
):
    def unreadable(path):
        raise UserError("download can't be read as sound")

    monkeypatch.setattr(online, "read_sound", unreadable)
    failed = CliRunner().invoke(
        app, ["sounds", "get", f"openverse:{FIRST}", "--name", "click"]
    )
    assert "can't be read as sound" in failed.stderr
    assert not list(sounds.folder.glob("*"))


def test_claude_is_told_what_a_get_is_for_and_the_name_is_checked_first(
    folder, served, monkeypatch
):
    details, _ = served
    details["details"] = openverse_item(FIRST, "by", title="Big\nBang " + "x" * 200)
    pmag("sounds", "get", f"openverse:{FIRST}", "--name", "taken")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    used = CliRunner().invoke(
        app, ["sounds", "get", f"openverse:{FIRST}", "--name", "taken"]
    )
    assert used.exit_code == 1 and "already used" in used.stderr
    assert not (folder.state / "approvals.jsonl").exists()
    asked_for = CliRunner().invoke(
        app, ["sounds", "get", f"openverse:{FIRST}", "--name", "click"]
    )
    assert f"openverse:{FIRST}" in asked_for.stderr
    assert "Big Bang xxx" in asked_for.stderr and "licence by" in asked_for.stderr
    assert "x" * 81 not in asked_for.stderr
    request = asked_for.stderr.split("pmag approve ")[1].split()[0]
    waiting = CliRunner().invoke(app, ["status"])
    assert f"wants to sounds get openverse:{FIRST}" in waiting.output
    monkeypatch.delenv("PMAG_ACTOR")
    approved = CliRunner().invoke(app, ["approve", request])
    assert f"sounds get openverse:{FIRST}" in approved.output


def test_a_download_refuses_http_without_opening_anything(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", opened.append)
    with pytest.raises(UserError, match="https"):
        online.download("http://example.org/a.mp3", tmp_path / "a")
    assert opened == [] and not (tmp_path / "a").exists()


class Hosts(urllib.request.HTTPSHandler):
    def __init__(self, pages):
        super().__init__()
        self.pages = pages
        self.asked = []

    def https_open(self, request):
        self.asked.append((request.full_url, request.get_header("User-agent")))
        code, location, body = self.pages[request.full_url]
        headers = http.client.HTTPMessage()
        if location:
            headers["Location"] = location
        answer = urllib.response.addinfourl(
            io.BytesIO(body), headers, request.full_url, code
        )
        answer.msg = "answer"
        return answer


def opened_through(monkeypatch, pages):
    hosts = Hosts(pages)
    original = urllib.request.build_opener
    monkeypatch.setattr(
        urllib.request, "build_opener", lambda *more: original(*more, hosts)
    )
    return hosts


def test_a_redirect_from_https_to_https_is_followed_and_its_body_returned(
    monkeypatch,
):
    hosts = opened_through(
        monkeypatch,
        {
            "https://example.org/a": (302, "https://cdn.example.org/b", b""),
            "https://cdn.example.org/b": (200, None, b'{"found": true}'),
        },
    )
    assert online.fetch_json("https://example.org/a") == {"found": True}
    assert hosts.asked == [
        ("https://example.org/a", "PocketMagpie"),
        ("https://cdn.example.org/b", "PocketMagpie"),
    ]


def test_a_redirect_from_https_to_http_is_refused_before_anything_is_asked(
    monkeypatch,
):
    hosts = opened_through(
        monkeypatch,
        {
            "https://example.org/a": (301, "http://example.org/b", b""),
            "http://example.org/b": (200, None, b"{}"),
        },
    )
    with pytest.raises(UserError) as refused:
        online.fetch_json("https://example.org/a")
    assert str(refused.value) == "A download was sent to an address that is not https"
    assert hosts.asked == [("https://example.org/a", "PocketMagpie")]


def test_a_redirect_to_https_gives_a_request_for_the_new_address():
    handler = online._OnlyHttps()
    request = urllib.request.Request("https://example.org/a", headers={"X": "y"})
    again = handler.redirect_request(
        request, None, 302, "Found", {}, "HTTPS://example.org/b c"
    )
    assert again.full_url == "HTTPS://example.org/b%20c"
    assert again.get_method() == "GET"


@pytest.mark.parametrize(
    "address",
    ["http://example.org/b", "ftp://example.org/b", "//example.org/b", "https:/b"],
)
def test_a_redirect_to_anything_but_https_is_refused(address):
    handler = online._OnlyHttps()
    request = urllib.request.Request("https://example.org/a")
    with pytest.raises(UserError, match="not https"):
        handler.redirect_request(request, None, 302, "Found", {}, address)


def reference_with_sound(
    folder, tmp_path, name, sound=True, tone="sine=f=440:r=48000:d=3"
):
    source = tmp_path / f"{name}.mov"
    audio = ["-f", "lavfi", "-i", tone, "-c:a", "aac"]
    ffmpeg(
        "-i",
        FIXTURES / "two_scenes.mp4",
        *(audio if sound else ["-an"]),
        "-c:v",
        "copy",
        source,
    )
    pmag("reference", "add", source, "--name", name)


def test_extract_saves_an_uncleared_guide_and_lists_only_cleared_sounds(
    folder, tmp_path
):
    reference_with_sound(folder, tmp_path, "my_reel")
    pmag("sounds", "make", "whoosh", "--name", "mine", "--length", "1")
    other = tmp_path / "other.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=d=0.3", other)
    pmag("sounds", "add", other, "--not-cleared")
    found = pmag(
        "sounds",
        "extract",
        "my_reel",
        "--start",
        "0.5",
        "--end",
        "1.5",
        "--name",
        "guide",
        "--role",
        "whoosh",
    )
    row = found["sound"]
    assert (row["source"], row["cleared"], row["clip"]) == (
        "extracted",
        False,
        "my_reel",
    )
    assert (row["licence"], row["role"]) == ("none", "whoosh")
    assert row["length"] == pytest.approx(1, abs=0.05) and row["peak"] >= 0
    assert [each["name"] for each in found["closest"]] == ["mine"]
    assert found["closest"][0]["distance"] >= 0
    assert found["make"] == {"kind": "whoosh", "length": pytest.approx(1, abs=0.05)}
    assert sounds.check("guide").suffix == ".wav"


def test_an_extracted_whoosh_is_clamped_to_its_own_longest(folder, tmp_path):
    reference_with_sound(folder, tmp_path, "my_reel", tone="sine=f=440:r=48000:d=8")
    found = pmag(
        "sounds",
        "extract",
        "my_reel",
        *("--start", "0", "--end", "5.8", "--name", "guide", "--role", "whoosh"),
    )
    assert found["make"]["length"] == pytest.approx(5, abs=0.05)


def band_energy(name, hertz):
    samples = decode(sounds.check(name))
    spectrum = np.abs(np.fft.rfft(samples)) ** 2
    heard = np.fft.rfftfreq(len(samples), 1 / RATE)
    return spectrum[abs(heard - hertz) < 50].sum()


def extract_cleaned(name, *options, start="0", end="2.5"):
    return pmag(
        "sounds", "extract", "my_reel", "--start", start, "--end", end,
        "--name", name, *options,
    )  # fmt: skip


def test_extract_cuts_the_bands_around_the_sound(folder, tmp_path):
    three = (
        "aevalsrc='0.2*(sin(2*PI*100*t)+sin(2*PI*1000*t)+sin(2*PI*8000*t))':s=48000:d=3"
    )
    reference_with_sound(folder, tmp_path, "my_reel", tone=three)
    extract_cleaned("raw")
    found = extract_cleaned("cut", "--low-cut", "500", "--high-cut", "4000")
    for hertz, falls in ((100, True), (1000, False), (8000, True)):
        kept = band_energy("cut", hertz) / band_energy("raw", hertz)
        assert (kept < 0.01) == falls and (kept > 0.5) != falls
    assert found["cleanup"] == {"low_cut": 500, "high_cut": 4000}
    assert found["before"]["length"] == pytest.approx(2.5, abs=0.05)
    assert found["sound"]["cleared"] is False


def reference_with_burst(tmp_path):
    hiss = "anoisesrc=a=0.003:r=48000:d=1"
    burst = "sine=f=800:r=48000:d=0.5,volume=0.5"
    steps = f"{hiss}[a];{burst}[b];{hiss}[c];[a][b][c]concat=n=3:v=0:a=1[out]"
    source = tmp_path / "burst.wav"
    ffmpeg("-filter_complex", steps, "-map", "[out]", source)
    ffmpeg(
        "-i", FIXTURES / "two_scenes.mp4", "-i", source, "-map", "0:v", "-map", "1:a",
        "-c:v", "copy", "-c:a", "aac", tmp_path / "burst.mov",
    )  # fmt: skip
    pmag("reference", "add", tmp_path / "burst.mov", "--name", "burst")


def refused_extract(*words):
    shown = CliRunner().invoke(app, ["sounds", "extract", *words, "--name", "g"])
    assert shown.exit_code != 0 and not sounds.names()
    return shown.stderr


def test_extract_gate_and_trim_keep_only_the_burst(folder, tmp_path):
    reference_with_burst(tmp_path)
    found = pmag(
        "sounds", "extract", "burst", "--start", "0", "--end", "2.5",
        "--name", "only", "--gate", "-30", "--trim",
    )  # fmt: skip
    assert found["before"]["length"] == pytest.approx(2.5, abs=0.05)
    assert found["sound"]["length"] == pytest.approx(0.5, abs=0.15)


def test_extract_refuses_a_trim_that_leaves_nothing(folder, tmp_path):
    reference_with_sound(
        folder, tmp_path, "my_reel", tone="sine=f=440:r=48000:d=3,volume=0.01"
    )
    assert "Nothing is left" in refused_extract(
        "my_reel", "--start", "0", "--end", "1", "--gate", "-20", "--trim"
    )


def test_extract_fades_must_fit_the_length_after_trim(folder, tmp_path):
    reference_with_burst(tmp_path)
    assert "half" in refused_extract(
        "burst", "--start", "0", "--end", "2.5",
        "--gate", "-30", "--trim", "--fade-in", "0.3",
    )  # fmt: skip


def test_extract_fades_and_normalises_and_saves_the_settings(folder, tmp_path):
    reference_with_sound(
        folder, tmp_path, "my_reel", tone="sine=f=440:r=48000:d=3,volume=0.2"
    )
    found = extract_cleaned(
        "even", "--fade-in", "0.2", "--fade-out", "0.2", "--normalise", end="2"
    )
    samples = decode(sounds.check("even"))
    assert abs(samples[:20]).max() < 0.02 and abs(samples[-20:]).max() < 0.02
    assert 20 * np.log10(abs(samples).max()) == pytest.approx(-1, abs=0.3)
    assert found["cleanup"] == {"fade_in": 0.2, "fade_out": 0.2, "normalise": True}
    saved = json.loads(sounds.check("even").with_suffix(".json").read_text())
    assert saved["cleanup"] == found["cleanup"]
    plain = extract_cleaned("plain", end="1")
    assert "cleanup" not in plain and "before" not in plain


def test_extract_refuses_settings_that_do_not_fit(folder, tmp_path):
    reference_with_sound(folder, tmp_path, "my_reel")
    words = ("my_reel", "--start", "0", "--end", "1")
    assert "high_cut" in refused_extract(
        *words, "--low-cut", "1500", "--high-cut", "1200"
    )
    assert "clean" in refused_extract(*words, "--clean", "50")
    assert "half" in refused_extract(*words, "--fade-in", "0.6")


def test_extract_refuses_what_it_can_not_cut(folder, tmp_path, monkeypatch):
    reference_with_sound(folder, tmp_path, "my_reel")
    reference_with_sound(folder, tmp_path, "quiet", sound=False)

    assert "has no sound" in refused_extract("quiet", "--start", "0", "--end", "1")
    assert "not inside" in refused_extract("my_reel", "--start", "0", "--end", "99")
    assert "not inside" in refused_extract("my_reel", "--start", "1", "--end", "1")
    monkeypatch.setattr(extract, "LONGEST_EXTRACT_SECONDS", 1)
    assert "longer than" in refused_extract("my_reel", "--start", "0", "--end", "2")
    assert "no reference" in refused_extract("nope", "--start", "0", "--end", "1")


def kept_song(tmp_path, monkeypatch, name, *, sound="sine=d=20", **rights):
    grid = [n / 2 for n in range(40)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (grid, grid[::4]))
    source = tmp_path / f"{name}.wav"
    ffmpeg("-f", "lavfi", "-i", sound, source)
    songs.keep(source, name, **rights)


def from_song(name, *, as_name="said", options=()):
    part = ("--start", "2", "--end", "14", "--name", as_name, *options)
    return pmag("sounds", "extract", name, "--from-song", *part)


def test_an_ai_cuts_a_long_part_of_a_kept_song_with_the_rights_of_the_song(
    folder, tmp_path, monkeypatch
):
    kept_song(tmp_path, monkeypatch, "memo", licence="own", credit="Me")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    found = from_song("memo")
    row = found["sound"]
    assert set(found) == {"sound"}
    assert (row["source"], row["song"], row["cleared"]) == ("extracted", "memo", None)
    assert (row["licence"], row["credit"], row["clip"]) == ("own", "Me", None)
    assert row["length"] == pytest.approx(12, abs=0.05)
    assert pmag("sounds", "list")["sounds"][0]["song"] == "memo"
    assert "reference only" not in CliRunner().invoke(app, ["sounds", "list"]).output
    assert library.sound_notes(["said"]) == ([], ["Me"])
    whole = ("--start", "0", "--end", "20", "--name", "all")
    asked = ("--role", "voice", "--fade-in", "0.5")
    found = pmag("sounds", "extract", "memo", "--from-song", *whole, *asked)
    assert set(found) == {"sound", "cleanup", "before"}
    assert (found["sound"]["role"], found["cleanup"]) == ("voice", {"fade_in": 0.5})
    assert found["sound"]["length"] == pytest.approx(20, abs=0.05)


def test_a_part_of_a_song_from_a_reference_is_cleared_only_by_the_owner(
    folder, tmp_path, monkeypatch
):
    kept_song(tmp_path, monkeypatch, "memo")
    cases = [
        ("reel", None, False),
        ("reel", False, False),
        ("reel", True, True),
        (None, False, False),
        (None, True, True),
    ]
    for number, (reference, owner_said, cleared) in enumerate(cases):
        rights = {"from_reference": reference, "cleared": owner_said}
        songs.edit_song(
            "memo", lambda record, new=rights: record.model_copy(update=new)
        )
        row = from_song("memo", as_name=f"said_{number}")["sound"]
        assert (row["cleared"], row["clip"]) == (cleared, reference), rights


def test_a_part_of_a_kept_song_starts_where_asked(folder, tmp_path, monkeypatch):
    silent_for_two_seconds = "aevalsrc='gte(t,2)*0.5*sin(2*PI*440*t)':d=20"
    kept_song(tmp_path, monkeypatch, "memo", sound=silent_for_two_seconds)
    from_song("memo")
    from_song("memo", as_name="cleaned", options=("--normalise",))
    for name in ("said", "cleaned"):
        assert np.abs(decode(library.sounds.check(name))[:1000]).max() > 0.1, name


def test_extract_refuses_what_is_not_in_a_kept_song(folder, tmp_path, monkeypatch):
    kept_song(tmp_path, monkeypatch, "memo")
    part = ("--from-song", "--start", "0")
    assert "not inside" in refused_extract("memo", *part, "--end", "20.02")
    assert "not allowed" in refused_extract("memo", *part, "--end", "1", "--role", "A!")
    assert "no song called" in refused_extract("nope", *part, "--end", "1")
    songs.edit_song("memo", lambda record: record.model_copy(update={"length": 700}))
    too_long = refused_extract("memo", *part, "--end", "600.5")
    assert "longer than 10 minutes" in too_long
    songs.songs.folder.rename(tmp_path / "elsewhere")
    songs.songs.folder.symlink_to(tmp_path / "elsewhere")
    assert "is a link" in refused_extract("memo", *part, "--end", "1")


def test_freesound_licences_given_as_addresses_are_read_and_an_unreadable_answer_is_a_note(
    folder, asked, monkeypatch
):
    with_key()
    address = "https://creativecommons.org/licenses/by/4.0/"
    zero = "http://creativecommons.org/publicdomain/zero/1.0/"
    nc = "https://creativecommons.org/licenses/by-nc/4.0/"
    monkeypatch.setitem(
        SEARCHES,
        "freesound",
        {
            "results": [
                freesound_item(1, address),
                freesound_item(2, zero),
                freesound_item(3, nc),
            ]
        },
    )
    monkeypatch.setitem(SEARCHES, "openverse", {"nothing": 1})
    found = pmag("sounds", "find", "whoosh", "--licence", "any")
    by = {row["id"]: row for row in found["sounds"]}
    assert set(by) == {"freesound:1", "freesound:2"}
    assert by["freesound:1"]["credit"].endswith(
        "bob, CC BY 4.0, https://freesound.org/s/1/"
    )
    assert by["freesound:2"]["licence"] == "cc0"
    assert "Openverse" in found["notes"][0] and "gave no answer" in found["notes"][0]


def test_a_credit_leaves_out_what_the_source_did_not_give(folder, asked, monkeypatch):
    bare = openverse_item(THIRD, "by", license_version=None, foreign_landing_url=None)
    monkeypatch.setitem(SEARCHES, "openverse", {"results": [bare]})
    [row] = pmag("sounds", "find", "x", "--licence", "any")["sounds"]
    assert row["credit"] == "Title 3 by Ann, CC BY"


def test_openverse_is_asked_for_no_more_than_twenty_and_freesound_for_all(
    folder, asked
):
    with_key()
    pmag("sounds", "find", "x", "--count", "30")
    assert "page_size=20" in asked[0] and "page_size=30" in asked[1]


def test_a_download_over_the_limit_is_refused_and_a_long_one_is_cut(
    folder, served, monkeypatch
):
    with monkeypatch.context() as patch:
        patch.setattr(online, "MOST_SOUND_BYTES", 10)
        shown = CliRunner().invoke(
            app, ["sounds", "get", f"openverse:{FIRST}", "--name", "big"]
        )
    assert shown.exit_code != 0 and "over" in shown.stderr and not sounds.names()
    monkeypatch.setattr(library, "LONGEST_SECONDS", 0.2)
    pmag("sounds", "get", f"openverse:{FIRST}", "--name", "long")
    [row] = pmag("sounds", "list")["sounds"]
    assert row["length"] == pytest.approx(0.2, abs=0.05)


def test_the_record_is_saved_before_the_sound_and_removed_if_the_sound_fails(folder):
    record = library.SoundRecord(cleared=False)
    seen = []

    def write(target):
        seen.append(target.with_suffix(".json").exists())
        raise OSError("disk full")

    with pytest.raises(OSError):
        library.store_sound("x", record, write)
    assert seen == [True]
    assert list(sounds.folder.glob("*")) == []
