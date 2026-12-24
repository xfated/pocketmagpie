from functools import partial
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import stand_in_words
from looks import joined
from looks import shot as whole_shot

from pocketmagpie import render, text_engine, transitions
from pocketmagpie.layers import text
from pocketmagpie.state import UserError
from pocketmagpie.transitions import Then

FRAMES = 24
SIZE = (90, 160)
SHAPES = [SIZE, (160, 90), (120, 120)]
BEFORE, NEXT = "testsrc2=rate=30", "color=c=#2040c0"
SETTINGS = {
    "name": "The Post",
    "headline": ["Over the hill"],
    "stories": [{"title": "A run", "text": "Spring came to the coast."}],
    "crumple": 0,
    "turn": 0,
}
shot = partial(whole_shot, frames=FRAMES)


@pytest.fixture(autouse=True)
def pages(monkeypatch):
    found = []
    stand_in_words(monkeypatch)
    draw = text._render

    def noted(work, fps, engine):
        found.append((work / "index.html").read_text())
        draw(work, fps, engine)

    monkeypatch.setattr(text, "_render", noted)
    monkeypatch.setattr(text.font_set, "file_of", lambda name: None)
    monkeypatch.setattr(text, "installed_font", lambda name: (name, name))
    return found


def made(cache, before=BEFORE, after=NEXT, frame=SIZE, **settings):
    return joined(
        cache,
        "front_page",
        before,
        after,
        frame=frame,
        frames=FRAMES,
        **SETTINGS | settings,
    )


def near(frame, colour, by=12):
    wanted = [int(colour[at : at + 2], 16) for at in (1, 3, 5)]
    return (np.abs(frame - wanted) <= by).all(axis=-1)


@pytest.mark.parametrize("frame", SHAPES)
def test_it_starts_on_the_shot_before_and_ends_on_the_next(tmp_path, frame):
    frames = made(tmp_path, frame=frame)
    assert len(frames) == FRAMES
    assert (frames[0] == shot(tmp_path, BEFORE, frame)[0]).all()
    assert (frames[-1] == shot(tmp_path, NEXT, frame)[-1]).all()


@pytest.mark.parametrize("frame", SHAPES)
def test_the_whole_page_is_seen_in_the_middle(tmp_path, frame):
    middle = made(tmp_path, frame=frame, table="#ff0000")[FRAMES // 2]
    table = near(middle, "#ff0000", by=40)
    assert table[0, 0] and table[0, -1] and table[-1, 0] and table[-1, -1]
    assert near(middle, "#e9e2d2").mean() > 0.2


def test_both_shots_play_on_in_their_photos(tmp_path):
    dark = "color=c=black"
    still = made(tmp_path, dark, dark, hold=0.5)
    brightening = "color=c=black,geq=lum='min(60+10*N,235)':cb=128:cr=128"
    first = made(tmp_path, brightening, dark, hold=0.5)
    second = made(tmp_path, dark, brightening, hold=0.5)
    middle = [FRAMES // 2 - 3, FRAMES // 2 + 3]
    for moving in (first, second):
        changed = np.abs(moving[middle] - still[middle]).max(axis=-1) > 20
        assert changed.mean(axis=(1, 2)).min() > 0.02
        assert np.abs(moving[middle[1]] - moving[middle[0]]).max() > 20


def test_the_words_cannot_change_the_page(tmp_path, pages):
    made(tmp_path, name='</script><script>alert("x")</script> & __TILT__')
    [page] = pages
    assert page.count("</script>") == 2
    assert "\\u003c/script\\u003e\\u003cscript\\u003e" in page
    assert "__TILT__" in page


@pytest.mark.parametrize("name", ["name", "headline", "stories"])
def test_missing_words_are_refused_with_a_fix(name):
    given = {key: value for key, value in SETTINGS.items() if key != name}
    with pytest.raises(ValueError, match=f"needs {name}. Fix: "):
        transitions.check("front_page", given)


def test_a_name_of_only_spaces_is_refused():
    with pytest.raises(ValueError, match="name"):
        transitions.check("front_page", SETTINGS | {"name": "  "})


def test_the_limits_of_the_lists_are_limits_on_items():
    fields = transitions.find("front_page").settings.model_json_schema()["properties"]
    assert fields["headline"]["maxItems"] == 2
    assert fields["stories"]["maxItems"] == 4


def test_a_new_page_is_drawn_only_when_the_words_change(tmp_path, pages):
    made(tmp_path)
    made(tmp_path, turn=5)
    assert len(pages) == 1
    made(tmp_path, name="Another")
    assert len(pages) == 2


def test_a_font_that_is_not_here_is_refused(monkeypatch):
    def missing(name):
        raise UserError(f"{name!r} is not an installed font. Fix: pmag fonts")

    monkeypatch.setattr(text, "installed_font", missing)
    with pytest.raises(ValueError, match="Fix: pmag fonts"):
        transitions.check("front_page", SETTINGS)


def test_without_the_text_engine_it_says_what_the_text_effect_says(monkeypatch):
    def missing():
        raise UserError("Drawing text needs launcher, which is missing.")

    monkeypatch.setattr(text_engine, "tools", missing)
    then = Then(transition="front_page", length=1, settings=SETTINGS)
    cut = SimpleNamespace(
        clips=[SimpleNamespace(then=then, making_of=None)], effects=[]
    )
    with pytest.raises(UserError, match="Drawing text needs launcher"):
        render._require_render_tools(cut)
