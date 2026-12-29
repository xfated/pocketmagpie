import re

import numpy as np
import pytest
from contracts import checks
from contracts.checks import EDGE, rgb_frames, run_effect
from helpers import stand_in_words

from pocketmagpie import effects, mattes
from pocketmagpie.layers import grown_text
from pocketmagpie.layers import text as drawing
from pocketmagpie.state import UserError
from pocketmagpie.transitions.base import Pace, Window

LOVE = {"words": "LOVE", "font": "DejaVu Sans", "size": 0.3}
HALF = EDGE // 2
LEFT_HALF = (0, 0, 0.5, 1)


def test_a_text_matte_refuses_a_font_that_is_not_installed(monkeypatch):
    def installed(name):
        if name == "Nope":
            raise UserError(f"{name!r} is not an installed font. Fix: pmag fonts")
        return name, name

    monkeypatch.setattr(drawing, "installed_font", installed)
    assert mattes.check("text", {**LOVE, "margin": 0.05})["words"] == "LOVE"
    with pytest.raises(ValueError, match="not an installed font"):
        mattes.check("text", {**LOVE, "font": "Nope"})


@pytest.mark.parametrize(
    "pace", [{"way": "close"}, {"from": 0.2}, {"to": 0.5}, {"ease": "cubic-in"}]
)
def test_a_text_matte_refuses_pacing_because_it_is_a_fixed_shape(drawn, pace):
    with pytest.raises(ValueError, match="Only grow gives the text matte a pace.*pace"):
        mattes.check("text", {**LOVE, **pace})


def test_a_text_matte_that_grows_takes_the_pace_and_saves_grow_only_when_on(drawn):
    assert "grow" not in mattes.check("text", {**LOVE, "grow": False})
    saved = mattes.check("text", {**LOVE, "grow": True, "way": "close", "to": 0.5})
    assert (saved["grow"], saved["way"], saved["to"]) == (True, "close", 0.5)


DIGITS = {"through": "digits", "count": 2, "each": 0.07, "land": 0.14}
ROLLING = {"words": "2026", "piece": "letter", "roll": DIGITS}
ONE_BY_ONE = {"words": "GO GO", "piece": "word", "gap": 0.2}


@pytest.mark.parametrize(
    ("setting", "says"),
    [
        (
            {
                "grow": True,
                **ROLLING,
                "gap": 0.1,
                "times": [0.1],
                "order": "random",
                "delay": 0.1,
                "motion_blur": 0.5,
            },
            "grow can't be used with gap, times, order, delay, motion_blur, roll. Fix:",
        ),
        ({**ROLLING, "piece": "word"}, "needs piece letter"),
        ({**ROLLING, "times": [0.1]}, "rolls 4 pieces and times has 1"),
        ({**ONE_BY_ONE, "times": [0.1, 0.2]}, "times replaces gap"),
    ],
)
def test_text_matte_settings_that_do_not_go_together_are_refused(drawn, setting, says):
    with pytest.raises(ValueError, match=says):
        mattes.check("text", {**LOVE, **setting})


def test_a_text_matte_saves_the_settings_of_arriving_pieces_only_when_used(drawn):
    still = mattes.check("text", {**LOVE, "piece": "all", "gap": 0, "seed": 0})
    assert set(still) == {
        *LOVE,
        "x",
        "y",
        "angle",
        "spacing",
        "wrap",
        "align",
        "margin",
    }
    assert set(mattes.check("text", {**LOVE, **ONE_BY_ONE})) == {*still, "piece", "gap"}
    assert mattes.check("text", {**LOVE, **ROLLING})["roll"]["through"] == "digits"


def pages_drawn(monkeypatch, library, **settings):
    pages = []
    real = drawing.page
    monkeypatch.setattr(
        drawing, "page", lambda *given: pages.append(given) or real(*given)
    )
    tool = mattes.find("text")
    on = Window(EDGE, EDGE, 30, 30, library)
    tool.make(on, **dict(tool.settings.model_validate({**LOVE, **settings})))
    return pages


def test_a_rolling_text_matte_hands_its_settings_and_values_to_the_page(
    library, monkeypatch
):
    arriving = {"gap": 0.1, "delay": 0.1, "motion_blur": 0.5, "order": "backward"}
    [first, second] = [
        pages_drawn(monkeypatch, library, **ROLLING, **arriving, seed=seed)[0]
        for seed in (1, 2)
    ]
    page, frames = first[0], first[-1]
    assert {name: page[name] for name in arriving} == arriving
    assert (page["rolling"], frames) == ([0, 1, 2, 3], 30)
    assert [len(values) for values in page["values"]] == [2, 2, 2, 2]
    assert page["values"] != second[0]["values"]
    with pytest.raises(UserError, match=r"need 1\.21 s"):
        pages_drawn(monkeypatch, library, **ROLLING, gap=0.31)


ONE_LETTER = (0.2, 0.15, 0.25, 0.6)
A_NARROW_LETTER = (0.3, 0.2, 0.02, 0.6)


def matte_of(library, size=(EDGE, EDGE), frames=11, **settings):
    tool = mattes.find("text")
    on = Window(*size, 30, frames, library)
    graph = tool.make(on, **dict(tool.settings.model_validate({**LOVE, **settings})))
    return rgb_frames(["-filter_complex", graph], *size)[..., 0].astype(int)


@pytest.mark.parametrize("size", [(EDGE, EDGE), (36, 64), (64, 36)])
def test_grown_words_start_as_still_words_and_end_white_all_over(
    size, library, monkeypatch
):
    stand_in_words(monkeypatch, ONE_LETTER)
    grown = matte_of(library, size, grow=True)
    assert len(grown) == 11
    assert np.abs(grown[0] - matte_of(library, size)[0]).mean() < 4
    share = (grown > 127).mean(axis=(1, 2))
    assert (np.diff(share) >= 0).all() and share[0] < 0.2
    assert share[5] == pytest.approx(0.5, abs=0.05)
    assert (grown[-1] == 255).all()


def test_the_first_grown_frame_has_soft_edges(library, monkeypatch):
    stand_in_words(monkeypatch, ONE_LETTER)
    left_edge = matte_of(library, grow=True)[0][EDGE // 2, int(0.2 * EDGE)]
    covered = 1 - 0.2 * EDGE % 1
    assert left_edge == pytest.approx(255 * covered, abs=20)


def test_letters_that_already_cover_the_frame_stay_white(library, monkeypatch):
    stand_in_words(monkeypatch, (0, 0, 1, 1))
    assert (matte_of(library, grow=True) >= 250).all()


def test_grown_words_that_close_run_the_opening_backwards(library, monkeypatch):
    stand_in_words(monkeypatch, ONE_LETTER)
    opening = matte_of(library, grow=True, ease="cubic-in")
    closing = matte_of(library, grow=True, ease="cubic-in", way="close")
    assert np.array_equal(closing, opening[::-1])


def test_a_drawn_ease_opens_all_the_way():
    pace = Pace(ease=[0.25, 0.1, 0.25, 1])
    assert grown_text.opened_share(pace, 10, 11) >= grown_text.FULLY_OPEN


def test_grown_words_stop_part_way(library, monkeypatch):
    stand_in_words(monkeypatch, ONE_LETTER)
    whole = matte_of(library, grow=True)
    half = matte_of(library, grow=True, to=0.5)
    assert np.array_equal(half[-1], whole[5])


def test_the_edge_of_a_grown_letter_stays_sharp_when_enlarged(library, monkeypatch):
    stand_in_words(monkeypatch, A_NARROW_LETTER)
    late = matte_of(library, (512, 512), grow=True, to=0.9)[-1]
    assert 0.1 < (late > 127).mean() < 0.9
    assert ((late > 10) & (late < 245)).mean() < 0.006


@pytest.mark.parametrize("letters", [[], [(0.5, 0.2, 0.001, 0.6)]])
def test_words_that_no_letter_can_fill_the_frame_with_are_refused(
    letters, library, monkeypatch
):
    stand_in_words(monkeypatch, *letters)
    with pytest.raises(UserError, match="Fix: use a thicker font or a larger size"):
        matte_of(library, grow=True)


def test_the_text_matte_draws_white_words_with_the_margin_as_outline(
    library, monkeypatch
):
    pages = []
    real = drawing.page
    monkeypatch.setattr(
        drawing, "page", lambda *given: pages.append(given[0]) or real(*given)
    )
    found = mattes.find("text")
    on = Window(EDGE, EDGE, 30, 5, library)
    found.make(on, **dict(found.settings.model_validate({**LOVE, "margin": 0.1})))
    [page] = pages
    assert (page["colour"], page["outline"], page["outline_colour"]) == (
        "white",
        0.1,
        "white",
    )


def test_the_text_matte_reads_the_alpha_of_the_drawn_layer(library):
    found = mattes.find("text")
    on = Window(EDGE, EDGE, 30, 5, library)
    graph = found.make(on, **dict(found.settings.model_validate(LOVE)))
    assert re.fullmatch(
        r"movie=.*text-[0-9a-f]{24}\.mov,alphaextract,format=gray,.*", graph
    )


def test_an_inverted_text_matte_keeps_the_effect_off_the_words(library, monkeypatch):
    stand_in_words(monkeypatch, LEFT_HALF)
    on = checks.effect_canvas(library)
    tool = effects.EFFECTS["flat"]
    settings = tool.settings.model_validate(
        {
            "colour": "white",
            "opacity": 1,
            "mask": {"matte": "text", "settings": LOVE, "invert": True},
        }
    )
    frames = run_effect(tool.make(on, **dict(settings)))
    before = run_effect("null")
    last = effects.covered_frames(on)[-1]
    assert np.abs(frames[last][:, :HALF] - before[last][:, :HALF]).max() <= 3
    assert (frames[last][:, HALF:] > 250).all()


def test_a_text_matte_is_the_same_shape_on_every_frame(library, monkeypatch):
    stand_in_words(monkeypatch, LEFT_HALF)
    found = mattes.find("text")
    graph = found.make(
        Window(EDGE, EDGE, 30, 5, library), **dict(found.settings.model_validate(LOVE))
    )
    frames = checks.decode(["-filter_complex", graph])[..., 0]
    assert (frames == frames[0]).all()
    assert (frames[0][:, :HALF] == 255).all() and (frames[0][:, HALF:] == 0).all()


class Laid(Exception):
    pass


def test_grown_words_can_be_laid_out_letter_by_letter(library, monkeypatch):
    def laid(settings, *_):
        raise Laid(settings["piece"])

    monkeypatch.setattr(drawing, "page", laid)
    with pytest.raises(Laid, match="letter"):
        pages_drawn(monkeypatch, library, grow=True, piece="letter")
    assert mattes.check("text", {**LOVE, "grow": True, "piece": "letter"})["grow"]


@pytest.mark.parametrize(
    "setting",
    [
        {"plate": "black"},
        {"fill": False},
        {"number": 1},
        {"reveal_in": "up"},
        {"spacing": [{"at": 0, "value": 0}]},
    ],
)
def test_a_text_matte_takes_none_of_the_moving_text_settings(drawn, setting):
    with pytest.raises(ValueError):
        mattes.check("text", {**LOVE, **setting})
