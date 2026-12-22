import pytest
from helpers import ffmpeg, pmag, save_fake_cutouts
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.cutout_checks import check_of, require_good, set_check
from pocketmagpie.cutouts import Of, save_no_subject
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import UserError, open_folder


@pytest.fixture
def folder(tmp_path):
    trip = tmp_path / "Trip"
    trip.mkdir()
    ffmpeg("-f", "lavfi", "-i", "color=c=red:s=64x48:r=10:d=1", trip / "a.mp4")
    made = open_folder(trip)
    scan(made)
    make_proxies(made)
    return made


def saved(folder, good=None):
    return save_fake_cutouts(
        folder, "c001", 0, 0.5, Of.people, None, (48, 64), lambda _: None, good=good
    )


def refusal_of(folder, cutout):
    with pytest.raises(UserError) as refused:
        require_good(folder, cutout, "c001 0-0.5 s", "pmag cutouts c001", "go on")
    return str(refused.value)


def test_a_cut_out_nobody_checked_says_how_to_check_it(folder):
    cutout = saved(folder).stem
    shown = refusal_of(folder, cutout)
    assert "nobody has checked" in shown
    assert "pmag cutouts c001" in shown
    assert f"pmag check-cutout {cutout} good|bad --subject" in shown


def test_a_cut_out_judged_bad_is_refused_with_what_was_seen_and_the_repairs(folder):
    cutout = saved(folder).stem
    set_check(folder, cutout, False, "the person", "the left hand is missing")
    shown = refusal_of(folder, cutout)
    assert "was judged bad: the left hand is missing." in shown
    assert "--also" in shown
    assert "in the piece or in object-keys" in shown


def test_a_cut_out_judged_good_passes_and_a_later_verdict_replaces_it(folder):
    cutout = saved(folder).stem
    set_check(folder, cutout, False, "the person", "half")
    set_check(folder, cutout, True, "the person", "all of them")
    require_good(folder, cutout, "c001", "pmag cutouts c001", "go on")
    assert check_of(folder, cutout).seen == "all of them"


def test_the_command_saves_the_verdict_with_who_gave_it(folder, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    cutout = saved(folder).stem
    words = ["--subject", "the person", "--seen", "head to feet"]
    made = pmag("check-cutout", cutout, "good", *words)
    assert (made["id"], made["good"], made["actor"]) == (cutout, True, "claude")
    assert check_of(folder, cutout).subject == "the person"


@pytest.mark.parametrize("cutout", ["0" * 24, "../../brief", "nothing"])
def test_only_a_saved_cut_out_can_be_checked(folder, cutout):
    with pytest.raises(UserError, match="isn't a saved cut-out"):
        set_check(folder, cutout, True, "a", "b")


def test_a_range_with_no_subject_cannot_be_checked(folder):
    path = saved(folder)
    save_no_subject(path, "No clear subject.")
    with pytest.raises(UserError, match="isn't a saved cut-out"):
        set_check(folder, path.stem, True, "a", "b")


@pytest.mark.parametrize(
    ("subject", "seen", "says"),
    [
        ("", "b", "The subject has 1 to 500"),
        ("a", "x" * 501, "What is seen has 1 to 500"),
        ("a", "at 1.23456, 103.81234", "never says where"),
    ],
)
def test_the_words_of_a_verdict_are_checked_like_a_note(folder, subject, seen, says):
    cutout = saved(folder).stem
    with pytest.raises(UserError, match=says):
        set_check(folder, cutout, True, subject, seen)
    assert check_of(folder, cutout) is None


def test_the_verdict_is_good_or_bad(folder):
    cutout = saved(folder).stem
    words = ["--subject", "a", "--seen", "b"]
    result = CliRunner().invoke(app, ["check-cutout", cutout, "fine", *words])
    assert result.exit_code != 0
    assert check_of(folder, cutout) is None
