import re

import numpy as np
import pytest
from contracts import checks
from contracts.checks import EDGE, run_effect
from helpers import PRORES_4444, ffmpeg

from pocketmagpie import effects, mattes
from pocketmagpie.layers import text as drawing
from pocketmagpie.state import UserError
from pocketmagpie.transitions.base import Window

LOVE = {"words": "LOVE", "font": "DejaVu Sans", "size": 0.3}
HALF = EDGE // 2


def test_a_text_matte_is_checked_for_its_font_and_refuses_pacing(monkeypatch):
    def installed(name):
        if name == "Nope":
            raise UserError(f"{name!r} is not an installed font. Fix: pmag fonts")
        return name, name

    monkeypatch.setattr(drawing, "installed_font", installed)
    assert mattes.check("text", {**LOVE, "margin": 0.05})["words"] == "LOVE"
    with pytest.raises(ValueError, match="not an installed font"):
        mattes.check("text", {**LOVE, "font": "Nope"})
    for pace in [{"way": "close"}, {"from": 0.2}, {"to": 0.5}, {"ease": "cubic-in"}]:
        with pytest.raises(ValueError, match="fixed shape.*pace"):
            mattes.check("text", {**LOVE, **pace})


def test_the_text_matte_draws_white_words_with_the_margin_as_outline_and_reads_the_alpha(
    library, monkeypatch
):
    pages = []
    real = drawing.page
    monkeypatch.setattr(
        drawing, "page", lambda *given: pages.append(given[0]) or real(*given)
    )
    found = mattes.find("text")
    on = Window(EDGE, EDGE, 30, 5, library)
    settings = dict(found.settings.model_validate({**LOVE, "margin": 0.1}))
    graph = found.make(on, **settings)
    assert re.fullmatch(
        r"movie=.*text-[0-9a-f]{24}\.mov,alphaextract,format=gray,.*", graph
    )
    [page] = pages
    assert page["colour"] == "white" and page["outline"] == 0.1
    assert page["outline_colour"] == "white" and page["words"] == "LOVE"
    assert (page["in_time"], page["out_time"], page["gap"], page["shadow"]) == (
        0,
        0,
        0,
        0,
    )


def only_the_left_half_is_drawn(monkeypatch):
    def draw(work, fps, engine):
        page = (work / "index.html").read_text()
        frames = round(
            float(re.search(r'data-duration="([\d.]+)"', page)[1]) * float(fps)
        )
        look = f"color=c=white:s={EDGE}x{EDGE}:r={fps},format=yuva444p"
        look += f",geq=lum=255:cb=128:cr=128:a='if(lt(X,{HALF}),255,0)'"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            look,
            "-frames:v",
            frames,
            *PRORES_4444,
            work / "layer.mov",
        )

    monkeypatch.setattr(drawing, "_render", draw)


def test_an_inverted_text_matte_keeps_the_effect_off_the_words(library, monkeypatch):
    only_the_left_half_is_drawn(monkeypatch)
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
    only_the_left_half_is_drawn(monkeypatch)
    found = mattes.find("text")
    graph = found.make(
        Window(EDGE, EDGE, 30, 5, library), **dict(found.settings.model_validate(LOVE))
    )
    frames = checks.decode(["-filter_complex", graph])[..., 0]
    assert (frames == frames[0]).all()
    assert (frames[0][:, :HALF] == 255).all() and (frames[0][:, HALF:] == 0).all()
