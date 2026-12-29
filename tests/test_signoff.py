import json

import cv2
import numpy as np
import pytest
from helpers import build_two_shots, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import signoff
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.presets import (
    FORMATS_NEWER_THAN_SAVED_DRAFTS,
    CardBackground,
    CardLook,
    presets,
)
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render, render_inputs
from pocketmagpie.state import FolderSettings, config, fingerprint, open_folder
from pocketmagpie.tools import run_tool

SMALL = {
    "draft": {"long_edge": 320},
    "formats": {"reels_vertical": {"long_edge": 320, "max_upscale": 2}},
}
WIDTH, HEIGHT = 180, 320
FPS = 30
CARD_SECONDS = 1.5


@pytest.fixture(scope="module")
def renders(shared_template):
    def build(made):
        make_trip(made, 192)
        folder = open_folder(made)
        FolderSettings(presets=SMALL).save(folder.state / "folder.json")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            build_two_shots(folder, patch)
            _keep(folder, "plain")
            pmag("signoff", "--end-card", "--seconds", CARD_SECONDS)
            _keep(folder, "card")

    return shared_template("signoff", build)


def _keep(folder, name):
    [made] = render(folder, final=False).files
    (folder.root / f"{name}.path").write_text(made)


def _video(folder, name):
    return (folder / f"{name}.path").read_text()


def _frames(path):
    raw = run_tool(
        "ffmpeg", "-i", path, "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", timeout=60
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3).astype(np.int16)


def _sound(path):
    raw = run_tool(
        "ffmpeg", "-i", path, "-vn", "-ac", "1", "-ar", "8000", "-f", "f32le"
    )
    return np.frombuffer(raw, np.float32)


def _film(width, height, light=0):
    across = np.linspace(0, 1, width)[None, :].repeat(height, 0)
    down = np.linspace(0, 1, height)[:, None].repeat(width, 1)
    picture = np.dstack([across, down, 1 - across]) * (255 - light) + light
    return picture.astype(np.uint8)


def test_it_is_off_and_adds_nothing(renders):
    folder = open_folder(renders)
    pmag("signoff", "--no-end-card")
    inputs = render_inputs(folder, load_revision(folder))
    without = presets(folder).model_dump(
        exclude={
            "proxy": True,
            "graded_copy": True,
            "signoff": True,
            "magpie": True,
            "formats": FORMATS_NEWER_THAN_SAVED_DRAFTS,
        }
    )
    assert "signoff" not in inputs
    assert inputs["presets"] == fingerprint(without)


def test_the_end_card_follows_an_unchanged_edit(renders):
    plain, card = (_frames(_video(renders, name)) for name in ["plain", "card"])
    added = round(CARD_SECONDS * FPS)
    assert len(card) == len(plain) + added
    assert np.array_equal(card[: len(plain)], plain)
    assert np.abs(card[len(plain)] - plain[-1]).mean() < 4
    drawn = signoff.MagpieCard(plain[-1].astype(np.uint8), CardBackground.BLACK)
    assert np.abs(card[-1] - drawn.frame(CARD_SECONDS)).mean() < 3
    for corner in [card[-1][:8, :8], card[-1][-8:, -8:]]:
        assert np.abs(corner - drawn.paper).max() < 6


def test_the_sound_is_the_same_and_then_silent(renders):
    plain, card = (_sound(_video(renders, name)) for name in ["plain", "card"])
    compared = len(plain) - 800
    assert np.abs(card[:compared] - plain[:compared]).max() < 0.02
    assert len(card) - len(plain) == pytest.approx(CARD_SECONDS * 8000, abs=1000)
    assert np.abs(card[len(plain) + 800 :]).max() < 0.001


@pytest.mark.parametrize("size", [(216, 384), (384, 216), (270, 270)])
def test_the_card_starts_as_the_whole_last_frame_and_ends_as_the_bird(size):
    film = _film(*size)
    frames = [
        np.frombuffer(each, np.uint8).reshape(film.shape).astype(np.int16)
        for each in signoff.card_frames(
            film, FPS, 54, CardLook.MAGPIE, CardBackground.AUTO
        )
    ]
    assert len(frames) == 54
    assert np.abs(frames[0] - film).mean() < 1
    settled = frames[-1]
    assert np.array_equal(settled[0, 0], signoff.WARM_WHITE)
    assert np.array_equal(settled[-1, -1], signoff.WARM_WHITE)
    coloured = np.ptp(settled, axis=2) > 40
    assert coloured.mean() > 0.0015
    assert (np.abs(settled - signoff.DARK_INK).max(axis=2) < 10).sum() > 20


@pytest.mark.parametrize(
    ("light", "background", "paper", "ink"),
    [
        (225, CardBackground.AUTO, signoff.BLACK_PAPER, signoff.WARM_WHITE),
        (225, CardBackground.WHITE, signoff.WARM_WHITE, signoff.DARK_INK),
        (0, CardBackground.BLACK, signoff.BLACK_PAPER, signoff.WARM_WHITE),
    ],
)
def test_the_background_is_as_chosen_and_auto_keeps_a_light_film_visible(
    light, background, paper, ink
):
    film = _film(216, 384, light=light)
    settled = signoff.MagpieCard(film, background).frame(2)
    assert np.array_equal(settled[0, 0], paper)
    assert (np.abs(settled.astype(int) - ink).max(axis=2) < 10).any()


def _checks(width, height, colours, side=1):
    squares = np.random.default_rng(1).integers(
        0, len(colours), (height // side, width // side)
    )
    return np.array(colours, np.uint8)[squares].repeat(side, 0).repeat(side, 1)


def _wcag_contrast(colours, other):
    def light(rgb):
        encoded = np.asarray(rgb) / 255
        low, high = encoded / 12.92, ((encoded + 0.055) / 1.055) ** 2.4
        return np.where(encoded <= 0.04045, low, high) @ (0.2126, 0.7152, 0.0722)

    lighter = np.maximum(light(colours), light(other))
    darker = np.minimum(light(colours), light(other))
    return (lighter + 0.05) / (darker + 0.05)


@pytest.mark.parametrize("background", [CardBackground.BLACK, CardBackground.WHITE])
@pytest.mark.parametrize(
    "colours",
    [
        [(0, 0, 0)],
        [(255, 255, 255)],
        [(200, 30, 40), (20, 60, 190), (240, 220, 30), (10, 120, 60)],
    ],
    ids=["black", "white", "colourful"],
)
def test_the_bird_melts_into_colours_that_stand_out(colours, background):
    card = signoff.MagpieCard(_checks(540, 960, colours, side=20), background)
    patch, sharp = card._film_in_bird(1)
    inside = patch.mask == 255
    settled = patch.of(card.frame(card.settled_at))
    assert _wcag_contrast(settled[inside], card.paper).min() >= 4.4
    neighbours = inside[:, 1:] & inside[:, :-1]
    steps = np.abs(np.diff(settled.astype(int), axis=1)).max(axis=2)
    assert steps[neighbours].max() < 12
    if len(colours) > 1:
        assert np.abs(np.diff(sharp.astype(int), axis=1)).max() > 40


def test_fine_detail_does_not_shimmer_while_the_film_shrinks():
    black_and_white = _checks(1080, 1920, [(0, 0, 0), (255, 255, 255)])
    card = signoff.MagpieCard(black_and_white, CardBackground.BLACK)
    _, film = card._film_in_bird(1)
    assert np.abs(film.astype(int) - 127).mean() < 40


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080), (1080, 1080)])
def test_the_settled_lockup_is_small_and_comes_within_the_shortest_card(size):
    card = signoff.MagpieCard(_film(*size), CardBackground.BLACK)
    drawn = np.abs(card.frame(card.settled_at).astype(int) - card.paper).max(axis=2)
    columns = np.flatnonzero((drawn > 20).any(axis=0))
    assert columns[-1] - columns[0] < 0.35 * size[0]
    assert card.settled_at <= 1.2


@pytest.mark.parametrize("size", [(216, 384), (384, 216), (270, 270)])
def test_the_soft_card_starts_as_the_last_frame_and_ends_dark_with_white_words(size):
    film = _film(*size, light=100)
    frames = [
        np.frombuffer(each, np.uint8).reshape(film.shape).astype(np.int16)
        for each in signoff.card_frames(
            film, FPS, 54, CardLook.SOFT, CardBackground.AUTO
        )
    ]
    assert len(frames) == 54
    assert np.array_equal(frames[0], film)
    settled = frames[-1]
    assert settled[0, 0].max() < 140
    white = (settled > 245).all(axis=2)
    card = signoff.SoftCard(film)
    bird_ends, name_starts = (
        int(card.name_base - above * card.unit) for above in [130, 50]
    )
    assert white[:bird_ends].mean() > 0.001
    assert white[name_starts:].mean() > 0.0005
    rows = np.flatnonzero(white.any(axis=1))
    middle = (rows[0] + rows[-1]) / 2 / film.shape[0]
    assert middle == pytest.approx(signoff.LOCKUP_MIDDLE_OF_HEIGHT, abs=0.04)


def test_the_soft_bird_is_drawn_from_tail_to_beak():
    card = signoff.SoftCard(_film(1080, 1920))
    early, whole = (card._bird_drawn_from_tail(drawn) for drawn in [0.4, 1])
    columns = np.flatnonzero(whole.mask.any(axis=0))
    tail, beak = columns[: len(columns) // 5], columns[-len(columns) // 5 :]
    assert early.mask[:, tail].sum() > 0.9 * whole.mask[:, tail].sum()
    assert early.mask[:, beak].sum() < 0.1 * whole.mask[:, beak].sum()


def test_the_bird_is_drawn_with_the_white_patch_on_its_wing():
    card = signoff.MagpieCard(_film(1080, 1920), CardBackground.AUTO)
    body, patch, _belly = card._bird(1)
    x, y = patch.mean(0).astype(int)
    assert np.array_equal(card.frame(2)[y, x], card.paper)
    assert (
        cv2.pointPolygonTest(body.astype(np.float32), (float(x), float(y)), False) > 0
    )


def _signoff(*args):
    result = CliRunner().invoke(app, ["signoff", *args, "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def test_the_command_sets_this_video_or_every_video(tmp_path):
    open_folder(tmp_path)
    assert _signoff()["signoff"] == {
        "end_card": False,
        "seconds": 1.8,
        "look": "magpie",
        "background": "black",
    }
    assert _signoff("--end-card", "--every-video", "--dry-run")["signoff"]["end_card"]
    assert config().presets == {}
    _signoff("--end-card", "--every-video")
    assert config().presets == {"signoff": {"end_card": True}}
    assert _signoff()["signoff"]["end_card"]
    assert not _signoff("--no-end-card")["signoff"]["end_card"]
    answer = _signoff("--end-card", "--every-video")
    assert not answer["signoff"]["end_card"]
    assert answer["folder_overrides"] == ["end_card"]


def test_a_wrong_value_is_refused_and_saves_nothing(tmp_path):
    open_folder(tmp_path)
    for seconds, every in [("9", []), ("1", ["--every-video"])]:
        result = CliRunner().invoke(app, ["signoff", "--seconds", seconds, *every])
        assert result.exit_code == 1
        assert "signoff.seconds" in result.stderr
    assert config().presets == {}


@pytest.mark.parametrize("answer", ["--end-card", "--no-end-card"])
@pytest.mark.parametrize("where", [[], ["--every-video"]])
def test_either_answer_counts_as_asked(tmp_path, answer, where):
    open_folder(tmp_path)
    assert not _signoff()["answered"]
    assert not _signoff(answer, *where, "--dry-run")["answered"]
    assert not _signoff("--look", "soft", "--seconds", "2", *where)["answered"]
    assert "Not asked yet" in CliRunner().invoke(app, ["signoff"]).stdout
    assert _signoff(answer, *where)["answered"]
    assert "Not asked yet" not in CliRunner().invoke(app, ["signoff"]).stdout


def test_the_look_and_background_are_saved_for_the_video(tmp_path):
    open_folder(tmp_path)
    used = _signoff("--look", "soft", "--background", "black")["signoff"]
    assert (used["look"], used["background"]) == ("soft", "black")
    assert _signoff()["signoff"] == used
