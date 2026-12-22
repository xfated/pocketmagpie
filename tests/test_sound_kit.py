import hashlib
import io
import tarfile

import pytest
from helpers import ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.recommend import rank
from pocketmagpie.sound import kit, online
from pocketmagpie.sound.library import facts_of, sounds
from pocketmagpie.state import open_folder

SOUND = kit.by_identifier("kit:sting-bright-long")
OTHER = kit.by_identifier("kit:pop-small-in")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


@pytest.fixture
def downloads(tmp_path, monkeypatch, folder):
    tone = tmp_path / "tone.flac"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=1.5", tone)
    archive = tmp_path / "kit.tgz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tone, SOUND.member)
        tar.add(tone, OTHER.member)
    body = archive.read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(kit, "ARCHIVE", kit.ARCHIVE._replace(sha256=digest))
    asked = []

    def answer(url):
        asked.append(url)
        return io.BytesIO(body)

    monkeypatch.setattr(online, "_open", answer)
    return asked


def get(sound, name):
    return pmag("sounds", "get", sound.identifier, "--name", name)


def test_the_groups_say_what_the_picture_must_show():
    groups = pmag("sounds", "kit")["groups"]
    assert {each["group"] for each in groups} == {
        each.group for each in kit.index().sounds
    }
    assert all(each["needs"] for each in groups)


def test_a_search_finds_sounds_by_what_they_are_for():
    found = pmag("sounds", "kit", "whip pan", "--count", "2")
    assert found["sounds"][0]["id"] == "kit:whoosh-fast-hard"
    assert len(found["sounds"]) == 2 < found["matches"]


def test_a_sound_to_avoid_for_the_words_ranks_below_one_that_fits():
    calm = kit.search("calm", kit.index().sounds)
    assert calm and all("calm" not in " ".join(each.avoid).lower() for each in calm[:3])


def test_a_group_lists_only_its_sounds():
    rows = pmag("sounds", "kit", "--group", "pops")["sounds"]
    assert len(rows) == 9 and {row["group"] for row in rows} == {"pops"}


def test_find_lists_kit_sounds_before_the_online_ones(folder, monkeypatch):
    def offline(url):
        raise OSError("offline")

    monkeypatch.setattr(online, "_open", offline)
    [first] = pmag("sounds", "find", "light shutter", "--count", "1")["sounds"]
    assert first["id"] == "kit:mechanical-shutter-light" and first["avoid"]


def test_an_unknown_group_names_the_groups():
    failed = CliRunner().invoke(app, ["sounds", "kit", "--group", "bangs"])
    assert failed.exit_code == 1 and "whooshes" in failed.stderr


def test_get_downloads_the_kit_once(downloads):
    get(SOUND, "end_card")
    get(OTHER, "label")
    assert downloads == [kit.ARCHIVE.address]
    assert sorted(sounds.names()) == ["end_card", "label"]


def test_a_kept_kit_that_is_damaged_is_downloaded_again(downloads):
    get(SOUND, "end_card")
    kit.archive_path().write_bytes(b"damaged")
    get(OTHER, "label")
    assert len(downloads) == 2


def test_a_download_with_a_wrong_checksum_keeps_nothing(downloads, monkeypatch):
    monkeypatch.setattr(kit, "ARCHIVE", kit.ARCHIVE._replace(sha256="0" * 64))
    failed = CliRunner().invoke(
        app, ["sounds", "get", SOUND.identifier, "--name", "end_card"]
    )
    assert failed.exit_code == 1 and "checksum" in failed.stderr
    assert not kit.archive_path().exists() and not sounds.names()


def test_a_kit_sound_keeps_its_peak_and_can_be_recommended(downloads):
    get(SOUND, "end_card")
    [row] = pmag("sounds", "list")["sounds"]
    assert (row["licence"], row["credit"], row["cleared"]) == ("cc0", None, True)
    assert row["peak"] == facts_of(sounds.check("end_card")).peak == SOUND.peak
    assert rank("sparkling logo")["recommended"][0]["name"] == "end_card"


def test_claude_needs_a_yes_only_for_the_download(downloads, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    command = ["sounds", "get", SOUND.identifier, "--name", "end_card"]
    refused = CliRunner().invoke(app, command)
    assert refused.exit_code == 4 and "whole kit" in refused.stderr
    assert not downloads
    monkeypatch.delenv("PMAG_ACTOR")
    get(SOUND, "end_card")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    get(OTHER, "label")
    assert len(downloads) == 1
