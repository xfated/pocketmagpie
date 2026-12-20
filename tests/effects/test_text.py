import subprocess
from pathlib import Path

import numpy as np
import pytest
from helpers import LAYER_LEVEL_STEP, LAYER_START_LEVEL
from playwright.sync_api import sync_playwright

from pocketmagpie import effects
from pocketmagpie.effects import text as text_effect
from pocketmagpie.layers import text as drawing
from pocketmagpie.state import UserError
from pocketmagpie.tools import find_tool

FPS = 30
WIDTH, HEIGHT = 64, 48
WORDS = {"words": "Hi", "font": "DejaVu Sans", "size": 0.1, "colour": "white"}
EFFECT_FRAMES = range(7, 24)
SHOTS = [(0, 15), (15, 18)]


def canvas(cache, start=7, end=24, shot=(0, 33)):
    first, frames = shot
    return effects.Canvas(
        WIDTH, HEIGHT, FPS, start / FPS, end / FPS, cache, first, frames, "text"
    )


def make(on, **settings):
    return effects.EFFECTS["text"].make(
        on, **effects.check("text", {**WORDS, **settings})
    )


def levels(filter_text, shot):
    first, frames = shot
    source = f"color=black:s={WIDTH}x{HEIGHT}:r={FPS}:d={frames / FPS:.6f}"
    chain = f"format=gbrp,setpts=PTS+{first}/{FPS}/TB,{filter_text}"
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", source]
    command += ["-vf", chain, "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(frames, -1).mean(axis=1)


def test_the_page_has_only_the_settings_as_data_and_the_size_of_the_layer(drawn):
    words = '</script><b>&"q" __WIDTH__\u2028 é'
    settings = effects.check("text", {**WORDS, "words": words})
    html = drawing.page(settings, 360, 640, 30, 45)
    assert "://" not in html and "//" not in html.replace("</", "")
    assert html.count("<script") == 2 and html.count("</script>") == 2
    assert "\u2028" not in html and "<b>" not in html
    start = html.index('type="application/json">') + len('type="application/json">')
    assert drawing.json.loads(html[start : html.index("</script>", start)]) == settings
    assert 'src: local("DejaVu Sans");' in html
    assert 'data-duration="1.500000" data-width="360" data-height="640"' in html
    assert 'data-fps="30.000000"' in html
    assert "LAST = 1.466667" in html


def test_text_is_laid_over_exactly_the_frames_of_its_effect_across_a_cut(
    tmp_path, drawn
):
    for shot in SHOTS:
        shot_levels = levels(make(canvas(tmp_path, shot=shot)), shot)
        first, frames = shot
        for n, level in zip(range(first, first + frames), shot_levels, strict=True):
            shown = LAYER_START_LEVEL + LAYER_LEVEL_STEP * (n - EFFECT_FRAMES.start)
            assert level == pytest.approx(shown if n in EFFECT_FRAMES else 0, abs=3)
    assert drawn == [(WIDTH, HEIGHT, len(EFFECT_FRAMES))]


def test_a_layer_is_drawn_again_only_when_its_settings_change_not_its_time(
    tmp_path, drawn
):
    make(canvas(tmp_path))
    make(canvas(tmp_path))
    make(canvas(tmp_path, start=8, end=25))
    assert len(drawn) == 1
    make(canvas(tmp_path), words="Bye")
    make(canvas(tmp_path, start=7, end=25))
    assert len(drawn) == 3


def test_an_effect_that_is_not_over_the_shot_draws_nothing(tmp_path, drawn):
    assert make(canvas(tmp_path, shot=(30, 3))) == "null"
    assert drawn == []


def test_text_too_long_for_its_effect_is_refused_with_the_seconds(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=10)
    with pytest.raises(UserError, match=r"3 pieces need 0\.60 s.*has 0\.30 s"):
        make(on, words="a b c", piece="word", gap=0.2, in_time=0.2)
    assert drawn == []
    make(on, in_time=0.3)
    make(on, gap=0.2, in_time=0.2)
    with pytest.raises(UserError, match="need 0.40 s"):
        make(on, in_time=0.1, out_time=0.3)
    with pytest.raises(UserError, match="need 0.34 s"):
        make(on, in_time=0.34)
    with pytest.raises(UserError, match=r"2 pieces need"):
        make(on, words="a\nb", piece="line", gap=0.2, in_time=0.2)
    with pytest.raises(UserError, match=r"3 pieces need"):
        make(on, words="ab \u00e9", piece="letter", gap=0.2)


@pytest.fixture(scope="module")
def chrome():
    with (
        sync_playwright() as playwright,
        playwright.chromium.launch(channel="chrome", args=["--disable-gpu"]) as browser,
    ):
        yield browser


def opened(chrome, drawn, **settings):
    return keyed_page(chrome, **settings)


def seek(page, time):
    page.evaluate(
        "(time) => window.dispatchEvent(new CustomEvent('hf-seek', {detail: {time}}))",
        time,
    )


def opacities(page):
    return page.eval_on_selector_all(
        ".word", "(boxes) => boxes.map((b) => +getComputedStyle(b).opacity)"
    )


LAST_FRAME = 59 / 30


@pytest.mark.parametrize("fade", [True, False])
def test_words_arrive_one_after_another_and_the_last_is_gone_at_the_end(
    chrome, drawn, fade
):
    page = opened(
        chrome,
        drawn,
        words="one two",
        piece="word",
        gap=0.5,
        in_time=0.2,
        out_time=0.2,
        fade=fade,
    )
    seek(page, 0.3)
    first, second = opacities(page)
    assert first == 1 and second == 0
    seek(page, 0.8)
    assert opacities(page) == [1, 1]
    seek(page, 1.4)
    first, second = opacities(page)
    assert (0 < first < 1 if fade else first == 1) and second == 1
    seek(page, LAST_FRAME)
    assert opacities(page) == pytest.approx([0, 0])
    page.close()


def test_a_piece_shows_on_the_frame_where_it_starts_despite_rounding(chrome, drawn):
    page = opened(chrome, drawn, words="a b c d", piece="word", gap=0.1)
    seek(page, 9 / 30)
    assert opacities(page) == [1, 1, 1, 1]
    seek(page, 8 / 30)
    assert opacities(page) == [1, 1, 1, 0]
    page.close()


def letter_tops(page):
    return page.eval_on_selector_all(
        ".letter", "(all) => all.map((a) => a.getBoundingClientRect().top)"
    )


def test_a_curve_puts_the_outer_letters_lower_than_the_middle_one(chrome, drawn):
    arch = opened(chrome, drawn, words="ABCDE", curve=120)
    first, _, middle, _, last = letter_tops(arch)
    assert first > middle + 10 and last > middle + 10
    valley = opened(chrome, drawn, words="ABCDE", curve=-120)
    first, _, middle, _, last = letter_tops(valley)
    assert first < middle - 10 and last < middle - 10


def first_frames(page, frames, shown):
    found = {}
    for frame in frames:
        seek(page, frame / 30)
        for n, opacity in enumerate(opacities(page)):
            if (opacity > 0) == shown:
                found.setdefault(n, frame)
    return sorted(found, key=found.get)


def arrivals_and_leavings(page):
    arrived = first_frames(page, range(60), shown=True)
    left = first_frames(page, range(30, 60), shown=False)
    return arrived, left


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("forward", [0, 1, 2, 3]),
        ("backward", [3, 2, 1, 0]),
        ("middle", [1, 2, 0, 3]),
        ("edges", [0, 3, 1, 2]),
    ],
)
def test_pieces_arrive_and_leave_in_their_order(chrome, drawn, order, expected):
    page = opened(
        chrome, drawn, words="a b c d", piece="word", gap=0.1, out_time=0.1, order=order
    )
    assert arrivals_and_leavings(page) == (expected, expected)
    page.close()


def test_a_random_order_is_the_same_for_a_seed(chrome, drawn):
    settings = {"words": "a b c d e f", "piece": "word", "gap": 0.1, "order": "random"}
    orders = []
    for seed in (3, 3, 4):
        page = opened(chrome, drawn, **settings, seed=seed)
        orders.append(first_frames(page, range(30), shown=True))
        page.close()
    assert orders[0] == orders[1] == [2, 3, 5, 1, 0, 4]
    assert orders[2] != orders[0]


START = 7 / FPS


def keyed_page(chrome, frames=60, **settings):
    checked = dict(
        effects.EFFECTS["text"].settings.model_validate(
            {**WORDS, "size": 0.2, **settings}
        )
    )
    on = effects.Canvas(
        360, 640, FPS, START, START + frames / FPS, Path(), 0, 7 + frames, "text"
    )
    page = chrome.new_page(viewport={"width": 360, "height": 640})
    page.set_content(
        drawing.page(text_effect.layer_settings(checked, on), 360, 640, FPS, frames)
    )
    return page


def box_of(page):
    return page.eval_on_selector(
        "#text",
        "(box) => { const r = box.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }",
    )


def colour_of_text(page):
    return page.eval_on_selector("#text", "(box) => getComputedStyle(box).color")


def test_a_hold_colour_key_turns_the_letters_red_on_its_frame(chrome, drawn):
    keys = [
        {"at": START, "value": "white"},
        {"at": START + 10 / FPS, "value": "#ff0000", "ease": "hold"},
    ]
    page = keyed_page(chrome, colour=keys)
    seek(page, 9 / FPS)
    assert colour_of_text(page) == "rgb(255, 255, 255)"
    seek(page, 10 / FPS)
    assert colour_of_text(page) == "rgb(255, 0, 0)"
    page.close()


def test_keyed_x_and_y_move_the_text_between_the_keys_at_reel_times(chrome, drawn):
    last = START + 1
    page = keyed_page(
        chrome,
        x=[{"at": START, "value": 0.2}, {"at": last, "value": 0.8}],
        y=[{"at": START, "value": 0.2}, {"at": last, "value": 0.8}],
    )
    seek(page, 0)
    left, top, right, bottom = box_of(page)
    assert (left + right) / 2 == pytest.approx(0.2 * 360, abs=1)
    assert (top + bottom) / 2 == pytest.approx(0.2 * 640, abs=1)
    seek(page, 1)
    left, top, right, bottom = box_of(page)
    assert (left + right) / 2 == pytest.approx(0.8 * 360, abs=1)
    assert (top + bottom) / 2 == pytest.approx(0.8 * 640, abs=1)
    page.close()


def arriving(chrome, ease):
    page = keyed_page(chrome, piece="word", in_time=0.3, out_time=0.2, ease=ease)
    found = []
    for frame in range(12):
        seek(page, frame / FPS)
        found.append(opacities(page))
    page.close()
    return found


def test_cubic_out_arrives_the_same_as_the_old_power2(chrome, drawn):
    assert arriving(chrome, "cubic-out") == arriving(chrome, "power2")


def test_linear_arrives_differently_from_the_old_power2(chrome, drawn):
    assert arriving(chrome, "linear") != arriving(chrome, "power2")


def test_an_old_power1_ease_still_validates_and_arrives_differently(chrome, drawn):
    assert effects.check("text", {**WORDS, "ease": "power1"})["ease"] == "power1"
    assert arriving(chrome, "power1") != arriving(chrome, "power2")


def test_a_curve_ease_passes_the_time_check_and_arrives_differently(chrome, drawn):
    curve = [0.1, 0.8, 0.2, 1.0]
    kept = effects.check("text", {**WORDS, "ease": curve}, within=(1.0, 3.0, 30))
    assert kept["ease"] == curve
    assert arriving(chrome, curve) != arriving(chrome, "cubic-out")
