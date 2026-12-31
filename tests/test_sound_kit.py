import hashlib
import io
import tarfile

import pytest
from helpers import fails, ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie import cli
from pocketmagpie.cli import app
from pocketmagpie.machines import NeedsApproval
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
    fits = SOUND._replace(fits=["calm scenes"], avoid=[])
    avoided = fits._replace(avoid=["calm scenes with a voice"])
    assert kit.search("calm", [avoided, fits]) == [fits]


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
    assert rank("speech")["recommended"] == []


def test_a_peak_is_never_taken_off_the_moment_twice():
    assert not [each.id for each in kit.index().sounds if "−" in each.place]


def ask(sound, name):
    return CliRunner().invoke(app, ["sounds", "get", sound.identifier, "--name", name])


@pytest.fixture
def approved(downloads, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    refused = ask(SOUND, "end_card")
    assert refused.exit_code == 4 and "whole kit" in refused.stderr
    assert not downloads
    request = refused.stderr.split("pmag approve ")[1].split()[0]
    monkeypatch.delenv("PMAG_ACTOR")
    assert CliRunner().invoke(app, ["approve", request]).exit_code == 0
    monkeypatch.setenv("PMAG_ACTOR", "claude")


def test_claude_needs_a_yes_only_for_the_download(approved, downloads):
    assert ask(SOUND, "end_card").exit_code == 0
    assert ask(OTHER, "label").exit_code == 0
    assert len(downloads) == 1


def test_a_yes_taken_back_during_the_download_keeps_no_kit(approved, monkeypatch):
    def taken_back(folder, request):
        raise NeedsApproval("The user took back the request")

    monkeypatch.setattr(cli, "mark_used", taken_back)
    assert ask(SOUND, "end_card").exit_code == 4
    assert not kit.is_downloaded() and not sounds.names()


def test_claude_can_not_download_when_the_kept_kit_goes_away(downloads, monkeypatch):
    get(SOUND, "end_card")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr(online, "needs_download", lambda identifier: False)
    kit.forget_archive()
    refused = ask(OTHER, "label")
    assert refused.exit_code == 1 and "run this again" in refused.stderr
    assert len(downloads) == 1


def test_a_pair_is_found_by_todays_name_an_earlier_one_or_other_letters():
    asked = ["Tide", "slide OVER", "Blend"]
    found = pmag("sounds", "pair", *asked)["sounds"]
    assert list(found) == ["Rising liquid", "Slide over", "Blend"]
    assert found["Rising liquid"] and found["Slide over"]
    assert found["Blend"] == {}
    said = CliRunner().invoke(app, ["sounds", "pair", *asked]).stdout
    [(name, why), *_] = found["Slide over"].items()
    assert f"    sound {name}: {why}" in said
    assert "Blend: no natural sound" in said


def test_an_unknown_effect_has_no_pair_and_says_so():
    said = fails("sounds", "pair", "Wobble")
    assert "There is no effect called Wobble. Fix: use a name" in said
