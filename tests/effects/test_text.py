import re
import subprocess
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import LAYER_LEVEL_STEP, LAYER_START_LEVEL
from playwright.sync_api import sync_playwright

from pocketmagpie import effects, rolling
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


def test_the_page_has_only_the_settings_as_data_with_the_words_escaped(drawn):
    words = '</script><b>&"q" __WIDTH__\u2028 \u00e9'
    settings = effects.check("text", {**WORDS, "words": words})
    html = drawing.page(settings, 360, 640, 30, 45)
    assert "://" not in html and "//" not in html.replace("</", "")
    assert html.count("<script") == 2 and html.count("</script>") == 2
    assert "\u2028" not in html and "<b>" not in html
    assert page_data(html)["words"] == words


def test_the_page_has_the_size_and_time_of_the_layer(drawn):
    html = drawing.page(effects.check("text", WORDS), 360, 640, 30, 45)
    assert 'data-duration="1.500000" data-width="360" data-height="640"' in html
    assert 'data-fps="30.000000"' in html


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


def test_the_time_check_counts_the_roll_of_the_rolling_pieces_only(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=31)
    digits = {"through": "digits", "each": 0.1}
    prices = {"words": "$20", "piece": "letter", "roll": digits}
    with pytest.raises(UserError, match=r"2 pieces need 1\.60 s.*delay, roll"):
        make(on, **prices, gap=0.5)
    with pytest.raises(UserError, match=r"need 1\.10 s"):
        make(on, **prices)
    make(on, words="$20", piece="letter", roll={**digits, "count": 5})
    swap = {"through": ["Hello"], "start": "first", "land": 1}
    make(on, roll=swap)
    with pytest.raises(UserError, match=r"need 1\.20 s"):
        make(on, roll={**swap, "start": "empty", "each": 0.2, "rest": 0.5})
    with pytest.raises(UserError, match=r"need 1\.30 s"):
        make(on, roll={**swap, "through": ["a", "b"], "each": 0.2, "rest": 0.5})
    assert len(drawn) == 2


def test_a_value_that_would_flicker_past_is_refused(tmp_path, drawn):
    on = effects.Canvas(WIDTH, HEIGHT, 24, 0, 3, tmp_path, 0, 100, "text")
    fast = {"through": ["a", "b"], "rest": 0.6, "each": 0.1}
    with pytest.raises(UserError, match=r"flicker.*each at least 0\.16 s"):
        make(on, roll={**fast, "each": 0.15})
    make(on, roll={**fast, "each": 0.16})
    with pytest.raises(UserError, match=r"flicker.*each at least 0\.32 s"):
        make(on, roll={**fast, "each": 0.16}, motion_fps=12)
    make(on, roll={**fast, "through": ["a"], "start": "first"})


@pytest.fixture(scope="module")
def chrome():
    # 1024 is the least that HyperFrames gives Chrome on a Mac with 8 GB.
    args = ["--disable-gpu", "--force-gpu-mem-available-mb=1024"]
    with (
        sync_playwright() as playwright,
        playwright.chromium.launch(channel="chrome", args=args) as browser,
    ):
        yield browser


START = 7 / FPS


def opened(chrome, frames=60, **settings):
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


def page_data(html):
    start = html.index('type="application/json">') + len('type="application/json">')
    return drawing.json.loads(html[start : html.index("</script>", start)])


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
    page = opened(chrome, words="a b c d", piece="word", gap=0.1)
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
    arch = opened(chrome, words="ABCDE", curve=120)
    first, _, middle, _, last = letter_tops(arch)
    assert first > middle + 10 and last > middle + 10
    valley = opened(chrome, words="ABCDE", curve=-120)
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
        chrome, words="a b c d", piece="word", gap=0.1, out_time=0.1, order=order
    )
    assert arrivals_and_leavings(page) == (expected, expected)
    page.close()


def test_a_random_order_is_the_same_for_a_seed(chrome, drawn):
    settings = {"words": "a b c d e f", "piece": "word", "gap": 0.1, "order": "random"}
    orders = []
    for seed in (3, 3, 4):
        page = opened(chrome, **settings, seed=seed)
        orders.append(first_frames(page, range(30), shown=True))
        page.close()
    assert orders[0] == orders[1] == [2, 3, 5, 1, 0, 4]
    assert orders[2] != orders[0]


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
    page = opened(chrome, colour=keys)
    seek(page, 9 / FPS)
    assert colour_of_text(page) == "rgb(255, 255, 255)"
    seek(page, 10 / FPS)
    assert colour_of_text(page) == "rgb(255, 0, 0)"
    page.close()


def test_keyed_x_and_y_move_the_text_between_the_keys_at_reel_times(chrome, drawn):
    last = START + 1
    page = opened(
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
    page = opened(chrome, piece="word", in_time=0.3, out_time=0.2, ease=ease)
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


def displayed(page):
    return page.eval_on_selector_all(
        ".word", "(boxes) => boxes.map((b) => getComputedStyle(b).display !== 'none')"
    )


def test_pieces_with_times_arrive_on_their_frames_whatever_the_gap_would_be(
    chrome, drawn
):
    page = opened(chrome, words="a b c", piece="word", times=[0.1, 0.5, 1.2])
    for frame, expected in [(2, [0, 0, 0]), (3, [1, 0, 0]), (14, [1, 0, 0])]:
        seek(page, frame / FPS)
        assert opacities(page) == expected
    for frame, expected in [(15, [1, 1, 0]), (35, [1, 1, 0]), (36, [1, 1, 1])]:
        seek(page, frame / FPS)
        assert opacities(page) == expected
    page.close()


def test_pieces_with_times_leave_together_at_the_end(chrome, drawn):
    page = opened(chrome, words="a b", piece="word", times=[0, 0.5], out_time=0.3)
    seek(page, 1.8)
    first, second = opacities(page)
    assert 0 < first < 1 and first == second
    page.close()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"times": [0, 1]}, r"3 pieces.*2 times"),
        ({"times": [0, 1, 1]}, "increasing"),
        ({"times": [0, 1, 2], "gap": 0.1}, "gap"),
        ({"times": [0, 1, 2], "order": "backward"}, "order"),
    ],
)
def test_times_that_do_not_fit_the_pieces_are_refused(tmp_path, drawn, change, message):
    with pytest.raises(UserError, match=message):
        make(canvas(tmp_path, start=0, end=100), words="a b c", piece="word", **change)
    assert drawn == []


def test_a_saved_edit_with_clashing_times_is_refused_when_drawn(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=100)
    settings = effects.check("text", {**WORDS, "times": [0]}) | {"gap": 0.1}
    with pytest.raises(UserError, match="times replaces gap"):
        effects.EFFECTS["text"].make(on, **settings)
    assert drawn == []


def test_with_times_the_time_check_counts_to_the_last_time(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=30)
    words = {"words": "a b", "piece": "word", "in_time": 0.2, "out_time": 0.2}
    make(on, times=[0, 0.5], **words)
    with pytest.raises(UserError, match=r"need 1\.10 s.*has 0\.97 s"):
        make(on, times=[0, 0.7], **words)


def centres_of_displayed(page, selector):
    return page.eval_on_selector_all(
        selector,
        "(all) => all.filter((a) => getComputedStyle(a).display !== 'none')"
        ".map((a) => { const r = a.getBoundingClientRect(); return [(r.left + r.right) / 2, (r.top + r.bottom) / 2]; })",
    )


def test_only_the_piece_whose_turn_it_is_shows(chrome, drawn):
    page = opened(
        chrome, words="a bb ccc", piece="word", times=[0, 0.5, 1], one_at_a_time=True
    )
    for time, shown in [(0.2, [1, 0, 0]), (0.7, [0, 1, 0]), (LAST_FRAME, [0, 0, 1])]:
        seek(page, time)
        assert displayed(page) == [bool(n) for n in shown]
    page.close()


def test_the_piece_shown_alone_is_centred_on_x(chrome, drawn):
    page = opened(
        chrome, words="a bb ccc", piece="word", times=[0, 0.5, 1], one_at_a_time=True
    )
    for time in [0.2, 0.7, LAST_FRAME]:
        seek(page, time)
        [(across, _)] = centres_of_displayed(page, ".word")
        assert across == pytest.approx(180, abs=1)
    page.close()


def test_one_at_a_time_in_gap_order_swaps_on_each_gap(chrome, drawn):
    page = opened(
        chrome,
        words="a b c",
        piece="word",
        gap=0.5,
        order="backward",
        one_at_a_time=True,
    )
    for time, shown in [(0.2, [0, 0, 1]), (0.7, [0, 1, 0]), (1.2, [1, 0, 0])]:
        seek(page, time)
        assert displayed(page) == [bool(n) for n in shown]
    page.close()


def test_a_whole_line_that_is_not_shown_takes_no_height(chrome, drawn):
    page = opened(
        chrome, words="a\nb", piece="line", times=[0, 0.5], one_at_a_time=True
    )
    seek(page, 0.2)
    first = box_of(page)
    seek(page, 0.7)
    second = box_of(page)
    assert first[3] - first[1] == pytest.approx(second[3] - second[1], abs=1)
    assert (first[1] + first[3]) / 2 == pytest.approx(320, abs=1)
    page.close()


@pytest.mark.parametrize("words", ["AB CD", "AB\nCD"])
def test_each_letter_shown_alone_is_centred_across_words_and_lines(
    chrome, drawn, words
):
    page = opened(chrome, words=words, piece="letter", gap=0.1, one_at_a_time=True)
    for frame in [1, 4, 7, 10]:
        seek(page, frame / FPS)
        [centre] = centres_of_displayed(page, ".inner")
        assert centre == pytest.approx([180, 320], abs=2)
    page.close()


def test_one_at_a_time_needs_each_step_to_fit_arriving_and_leaving(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=100)
    words = {"words": "a b c", "piece": "word", "one_at_a_time": True}
    make(on, gap=0.4, in_time=0.2, out_time=0.2, **words)
    with pytest.raises(UserError, match=r"step from arrival 1 to 2 is 0\.30 s"):
        make(on, gap=0.3, in_time=0.2, out_time=0.2, **words)
    with pytest.raises(UserError, match=r"step from arrival 2 to 3 is 0\.20 s"):
        make(on, times=[0, 1, 1.2], in_time=0.2, out_time=0.2, **words)


@pytest.mark.parametrize("step", [{}, {"gap": 0.01}])
def test_one_at_a_time_refuses_steps_under_one_frame(tmp_path, drawn, step):
    with pytest.raises(UserError, match="one frame"):
        make(canvas(tmp_path), words="a b", piece="word", one_at_a_time=True, **step)


def test_one_at_a_time_has_nothing_to_swap_in_a_single_piece(tmp_path, drawn):
    with pytest.raises(UserError, match="piece"):
        make(canvas(tmp_path), one_at_a_time=True)


def test_times_with_letters_are_accepted_and_the_letters_arrive_on_their_times(
    chrome, drawn
):
    page = opened(
        chrome, words="a \U0001f44d\U0001f3fd", piece="letter", times=[0.1, 0.5]
    )
    shown = "(all) => all.map((a) => +getComputedStyle(a).opacity)"
    seek(page, 0.3)
    assert page.eval_on_selector_all(".inner", shown) == [1, 0]
    seek(page, 0.8)
    assert page.eval_on_selector_all(".inner", shown) == [1, 1]
    page.close()


def test_one_at_a_time_shows_letters_that_share_the_last_time_together(chrome, drawn):
    page = opened(
        chrome,
        words="\u0905\u094d\u0915",
        piece="letter",
        times=[0.1],
        one_at_a_time=True,
    )
    seek(page, 0.5)
    shown = "(all) => all.map((a) => +getComputedStyle(a).opacity)"
    assert page.eval_on_selector_all(".inner", shown) == [1, 1]
    page.close()


def test_times_with_letters_must_match_the_letters_counted_like_the_page(
    tmp_path, drawn
):
    with pytest.raises(UserError, match="2 pieces.*3 times"):
        make(
            canvas(tmp_path),
            words="a \U0001f44d\U0001f3fd",
            piece="letter",
            times=[0, 0.1, 0.2],
        )


def font_of(page):
    return page.eval_on_selector("#text", "(box) => getComputedStyle(box).fontFamily")


def test_the_page_has_one_font_face_for_each_font(drawn):
    settings = effects.check("text", {**WORDS, "fonts": ["B", "C"]})
    html = drawing.page(settings, 8, 8, 30, 3)
    assert html.count("@font-face") == 3
    assert 'font-family: "pmag-text-2"; src: local("C");' in html


def test_a_font_name_is_escaped_in_its_font_face(monkeypatch, drawn):
    monkeypatch.setattr(drawing, "installed_font", lambda name: ('A"</style>', "A1"))
    settings = effects.check("text", {**WORDS, "font": "A"})
    html = drawing.page(settings, 8, 8, 30, 3)
    assert html.count("</style>") == 1
    assert 'src: local("A\\22 \\3c /style\\3e "), local("A1");' in html


@pytest.fixture
def font_swap_page(chrome, drawn):
    page = opened(
        chrome,
        words="WWWWW",
        size=0.08,
        curve=120,
        font="DejaVu Sans",
        fonts=["DejaVu Serif", "DejaVu Sans Mono"],
        font_every=0.1,
    )
    yield page
    page.close()


def test_the_font_swaps_through_the_list_every_font_every(font_swap_page):
    found = []
    for frame in [0, 2, 3, 5, 6, 8, 9]:
        seek(font_swap_page, frame / FPS)
        found.append(font_of(font_swap_page))
    assert found[0] == found[1] != found[2] == found[3] != found[4] == found[5]
    assert found[5] != found[6] and found[6] == found[0]


def test_a_swapped_font_is_drawn_not_a_fallback(font_swap_page):
    widths = []
    for frame in [0, 6]:
        seek(font_swap_page, frame / FPS)
        left, _, right, _ = box_of(font_swap_page)
        widths.append(right - left)
    assert widths[0] > widths[1] + 10


def test_a_curve_is_placed_again_when_the_font_swaps(font_swap_page):
    seek(font_swap_page, 0)
    before = letter_tops(font_swap_page)
    seek(font_swap_page, 6 / FPS)
    after = letter_tops(font_swap_page)
    assert before != after and after[0] > after[2] + 10


def decoded(page):
    return cv2.imdecode(
        np.frombuffer(page.screenshot(omit_background=True), np.uint8),
        cv2.IMREAD_UNCHANGED,
    )


def solid_colour_at(picture, column):
    rows = picture[:, column, 3] > 250
    return picture[rows, column, :3].mean(axis=0)


def test_a_gradient_fill_runs_from_the_top_colour_to_the_bottom_colour(chrome, drawn):
    page = opened(
        chrome,
        words="HI",
        font="DejaVu Sans",
        size=0.3,
        colour="#ff0000",
        colour_to="#0000ff",
    )
    seek(page, 0)
    left, top, right, bottom = (int(n) for n in box_of(page))
    picture = decoded(page)
    stem = picture[top:bottom, (left + right) // 2 - 12 : (left + right) // 2 + 12]
    rows = np.flatnonzero(stem[..., 3].max(axis=1) > 250)
    high, low = (stem[row, stem[row, :, 3] > 250].mean(axis=0) for row in rows[[3, -4]])
    assert high[2] - high[0] > low[2] - low[0] + 60
    page.close()


def test_a_short_line_gets_the_whole_gradient_across_its_own_width(chrome, drawn):
    page = opened(
        chrome,
        words="HHH\nH",
        font="DejaVu Sans",
        size=0.2,
        piece="line",
        colour="#ff0000",
        colour_to="#0000ff",
        gradient_angle=90,
    )
    seek(page, 0)
    _, top, _, bottom = (int(n) for n in box_of(page))
    lower = decoded(page)[(top + bottom) // 2 + 5 : bottom]
    columns = np.flatnonzero(lower[..., 3].max(axis=0) > 250)
    near_left = solid_colour_at(lower, columns[0] + 3)
    near_right = solid_colour_at(lower, columns[-1] - 3)
    assert near_right[0] - near_left[0] > 150
    page.close()


def test_a_gradient_with_a_shadow_draws_the_shadow_under_the_letters(chrome, drawn):
    page = opened(
        chrome,
        words="I",
        font="DejaVu Sans",
        size=0.5,
        colour="#ff0000",
        colour_to="#ff0000",
        shadow=1,
        shadow_colour="#00ff00",
        shadow_y=0.05,
        shadow_blur=0,
    )
    seek(page, 0)
    left, top, right, bottom = (int(n) for n in box_of(page))
    picture = decoded(page)
    _blue, green, red, alpha = picture.reshape(-1, 4).T
    assert ((green > 200) & (red < 60) & (alpha > 200)).any()
    _blue, green, red, _ = picture[(top + bottom) // 2, (left + right) // 2]
    assert red > 200 and green < 60
    page.close()


def test_the_last_letter_leaves_last_with_a_skin_toned_emoji(chrome, drawn):
    page = opened(
        chrome, words="OK \U0001f44d\U0001f3fd", piece="letter", gap=0.1, out_time=0.1
    )
    shown = "(all) => all.map((a) => +getComputedStyle(a).opacity)"
    seek(page, 1)
    assert page.eval_on_selector_all(".inner", shown) == [1, 1, 1]
    seek(page, LAST_FRAME - 0.1)
    assert page.eval_on_selector_all(".inner", shown)[-1] == 1
    page.close()


def test_a_step_that_rounds_to_no_frame_on_the_page_is_refused(tmp_path, drawn):
    on = effects.Canvas(WIDTH, HEIGHT, 25, 0, 4, tmp_path, 0, 100, "text")
    with pytest.raises(UserError, match="one frame"):
        make(
            on,
            words="a b c",
            piece="word",
            times=[0.1, 0.13, 1.0],
            one_at_a_time=True,
        )


@pytest.mark.parametrize(
    ("words", "piece", "selector"),
    [
        ("a\ufeffb", "word", ".word"),
        ("a\x85b", "word", ".word"),
    ],
)
def test_python_and_the_page_count_pieces_alike_around_invisible_characters(
    chrome, drawn, words, piece, selector
):
    checked = effects.check("text", {**WORDS, "words": words, "piece": piece})
    page = opened(chrome, words=words, piece=piece)
    assert page.eval_on_selector_all(selector, "(all) => all.length") == (
        text_effect.pieces_of(checked["words"], piece)
    )
    page.close()


# Counted in Chrome 158 (Unicode 15.1 grapheme breaks): what its Intl.Segmenter gives
# for the page's letters of each text.
# Python's regex and Chrome disagree on a virama followed by a letter that is not
# its conjunct partner: "\u0905\u094d\u0915" is 1 letter in Python and 2 in Chrome 158.
CHROME_LETTER_COUNTS = [
    ("\U0001f468\u200d\U0001f469\u200d\U0001f467 hi", 3),
    ("\U0001f44d\U0001f3fd", 1),
    ("\U0001f1f8\U0001f1ec\U0001f1ef\U0001f1f5", 2),
    ("\u0915\u093f\u0924\u093e\u092c \u0928\u092e\u0938\u094d\u0924\u0947", 6),
    ("\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35 \u0e19\u0e49\u0e33", 5),
    ("\u1100\u1161\u11a8", 1),
    ("\u0301a", 2),
    ("\u06dd\u0661\u0662", 2),
    ("x \u06dd", 2),
    ("\u06dd", 1),
    ("a\u200bb", 2),
    ("\u05e9\u05dc\u05d5\u05dd!\u200f", 5),
]


@pytest.mark.parametrize(("words", "letters"), CHROME_LETTER_COUNTS)
def test_python_counts_letters_as_the_page_does(chrome, drawn, words, letters):
    page = opened(chrome, words=words, piece="letter")
    on_the_page = page.eval_on_selector_all(".inner", "(all) => all.length")
    page.close()
    assert on_the_page == letters
    assert text_effect.pieces_of(words, "letter") == letters


def test_a_lone_arabic_sign_keeps_its_width_in_letter_mode(chrome, drawn):
    widths = []
    for piece in ["all", "letter"]:
        page = opened(chrome, words="x \u06dd", piece=piece, font="DejaVu Sans")
        widths.append(
            page.eval_on_selector("#text", "(box) => box.getBoundingClientRect().width")
        )
        page.close()
    assert widths[1] == pytest.approx(widths[0], abs=1)


def lefts(page, selector):
    return page.eval_on_selector_all(
        selector, "(all) => all.map((a) => a.getBoundingClientRect().left)"
    )


@pytest.mark.parametrize(
    ("piece", "curve"), [("letter", 0), ("letter", 90), ("all", 90), ("word", 90)]
)
def test_hebrew_letters_run_from_right_to_left(chrome, drawn, piece, curve):
    page = opened(chrome, words="\u05e9\u05dc\u05d5\u05dd", piece=piece, curve=curve)
    first, *_, last = lefts(page, ".inner")
    page.close()
    assert first > last


@pytest.mark.parametrize("piece", ["all", "word", "letter"])
def test_a_hebrew_line_starts_with_its_first_word_on_the_right(chrome, drawn, piece):
    page = opened(
        chrome,
        words="\u05e9\u05dc\u05d5\u05dd \u05e2\u05d5\u05dc\u05dd",
        piece=piece,
        size=0.05,
    )
    first, second = lefts(page, ".word")
    page.close()
    assert first > second


@pytest.mark.parametrize("words", ["\u200b", "\ufeff \u200f"])
def test_words_with_nothing_to_show_are_refused(drawn, words):
    with pytest.raises(ValueError, match="invisible"):
        effects.check("text", {**WORDS, "words": words})


@pytest.mark.parametrize(
    "words", ["\u06dd\u0661\u0662", "\u05e9\u05dc\u05d5\u05dd!\u200f"]
)
def test_format_characters_are_kept_in_the_words(drawn, words):
    assert effects.check("text", {**WORDS, "words": words})["words"] == words


def shadow_row(chrome, **settings):
    page = opened(
        chrome,
        words="I",
        font="DejaVu Sans",
        size=0.3,
        colour="#ff0000",
        shadow=1,
        shadow_colour="#00ff00",
        shadow_y=0.1,
        shadow_blur=0.03,
        **settings,
    )
    seek(page, 0)
    _, _, _, bottom = (int(n) for n in box_of(page))
    row = decoded(page)[bottom + 4].astype(int)
    page.close()
    return row


def test_a_gradient_shadow_blurs_as_wide_as_the_plain_shadow(chrome, drawn):
    plain = shadow_row(chrome)
    gradient = shadow_row(chrome, colour_to="#ff0000")
    assert np.abs(plain - gradient).max() <= 12


@pytest.mark.parametrize(
    ("words", "piece"), [("a\n\nb", "word"), ("ab\n", "letter"), ("\na\nb", "word")]
)
def test_a_piece_shown_alone_is_centred_down_despite_rows_with_no_piece(
    chrome, drawn, words, piece
):
    page = opened(chrome, words=words, piece=piece, gap=0.2, one_at_a_time=True)
    for frame in [1, 8]:
        seek(page, frame / FPS)
        [(_, down)] = centres_of_displayed(
            page, ".word" if piece == "word" else ".inner"
        )
        assert down == pytest.approx(320, abs=2)
    page.close()


def words_left_to_right(page):
    return page.eval_on_selector_all(
        ".word",
        "(all) => all.map((w) => [w.textContent, w.getBoundingClientRect().left])"
        ".sort((a, b) => a[1] - b[1]).map((a) => a[0])",
    )


HEBREW_HELLO = "\u05e9\u05dc\u05d5\u05dd"
HEBREW_WORLD = "\u05e2\u05d5\u05dc\u05dd"
ARABIC_HELLO = "\u0645\u0631\u062d\u0628\u0627"
ARABIC_WORLD = "\u0628\u0627\u0644\u0639\u0627\u0644\u0645"
ARABIC_12 = "\u0661\u0662"
ARABIC_3_5 = "\u0663\u066b\u0665"


@pytest.mark.parametrize("piece", ["all", "word", "letter"])
@pytest.mark.parametrize(
    ("words", "visual"),
    [
        (
            f"{HEBREW_HELLO} Hello World",
            ["Hello", "World", HEBREW_HELLO],
        ),
        (
            f"Hello {HEBREW_HELLO} {HEBREW_WORLD}",
            ["Hello", HEBREW_WORLD, HEBREW_HELLO],
        ),
        (
            f"2024 {ARABIC_HELLO} {ARABIC_WORLD}",
            [ARABIC_WORLD, ARABIC_HELLO, "2024"],
        ),
        (
            f"Hello - {HEBREW_HELLO} - World",
            ["Hello", "-", HEBREW_HELLO, "-", "World"],
        ),
        (
            f"{HEBREW_HELLO} - Hello - {HEBREW_WORLD}",
            [HEBREW_WORLD, "-", "Hello", "-", HEBREW_HELLO],
        ),
        (
            f"Hello {HEBREW_HELLO} - 2024 World",
            ["Hello", "2024", "-", HEBREW_HELLO, "World"],
        ),
        (f"Hello {HEBREW_HELLO} -", ["Hello", HEBREW_HELLO, "-"]),
        (
            f"{HEBREW_WORLD} big \u201c {ARABIC_12} \u00ab{HEBREW_HELLO}\u00bb 12",
            [
                "12",
                f"\u00ab{HEBREW_HELLO}\u00bb",
                ARABIC_12,
                "\u201c",
                "big",
                HEBREW_WORLD,
            ],
        ),
        (f"Hello {ARABIC_12} \u06dd", ["Hello", "\u06dd", ARABIC_12]),
        (f"Hello {ARABIC_12} 12", ["Hello", ARABIC_12, "12"]),
        (
            f"\u201c 12 {ARABIC_12} {ARABIC_3_5} \u00ab",
            ["\u201c", "12", ARABIC_3_5, ARABIC_12, "\u00ab"],
        ),
        (
            f"{ARABIC_HELLO} Hello \u00ab {ARABIC_3_5}",
            [ARABIC_3_5, "\u00ab", "Hello", ARABIC_HELLO],
        ),
    ],
)
def test_a_line_with_both_directions_reads_in_the_order_of_its_first_strong_letter(
    chrome, drawn, piece, words, visual
):
    page = opened(chrome, words=words, piece=piece, size=0.04)
    seek(page, 1)
    assert words_left_to_right(page) == visual
    page.close()


def test_a_virama_cluster_chrome_splits_still_gives_every_letter_a_time(chrome, drawn):
    page = opened(chrome, words="\u0905\u094d\u0915", piece="letter", times=[0.1])
    seek(page, 0.5)
    shown = "(all) => all.map((a) => +getComputedStyle(a).opacity)"
    assert page.eval_on_selector_all(".inner", shown) == [1, 1]
    page.close()


def ink(page):
    rows, columns = np.nonzero(decoded(page)[..., 3] > 40)
    if not len(rows):
        return None
    return int(columns.min()), int(rows.min()), int(columns.max()), int(rows.max())


def clips(page, selector="#text"):
    return page.eval_on_selector_all(
        selector, "(all) => all.map((a) => getComputedStyle(a).clipPath)"
    )


def test_the_defaults_add_no_plate_clip_hold_or_hollow_letters(chrome, drawn):
    page = opened(chrome, words="ab cd", piece="word", in_time=0.2, out_time=0.2)
    seek(page, 0.1)
    assert page.query_selector("#plates") is None
    assert clips(page, ".word") == ["none", "none"]
    assert page.eval_on_selector(
        "#text",
        "(t) => [t.style.webkitTextFillColor, t.style.whiteSpace,"
        " t.style.fontVariantNumeric]",
    ) == ["", "", ""]
    page.close()


REVEALED = {"words": "HH", "size": 0.2, "in_time": 1, "fade": False, "ease": "linear"}
REVEAL_ROOM = 0.1 * 0.2 * 640


def keys(*pairs):
    return [{"at": START + frame / FPS, "value": value} for frame, value in pairs]


def box_and_ink(chrome, time, **settings):
    page = opened(chrome, **settings)
    seek(page, time)
    found = box_of(page), ink(page)
    page.close()
    return found


def beyond_edge(box, drawn_box, edge):
    n = ["left", "top", "right", "bottom"].index(edge)
    return (drawn_box[n] - box[n]) * (-1 if n < 2 else 1)


@pytest.mark.parametrize(
    ("way", "edge", "opposite"),
    [
        ("up", "bottom", "top"),
        ("down", "top", "bottom"),
        ("left", "right", "left"),
        ("right", "left", "right"),
    ],
)
def test_a_reveal_brings_the_words_out_from_behind_the_edge_they_come_from(
    chrome, drawn, way, edge, opposite
):
    settings = {**REVEALED, "reveal_in": way}
    box, at_rest = box_and_ink(chrome, 1.2, **settings)
    _, nothing = box_and_ink(chrome, 0, **settings)
    _, half = box_and_ink(chrome, 0.5, **settings)
    assert nothing is None
    assert beyond_edge(box, half, edge) <= REVEAL_ROOM + 1
    assert beyond_edge(box, half, opposite) < beyond_edge(box, at_rest, opposite) - 20


@pytest.mark.parametrize(
    ("way", "edge", "opposite"),
    [("up", "top", "bottom"), ("left", "left", "right")],
)
def test_a_reveal_out_puts_the_words_behind_the_edge_they_move_to(
    chrome, drawn, way, edge, opposite
):
    settings = {**REVEALED, "in_time": 0, "out_time": 1, "reveal_out": way}
    box, at_rest = box_and_ink(chrome, 0.2, **settings)
    _, half = box_and_ink(chrome, LAST_FRAME - 0.5, **settings)
    assert beyond_edge(box, half, edge) <= REVEAL_ROOM + 1
    assert beyond_edge(box, half, opposite) < beyond_edge(box, at_rest, opposite) - 20


def test_a_reveal_leaves_no_clip_at_rest_and_clips_each_piece_by_itself(chrome, drawn):
    page = opened(
        chrome, words="a b", piece="word", gap=0.5, in_time=0.3, reveal_in="up"
    )
    seek(page, 0.4)
    first, second = clips(page, ".word")
    assert first == "none" and second.startswith("inset(")
    seek(page, 1.2)
    assert clips(page, ".word") == ["none", "none"]
    page.close()


def test_a_reveal_starts_with_no_ink_from_descenders_outline_or_shadow(chrome, drawn):
    page = opened(
        chrome,
        words="gjy",
        reveal_in="down",
        in_time=1,
        fade=False,
        outline=0.2,
        shadow=1,
        shadow_y=0.05,
        shadow_blur=0.02,
    )
    seek(page, 0)
    assert ink(page) is None
    page.close()


WIDER_THAN_WRAP = {
    "words": "HHHHHH",
    "size": 0.05,
    "wrap": 0.2,
    "in_time": 1,
    "fade": False,
    "ease": "linear",
}


@pytest.mark.parametrize("way", ["up", "down", "left", "right"])
def test_a_reveal_hides_all_of_a_word_wider_than_wrap(chrome, drawn, way):
    _, nothing = box_and_ink(chrome, 0, **WIDER_THAN_WRAP, reveal_in=way)
    assert nothing is None


@pytest.mark.parametrize(("way", "time"), [("up", 0.5), ("left", 28 / FPS)])
def test_a_reveal_does_not_cut_the_end_of_a_word_wider_than_wrap(
    chrome, drawn, way, time
):
    _, at_rest = box_and_ink(chrome, 1.2, **WIDER_THAN_WRAP, reveal_in=way)
    _, moving = box_and_ink(chrome, time, **WIDER_THAN_WRAP, reveal_in=way)
    assert moving[2] >= at_rest[2]


@pytest.mark.parametrize("way", ["up", "down"])
def test_a_reveal_leaves_the_outline_at_the_other_sides(chrome, drawn, way):
    settings = {**REVEALED, "outline": 0.2, "reveal_in": way}
    box, at_rest = box_and_ink(chrome, 1.2, **settings)
    _, half = box_and_ink(chrome, 0.5, **settings)
    assert at_rest[0] < box[0] - 5 and at_rest[2] > box[2] + 5
    assert (half[0], half[2]) == (at_rest[0], at_rest[2])


SHADOWED = {**REVEALED, "shadow": 1, "shadow_y": 0.05, "shadow_blur": 0}


def test_a_shadow_does_not_lower_the_edge_of_a_reveal(chrome, drawn):
    box, _ = box_and_ink(chrome, 1.2, **SHADOWED, reveal_in="up")
    _, half = box_and_ink(chrome, 0.5, **SHADOWED, reveal_in="up")
    assert beyond_edge(box, half, "bottom") <= REVEAL_ROOM + 1


def test_a_shadow_is_whole_as_a_reveal_comes_to_rest(chrome, drawn):
    _, at_rest = box_and_ink(chrome, 1.2, **SHADOWED, reveal_in="up")
    _, nearly = box_and_ink(chrome, 29 / FPS, **SHADOWED, reveal_in="up")
    assert nearly[3] >= at_rest[3]


SMALL_SHADOWED = {**REVEALED, "size": 0.04, "shadow": 1}
SMALL_REVEAL_ROOM = 0.1 * 0.04 * 640
SHADOWS = [{}, {"shadow_y": 0.05, "shadow_blur": 0.02}]


@pytest.mark.parametrize("shadow", SHADOWS)
def test_a_shadow_on_small_text_does_not_lower_the_edge_of_a_reveal(
    chrome, drawn, shadow
):
    page = opened(chrome, **SMALL_SHADOWED, **shadow, reveal_in="up")
    seek(page, 1.2)
    box = box_of(page)
    beyond = []
    for time in [0.5, 0.65, 0.75, 0.85, 0.9, 0.92]:
        seek(page, time)
        found = ink(page)
        if found:
            beyond.append(beyond_edge(box, found, "bottom"))
    page.close()
    assert len(beyond) >= 3
    assert max(beyond) <= SMALL_REVEAL_ROOM + 1


@pytest.mark.parametrize("shadow", SHADOWS)
def test_a_shadow_on_small_text_is_whole_as_a_reveal_comes_to_rest(
    chrome, drawn, shadow
):
    settings = {**SMALL_SHADOWED, **shadow, "reveal_in": "up"}
    _, at_rest = box_and_ink(chrome, 1.2, **settings)
    _, nearly = box_and_ink(chrome, 0.999, **settings)
    assert nearly[3] >= at_rest[3]


@pytest.mark.parametrize("shadow", SHADOWS)
def test_a_reveal_starts_with_all_of_a_shadow_on_small_text_hidden(
    chrome, drawn, shadow
):
    _, nothing = box_and_ink(chrome, 0, **SMALL_SHADOWED, **shadow, reveal_in="down")
    assert nothing is None


@pytest.mark.parametrize("spacing", [-0.4, keys((0, -0.4), (59, -0.4))])
def test_a_reveal_does_not_cut_tightly_spaced_letters_as_it_comes_to_rest(
    chrome, drawn, spacing
):
    page = opened(chrome, **REVEALED, piece="word", spacing=spacing, reveal_in="left")
    seek(page, 1.2)
    [(_, _, box_right, _)] = rects(page, ".word")
    at_rest = ink(page)
    seek(page, 0.999)
    nearly = ink(page)
    page.close()
    assert at_rest[2] > box_right + REVEAL_ROOM + 5
    assert nearly[2] >= at_rest[2]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"reveal_in": "up", "in_time": 0.1, "from_scale": 2}, "from_scale"),
        ({"reveal_in": "up", "in_time": 0.1, "from_turn": 20}, "from_turn"),
        ({"reveal_in": "up", "in_time": 0.1, "from_tilt_x": 90}, "from_tilt_x"),
        ({"reveal_in": "up", "in_time": 0.1, "from_tilt_y": 90}, "from_tilt_y"),
        ({"reveal_out": "up", "out_time": 0.1, "to_tilt_x": 90}, "to_tilt_x"),
        ({"reveal_out": "up", "out_time": 0.1, "to_tilt_y": 90}, "to_tilt_y"),
        ({"reveal_out": "up", "out_time": 0.1, "to_scale": 0}, "to_scale"),
        ({"reveal_out": "up", "out_time": 0.1, "to_turn": 20}, "to_turn"),
        ({"reveal_in": "up", "in_time": 0.1, "curve": 90}, "curve"),
        ({"reveal_in": "up"}, "in_time"),
        ({"reveal_out": "left"}, "out_time"),
        ({"fill": False}, "outline"),
        ({"fill": False, "outline": 0.05, "colour_to": "black"}, "colour_to"),
        ({"delay": 0.1, "times": [0]}, "delay"),
        ({"plate": "black", "curve": 90}, "curve"),
        ({"number": 3}, r"\{number\}"),
        ({"words": "{number}", "number": 3, "piece": "letter"}, "letter"),
        ({"words": "{number}", "number": 3, "curve": 90}, "curve"),
        (
            {
                "words": "{number}",
                "number": 3,
                "curve": 90,
                "fonts": ["DejaVu Serif"],
                "one_at_a_time": True,
                "reveal_in": "up",
                "in_time": 0.1,
                "trail": 0.1,
                "from_x": 0.1,
                "from_y": 0.1,
                "from_scale": 2,
                "from_turn": 9,
                "from_blur": 0.01,
                "spacing": [{"at": 0, "value": 0}],
                **dict.fromkeys(drawing.TILTING, 0.2),
                "roll": {"through": ["Yo"]},
            },
            (
                "roll can't be used with number, curve, fonts, one_at_a_time, reveal_in, "
                "in_time, trail, from_x, from_y, from_scale, from_turn, from_blur, "
                f"keyed spacing, {', '.join(drawing.TILTING)}\\."
            ),
        ),
        *(
            ({**change, "roll": {"through": ["Yo"]}}, message)
            for change, message in [
                ({"plate": "black"}, "plate"),
                ({"words": "a b", "piece": "word", "times": [0]}, "rolls 2 pieces"),
            ]
        ),
        *(
            ({"words": "A1", "piece": "letter", "roll": roll}, message)
            for roll, message in [
                ({"through": ["x"], "count": 3}, "count"),
                ({"through": ["x", ""]}, "empty"),
                ({"through": ["x\ny"]}, "new line"),
                ({"through": ["x", "x"]}, "twice in a row"),
                ({"through": ["x", "A"]}, "already"),
                ({"through": "digits", "pieces": [3]}, "no piece 3"),
                ({"through": "digits", "pieces": [2, 2]}, "twice"),
                ({"through": "digits", "pieces": [1]}, "Piece 1.*can't roll"),
                ({"through": "digits", "each": 0.2, "land": 0.3}, "land.*0\\.40"),
                ({"through": "digits", "land": 0.3, "bounce": 0.3}, "land.*0\\.32"),
            ]
        ),
        ({"roll": {"through": "digits"}}, "piece letter"),
        ({"piece": "letter", "roll": {"through": "digits"}}, "Nothing"),
        ({"words": "12", "piece": "letter", "roll": {"through": "letters"}}, "Nothing"),
    ],
)
def test_settings_that_do_not_go_together_are_refused(tmp_path, drawn, change, message):
    with pytest.raises(UserError, match=message):
        make(canvas(tmp_path, start=0, end=60), **change)
    assert drawn == []


def test_a_roll_leaves_the_way_out_and_the_plate_as_they_were(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=90)
    roll = {"through": ["Yo"]}
    digits = {"words": "20", "piece": "letter", "roll": {"through": "digits"}}
    make(on, **digits, plate="black", out_time=0.1, to_x=0.1, to_scale=2)
    make(on, roll={**roll, "each": 0.2}, reveal_out="up", out_time=0.1, motion_fps=12)
    make(on, roll={**roll, "land": 0.05, "start": "first"})


def test_without_roll_the_page_and_the_saved_settings_have_nothing_new(drawn):
    saved = effects.check("text", WORDS)
    assert "roll" not in saved
    on = canvas(Path())
    whole = dict(effects.EFFECTS["text"].settings.model_validate(WORDS))
    page = text_effect.layer_settings(whole, on)
    assert not {"roll", "rolling", "values"} & set(page)
    html = drawing.page(page, WIDTH, HEIGHT, FPS, 17)
    assert drawing.ROLL_PAGE.read_text() not in html


def test_rolled_values_follow_the_seed_keep_the_case_and_never_repeat():
    for through, texts, alphabet in [
        ("digits", ["2", ",", "0"], "0123456789"),
        ("letters", ["a", "1", "b"], "abcdefghijklmnopqrstuvwxyz"),
        ("letters", ["\u00c9", " ", "Z"], "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    ]:
        roll = rolling.Roll(through=through, count=30)
        assert rolling.rolling_pieces(roll, texts) == [0, 2]
        for seed in range(20):
            found = rolling.values_for(roll, texts, seed)
            assert found == rolling.values_for(roll, texts, seed)
            assert found != rolling.values_for(roll, texts, seed + 100)
            for values, end in zip(found, texts[::2], strict=True):
                assert len(values) == 30 and set(values) <= set(alphabet)
                assert all(a != b for a, b in pairwise(values))
                assert values[-1] != {"\u00c9": "E"}.get(end, end)
    listed = rolling.Roll(through=["3", "2", "1"], pieces=[3, 1])
    assert rolling.rolling_pieces(listed, ["a", "b", "c"]) == [0, 2]
    assert rolling.values_for(listed, ["a", "b", "c"], 0) == [["3", "2", "1"]] * 2


def test_a_reveal_one_way_lets_the_other_way_scale_and_turn(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=60)
    make(on, reveal_in="up", in_time=0.1, out_time=0.1, to_scale=2, to_turn=9)
    make(on, reveal_out="up", in_time=0.1, out_time=0.1, from_scale=2, from_turn=9)
    for axis in "xy":
        leaving = {f"to_tilt_{axis}": 90}
        make(on, reveal_in="up", in_time=0.1, out_time=0.1, **leaving)
        arriving = {f"from_tilt_{axis}": 90}
        make(on, reveal_out="up", in_time=0.1, out_time=0.1, **arriving)


def test_the_time_check_counts_delay_once_and_twice_with_an_out_time(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=31)
    make(on, delay=1)
    with pytest.raises(UserError, match=r"need 1\.10 s.*has 1\.00 s"):
        make(on, delay=0.5, out_time=0.1)
    with pytest.raises(UserError, match=r"need 1\.10 s"):
        make(on, delay=0.9, in_time=0.2)


def test_the_plate_must_have_time_to_wipe_on_and_off(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=31)
    make(on, plate="black", plate_in=0.5, plate_out=0.5)
    with pytest.raises(UserError, match="plate_in"):
        make(on, plate="black", plate_in=0.6, plate_out=0.5)


def test_the_time_check_counts_plate_delay(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=31)
    make(on, plate="black", plate_delay=0.5, plate_in=0.5)
    with pytest.raises(UserError, match=r"plate_delay.*need 1\.10 s.*has 1\.00 s"):
        make(on, plate="black", plate_delay=0.6, plate_in=0.5)


def plate_shown(page):
    return page.eval_on_selector(
        ".plate", "(p) => p.checkVisibility({visibilityProperty: true})"
    )


def test_a_plate_with_no_wipe_appears_after_plate_delay(chrome, drawn):
    page = opened(chrome, **PLATED, plate_delay=0.5)
    seek(page, 14 / FPS)
    assert not plate_shown(page)
    seek(page, 15 / FPS)
    assert plate_shown(page) and clips(page, ".plate") == ["none"]
    page.close()


def test_a_plate_starts_to_wipe_on_after_plate_delay(chrome, drawn):
    page = opened(chrome, **PLATED, plate_delay=0.5, plate_in=0.4, ease="linear")
    seek(page, 15 / FPS)
    assert not plate_shown(page)
    seek(page, 21 / FPS)
    assert plate_shown(page)
    assert clips(page, ".plate") == ["inset(0px 50% 0px 0px)"]
    seek(page, 27 / FPS)
    assert clips(page, ".plate") == ["none"]
    page.close()


def test_delay_with_one_at_a_time_swaps_and_leaves_that_much_later(chrome, drawn):
    page = opened(
        chrome,
        words="a b",
        piece="word",
        times=[0, 0.5],
        one_at_a_time=True,
        delay=0.5,
        out_time=0.1,
    )
    for time, shown in [
        (14 / FPS, [0, 0]),
        (15 / FPS, [1, 0]),
        (29 / FPS, [1, 0]),
        (30 / FPS, [0, 1]),
        (LAST_FRAME - 0.5 - 4 / FPS, [0, 1]),
        (LAST_FRAME - 0.5, [0, 0]),
    ]:
        seek(page, time)
        assert displayed(page) == [bool(n) for n in shown]
    page.close()


def test_delay_holds_the_words_back_and_takes_them_away_early(chrome, drawn):
    page = opened(chrome, words="a b", piece="word", delay=0.5, out_time=0.1)
    for time, shown in [
        (14 / FPS, [0, 0]),
        (15 / FPS, [1, 1]),
        (LAST_FRAME - 0.5 - 4 / FPS, [1, 1]),
        (LAST_FRAME - 0.5, [0, 0]),
    ]:
        seek(page, time)
        assert opacities(page) == shown
    page.close()


@pytest.mark.parametrize("words", ["HHH HH", "\u05e9\u05dc\u05d5\u05dd \u05e2\u05dd"])
def test_keyed_spacing_spreads_the_text_about_its_centre_without_wrapping(
    chrome, drawn, words
):
    page = opened(
        chrome,
        words=words,
        size=0.05,
        wrap=0.3,
        spacing=keys((0, 0), (30, 1.0)),
    )
    found = []
    for time in [0, 0.5, 1]:
        seek(page, time)
        found.append(ink(page))
    page.close()
    widths = [right - left for left, _, right, _ in found]
    assert widths[0] + 30 < widths[1] < widths[2] - 30
    assert len({bottom - top for _, top, _, bottom in found}) == 1
    for left, _, right, _ in found:
        assert (left + right) / 2 == pytest.approx(180, abs=3)


def test_a_curve_is_laid_out_again_when_keyed_spacing_changes(chrome, drawn):
    settings = {"words": "ABCDE", "size": 0.1, "curve": 120}
    spread = opened(chrome, **settings, spacing=0.5)
    seek(spread, 1)
    expected = letter_tops(spread)
    spread.close()
    page = opened(chrome, **settings, spacing=keys((0, 0), (30, 0.5)))
    seek(page, 1)
    assert letter_tops(page) == pytest.approx(expected, abs=1)
    page.close()


@pytest.mark.parametrize(("name", "values"), [("spacing", (0, 1)), ("number", (0, 10))])
def test_spacing_and_number_keys_must_be_inside_the_effect(drawn, name, values):
    given = [{"at": 1, "value": values[0]}, {"at": 9, "value": values[1]}]
    with pytest.raises(ValueError, match=f"{name}: key 2"):
        effects.check("text", {**WORDS, name: given}, within=(0, 2, FPS))


def test_hollow_letters_are_only_a_line_as_wide_as_outline(chrome, drawn):
    page = opened(
        chrome,
        words="I",
        size=0.5,
        fill=False,
        outline=0.05,
        outline_colour="#00ff00",
        shadow=1,
        shadow_y=0,
        shadow_blur=0,
    )
    seek(page, 0)
    left, top, right, bottom = (int(n) for n in box_of(page))
    row = decoded(page)[(top + bottom) // 2, left - 10 : right + 10]
    page.close()
    solid = np.flatnonzero(row[:, 3] > 128)
    first, second = np.split(solid, np.flatnonzero(np.diff(solid) > 1) + 1)
    assert len(first) == pytest.approx(16, abs=2) and len(second) == len(first)
    assert row[(first[-1] + second[0]) // 2, 3] == 0
    assert row[first[len(first) // 2], 1] > 200


def rects(page, selector):
    return page.eval_on_selector_all(
        selector,
        "(all) => all.filter((a) => getComputedStyle(a).display !== 'none').map((a) => {"
        " const r = a.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })",
    )


def union(found):
    lefts, tops, rights, bottoms = zip(*found, strict=True)
    return [min(lefts), min(tops), max(rights), max(bottoms)]


def grown(box, across, down):
    left, top, right, bottom = box
    return [left - across, top - down, right + across, bottom + down]


FONT_PIXELS = 0.1 * 640
PAD_X, PAD_Y = 0.4 * FONT_PIXELS, 0.2 * FONT_PIXELS
PLATED = {"words": "Hi there", "size": 0.1, "plate": "#0000ff"}


def plates(chrome, time=0, **settings):
    page = opened(chrome, **{**PLATED, **settings})
    seek(page, time)
    found = rects(page, ".plate"), rects(page, ".word")
    page.close()
    return found


def test_a_plate_fits_the_words_with_the_padding(chrome, drawn):
    [plate], words = plates(chrome)
    assert plate == pytest.approx(grown(union(words), PAD_X, PAD_Y), abs=1.5)


def test_a_plate_for_all_lines_fits_the_widest_of_them(chrome, drawn):
    [plate], words = plates(chrome, words="Hi\nthere you")
    assert plate == pytest.approx(grown(union(words), PAD_X, PAD_Y), abs=1.5)


def test_a_plate_for_each_line_fits_its_own_line(chrome, drawn):
    [first, second], words = plates(chrome, words="Hi\n\nthere you", plate_for="line")
    assert first == pytest.approx(grown(words[0], PAD_X, PAD_Y), abs=1.5)
    assert second == pytest.approx(grown(union(words[1:]), PAD_X, PAD_Y), abs=1.5)


@pytest.mark.parametrize("letters", ["HHHH", "\u05e9\u05dc\u05d5\u05dd"])
def test_a_plate_leaves_out_the_space_after_the_last_letter(chrome, drawn, letters):
    [plate], words = plates(chrome, words=letters, spacing=0.5, plate_x=0)
    left, _, right, _ = union(words)
    assert (plate[0], plate[2]) == pytest.approx(
        (left, right - 0.5 * FONT_PIXELS), abs=1.5
    )


def test_a_plate_turns_and_moves_with_the_place_of_the_text(chrome, drawn):
    [plate], words = plates(chrome, angle=90, x=0.4, y=0.6)
    assert plate == pytest.approx(grown(union(words), PAD_Y, PAD_X), abs=1.5)


def test_a_plate_stays_still_while_its_pieces_arrive(chrome, drawn):
    settings = {"piece": "word", "from_y": 0.2, "in_time": 1, "from_scale": 3}
    [early], _ = plates(chrome, 0.1, **settings)
    [late], words = plates(chrome, 1.5, **settings)
    assert early == late
    assert late == pytest.approx(grown(union(words), PAD_X, PAD_Y), abs=1.5)


def test_a_plate_fits_the_piece_shown_alone(chrome, drawn):
    settings = {"piece": "word", "times": [0.5, 1], "one_at_a_time": True}
    assert plates(chrome, 0.1, **settings)[0] == []
    for time in [0.7, 1.2]:
        [plate], words = plates(chrome, time, **settings)
        assert plate == pytest.approx(grown(union(words), PAD_X, PAD_Y), abs=1.5)


def test_a_plate_is_behind_the_words_as_see_through_as_asked_with_round_corners(
    chrome, drawn
):
    page = opened(
        chrome,
        words="I",
        size=0.3,
        colour="#ff0000",
        plate="#0000ff",
        plate_opacity=0.5,
        plate_corner=0.3,
    )
    seek(page, 0)
    [(left, top, right, bottom)] = rects(page, ".plate")
    picture = decoded(page)
    page.close()
    assert picture[int(top) + 2, int(left) + 2, 3] == 0
    assert picture[int(top) + 3, int(left + right) // 2, 3] == pytest.approx(128, abs=3)
    letter = picture[int(top + bottom) // 2, int(left + right) // 2]
    assert letter[2] > 200 and letter[3] == 255


def test_a_part_high_plate_is_drawn_from_its_bottom(chrome, drawn):
    [whole], _ = plates(chrome)
    [part], _ = plates(chrome, plate_height=0.4)
    left, top, right, bottom = whole
    assert part == pytest.approx(
        [left, bottom - 0.4 * (bottom - top), right, bottom], abs=1
    )


@pytest.mark.parametrize(
    ("side", "drawn_part"),
    [
        ("left", (0, 0, 0.5, 1)),
        ("right", (0.5, 0, 1, 1)),
        ("top", (0, 0, 1, 0.5)),
        ("bottom", (0, 0.5, 1, 1)),
        ("middle", (0.25, 0, 0.75, 1)),
    ],
)
def test_a_plate_wipes_on_from_its_side_and_leaves_the_same_way(
    chrome, drawn, side, drawn_part
):
    page = opened(
        chrome,
        **PLATED,
        delay=1.9,
        plate_from=side,
        plate_in=0.6,
        plate_out=0.6,
        ease="linear",
    )
    seek(page, 0.9)
    [(left, top, right, bottom)] = rects(page, ".plate")
    wide, high = right - left, bottom - top
    expected = [
        left + drawn_part[0] * wide,
        top + drawn_part[1] * high,
        left + drawn_part[2] * wide,
        top + drawn_part[3] * high,
    ]
    for time in [0.3, LAST_FRAME - 0.3]:
        seek(page, time)
        found = np.array(ink(page)) + (0, 0, 1, 1)
        assert found == pytest.approx(expected, abs=2)
    seek(page, 0)
    assert not plate_shown(page)
    page.close()


def test_a_gradient_shadow_is_not_under_the_plate(chrome, drawn):
    page = opened(
        chrome,
        words="I",
        size=0.3,
        colour_to="#ff0000",
        plate="#0000ff",
        shadow=1,
        shadow_colour="#00ff00",
        shadow_y=0.1,
        shadow_blur=0,
    )
    seek(page, 0)
    [(left, _, _, bottom)] = rects(page, ".plate")
    picture = decoded(page)
    page.close()
    assert picture[int(bottom) + 10, int(left) + 3, 3] == 0


def test_a_plate_grows_with_the_number_and_the_spacing(chrome, drawn):
    for settings in [
        {"words": "{number} km", "number": keys((0, 1), (30, 100000))},
        {"spacing": keys((0, 0), (30, 0.5))},
    ]:
        page = opened(chrome, **{**PLATED, "size": 0.05, **settings})
        widths = []
        for time in [0, 1]:
            seek(page, time)
            [plate] = rects(page, ".plate")
            widths.append(plate[2] - plate[0])
            assert (plate[0] + plate[2]) / 2 == pytest.approx(180, abs=2)
        assert widths[1] > widths[0] + 30
        page.close()


def numbers(number, frames=1, **settings):
    checked = dict(
        effects.EFFECTS["text"].settings.model_validate(
            {**WORDS, "words": "{number}", "number": number, **settings}
        )
    )
    on = effects.Canvas(360, 640, FPS, 0, frames / FPS, Path(), 0, frames, "text")
    return text_effect.layer_settings(checked, on)["numbers"]


@pytest.mark.parametrize(
    ("number", "settings", "shown"),
    [
        (7, {}, "7"),
        (2.5, {}, "3"),
        (-2.5, {}, "-3"),
        (-0.4, {}, "0"),
        (-0.04, {"decimals": 1}, "0.0"),
        (1.005, {"decimals": 2}, "1.01"),
        (1234567.891, {"decimals": 1, "thousands": ","}, "1,234,567.9"),
        (1234567, {"thousands": "."}, "1.234.567"),
        (-1234, {"thousands": " "}, "-1\u00a0234"),
        (999, {"thousands": ","}, "999"),
        (7, {"digits": 3}, "007"),
        (-7, {"digits": 3}, "-007"),
        (5, {"number_as": "clock"}, "0:05"),
        (754.4, {"number_as": "clock"}, "12:34"),
        (59.96, {"number_as": "clock", "decimals": 1}, "1:00.0"),
        (3725.25, {"number_as": "clock", "decimals": 2}, "1:02:05.25"),
        (65, {"number_as": "clock", "digits": 2}, "01:05"),
        (-65, {"number_as": "clock"}, "-1:05"),
    ],
)
def test_a_number_is_written_as_asked(drawn, number, settings, shown):
    assert numbers(number, **settings) == [shown]


def test_a_keyed_number_has_one_string_for_each_frame(drawn):
    counted = numbers([{"at": 0, "value": 0}, {"at": 4 / FPS, "value": 8}], frames=6)
    assert counted == ["0", "2", "4", "6", "8", "8"]


def test_the_page_counts_in_the_place_of_number_as_one_word_of_even_digits(
    chrome, drawn
):
    page = opened(
        chrome,
        words="+{number}km <b>",
        number=keys((0, 1000), (30, 2000)),
        thousands=" ",
    )
    words = "(all) => all.map((a) => a.textContent)"
    seek(page, 0)
    assert page.eval_on_selector_all(".word", words) == ["+1\u00a0000km", "<b>"]
    seek(page, 1)
    assert page.eval_on_selector_all(".word", words) == ["+2\u00a0000km", "<b>"]
    assert (
        page.eval_on_selector("#text", "(t) => getComputedStyle(t).fontVariantNumeric")
        == "tabular-nums"
    )
    page.close()


def test_motion_fps_holds_each_drawing(chrome, drawn):
    page = opened(
        chrome,
        x=keys((0, 0.2), (59, 0.8)),
        number=keys((0, 0), (59, 59)),
        words="{number}",
        motion_fps=10,
    )
    found = []
    for frame in [0, 1, 2, 3, 58, 59]:
        seek(page, frame / FPS)
        found.append((box_of(page)[0], page.inner_text("#text")))
    page.close()
    assert found[0] == found[1] == found[2] != found[3]
    assert [shown for _, shown in found] == ["0", "0", "0", "3", "57", "59"]


@pytest.mark.parametrize(
    ("settings", "first", "drawing_of"),
    [
        ({"in_time": 1, "from_y": 0.2}, 3, "box_of"),
        ({"out_time": 1, "to_y": 0.2}, 36, "box_of"),
        ({"plate": "black", "plate_in": 1}, 3, "clips"),
        ({"plate": "black", "plate_out": 1}, 36, "clips"),
    ],
)
def test_motion_fps_holds_arriving_leaving_and_the_plate_wipe(
    chrome, drawn, settings, first, drawing_of
):
    page = opened(chrome, **settings, ease="linear", motion_fps=10)
    found = []
    for frame in range(first, first + 4):
        seek(page, frame / FPS)
        found.append(box_of(page) if drawing_of == "box_of" else clips(page, ".plate"))
    page.close()
    assert found[0] == found[1] == found[2] != found[3]


CURVED = {"size": 0.08, "curve": 120}
LAID_OUT_AGAIN = {
    "a later arrival": {"gap": 0.1},
    "a font swap": {"gap": 0.1, "fonts": ["DejaVu Serif"], "font_every": 0.5},
    "spacing keys": {"spacing": keys((0, 0), (30, 0.3))},
    "blurred arrivals": {"gap": 0.1, "in_time": 0.5, "from_blur": 0.02},
}


def resting_letters(chrome, time, **settings):
    page = opened(chrome, **CURVED, **settings)
    for frame in range(round(time * FPS) + 1):
        seek(page, frame / FPS)
    found = [box for box in rects(page, ".inner") if any(box)]
    page.close()
    return np.array(found)


@pytest.mark.parametrize("again", LAID_OUT_AGAIN)
@pytest.mark.parametrize("words", ["AB CDE", "AB CDE\nFG H"])
@pytest.mark.parametrize("piece", ["line", "word", "letter"])
def test_a_curved_line_rests_its_letters_in_the_same_places_for_every_piece(
    chrome, drawn, piece, words, again
):
    settings = {"words": words, **LAID_OUT_AGAIN[again]}
    expected = resting_letters(chrome, 1.5, **settings, piece="all")
    found = resting_letters(chrome, 1.5, **settings, piece=piece)
    assert found == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize(
    ("piece", "shown_alone"),
    [("line", ["AB CDE", "FG H"]), ("word", ["AB", "CDE", "FG", "H"])],
)
def test_a_curved_piece_shown_alone_bows_as_it_would_as_the_whole_text(
    chrome, drawn, piece, shown_alone
):
    times = [0.5 * n for n in range(len(shown_alone))]
    for time, words in zip(times, shown_alone, strict=True):
        expected = resting_letters(chrome, time + 0.2, words=words)
        found = resting_letters(
            chrome,
            time + 0.2,
            words="AB CDE\nFG H",
            piece=piece,
            times=times,
            one_at_a_time=True,
        )
        assert found == pytest.approx(expected, abs=0.01)


FAR = 10
SOLID = {"size": 0.2, "words": "III"}


def screen(page, time=1.0):
    seek(page, time)
    return decoded(page).astype(int)


def shown(chrome, time=1.0, **settings):
    page = opened(chrome, **settings)
    picture = screen(page, time)
    page.close()
    return picture


def extent(mask):
    rows, columns = np.nonzero(mask)
    return int(columns.min()), int(rows.min()), int(columns.max()), int(rows.max())


def inked(picture):
    return picture[..., 3] > 128


def tall_at_ends(picture):
    left, _, right, _ = extent(inked(picture))
    ends = inked(picture)[:, left : left + 4], inked(picture)[:, right - 3 : right + 1]
    return [np.ptp(np.nonzero(end)[0]) for end in ends]


def of_colour(picture, red, green, blue):
    near = np.abs(picture[..., :3] - (blue, green, red)).max(axis=2) < 30
    return near & inked(picture)


def test_a_tilt_narrows_the_words_by_its_cosine(chrome, drawn):
    flat = extent(inked(shown(chrome, **SOLID)))
    turned = extent(inked(shown(chrome, **SOLID, tilt_y=60, perspective=FAR)))
    tipped = extent(inked(shown(chrome, **SOLID, tilt_x=60, perspective=FAR)))
    assert turned[2] - turned[0] == pytest.approx((flat[2] - flat[0]) / 2, abs=4)
    assert tipped[3] - tipped[1] == pytest.approx((flat[3] - flat[1]) / 2, abs=4)


STRONG = {**SOLID, "perspective": 0.6}


def test_a_positive_tilt_y_brings_the_left_edge_nearer(chrome, drawn):
    near, far = tall_at_ends(shown(chrome, **STRONG, tilt_y=40))
    assert near > far + 8
    near, far = tall_at_ends(shown(chrome, **STRONG, tilt_y=-40))
    assert far > near + 8


def wide_at_top_and_bottom(picture):
    _, top, _, bottom = extent(inked(picture))
    return [
        np.ptp(np.nonzero(inked(picture)[rows])[1])
        for rows in (slice(top, top + 4), slice(bottom - 3, bottom + 1))
    ]


def test_a_positive_tilt_x_leans_the_top_away(chrome, drawn):
    top, bottom = wide_at_top_and_bottom(shown(chrome, **STRONG, tilt_x=40))
    assert bottom > top + 8
    top, bottom = wide_at_top_and_bottom(shown(chrome, **STRONG, tilt_x=-40))
    assert top > bottom + 8


DEEP = {
    "size": 0.3,
    "words": "I",
    "depth": 0.6,
    "colour": "white",
    "depth_colour": "#ff0000",
}


@pytest.mark.parametrize(("tilt", "side"), [(35, -1), (-35, 1)])
def test_depth_shows_on_the_side_that_faces_the_viewer(chrome, drawn, tilt, side):
    picture = shown(chrome, **DEEP, tilt_y=tilt)
    face = extent(of_colour(picture, 255, 255, 255))
    sides = extent(of_colour(picture, 255, 0, 0))
    reach = side * ((sides[0] + sides[2]) - (face[0] + face[2])) / 2
    assert reach > 10


@pytest.mark.parametrize("tilt", [20, 55, 80])
def test_a_deep_letter_has_no_gaps_from_its_back_to_its_face(chrome, drawn, tilt):
    picture = shown(chrome, **{**DEEP, "depth": 1}, tilt_y=tilt)
    solid = inked(picture)
    _, top, _, bottom = extent(of_colour(picture, 255, 255, 255))
    for row in range(top + 4, bottom - 3):
        columns = np.nonzero(solid[row])[0]
        assert len(columns) == columns.max() - columns.min() + 1, row


def test_the_sides_are_a_darker_shade_of_a_keyed_colour(chrome, drawn):
    colour = [
        {"at": START, "value": "#ff0000"},
        {"at": START + 1, "value": "#00ff00", "ease": "hold"},
    ]
    page = opened(chrome, **{**DEEP, "depth_colour": None, "colour": colour}, tilt_y=35)
    assert of_colour(screen(page, 0.5), 179, 0, 0).sum() > 500
    assert of_colour(screen(page, 1.0), 0, 179, 0).sum() > 500
    page.close()


# Chrome snaps flat text to whole pixels and not text in 3D, so edges differ within a pixel
# and in how they are smoothed.
SMOOTHING = 80


def premultiplied(picture):
    return (picture * (picture[..., 3:] / 255)).astype(np.float32)


def beyond_a_pixel(picture, of):
    around = np.ones((3, 3))
    low, high = cv2.erode(of, around), cv2.dilate(of, around)
    return (np.maximum(low - picture, picture - high) > SMOOTHING).sum()


DRAWN_AS_BEFORE = {
    "plain": {"words": "Magpie two"},
    "wrapped lines": {"words": "a longer title that wraps", "piece": "line"},
    "words of both directions": {
        "words": "one \u05d1\u05d9\u05ea \u05e1\u05e4\u05e8 two",
        "piece": "word",
    },
    "curved letters": {"words": "ARCH", "curve": 120, "piece": "letter"},
    "gradient and outline": {
        "words": "Magpie",
        "colour_to": "#ff0000",
        "outline": 0.05,
        "piece": "word",
    },
    "plate": {"words": "Magpie", "plate": "#103050", "plate_opacity": 0.5, "angle": 9},
    "shadow": {"words": "Magpie", "shadow": 0.8},
    "number": {"words": "{number} km", "number": 42},
}


@pytest.mark.parametrize("name", DRAWN_AS_BEFORE)
def test_a_tilt_of_nothing_draws_what_the_flat_page_draws(chrome, drawn, name):
    settings = {"size": 0.1, "wrap": 0.7, **DRAWN_AS_BEFORE[name]}
    flat = shown(chrome, **settings)
    level = shown(chrome, **settings, tilt_y=keys((0, 0), (59, 0)))
    assert extent(inked(level)) == pytest.approx(extent(inked(flat)), abs=1)
    assert beyond_a_pixel(premultiplied(level), premultiplied(flat)) == 0
    assert beyond_a_pixel(premultiplied(flat), premultiplied(level)) == 0


@pytest.mark.parametrize("colour_to", [None, "white"])
def test_a_fade_is_of_the_whole_solid_not_of_each_layer(chrome, drawn, colour_to):
    settings = {**DEEP, "depth_colour": "white", "colour_to": colour_to, "tilt_y": 35}
    picture = shown(chrome, time=0.5, **settings, in_time=1, ease="linear")
    assert picture[..., 3].max() == pytest.approx(128, abs=3)
    face = shown(chrome, time=0.5, **settings, in_time=0)
    assert extent(picture[..., 3] > 64) == pytest.approx(extent(inked(face)), abs=1)


def test_a_shadow_of_tilted_words_is_cast_down_the_screen(chrome, drawn):
    settings = {**SOLID, "tilt_y": 30, "depth": 0.2, "angle": 90}
    bare = extent(inked(shown(chrome, **settings)))
    cast = shown(chrome, **settings, shadow=1, shadow_y=0.1, shadow_blur=0)
    assert extent(inked(cast))[3] == pytest.approx(bare[3] + 64, abs=2)


def test_a_blur_of_an_arriving_tilted_word_softens_it(chrome, drawn):
    settings = {**SOLID, "tilt_y": 30, "in_time": 1, "fade": False}
    sharp = shown(chrome, time=0.2, **settings)
    soft = shown(chrome, time=0.2, **settings, from_blur=0.02)
    partly = lambda picture: ((picture[..., 3] > 10) & (picture[..., 3] < 245)).sum()
    assert partly(soft) > 4 * partly(sharp)


def test_a_reveal_cuts_the_tilted_solid_at_the_edge_of_its_box(chrome, drawn):
    settings = {**SOLID, "tilt_y": 30, "depth": 0.3, "fade": False, "ease": "linear"}
    whole = extent(inked(shown(chrome, **settings)))
    part = extent(inked(shown(chrome, time=0.5, **settings, reveal_in="up", in_time=1)))
    assert part[1] > whole[1] + 20
    assert part[3] - part[1] < 0.7 * (whole[3] - whole[1])


@pytest.mark.parametrize("axis", ["from_tilt_x", "from_tilt_y"])
def test_each_letter_tilts_in_round_its_own_middle(chrome, drawn, axis):
    settings = {"size": 0.15, "words": "H H", "piece": "letter", "perspective": FAR}
    rest = letter_extents(shown(chrome, **settings))
    tilted = letter_extents(
        shown(chrome, time=0.5, **settings, **{axis: 120}, in_time=1, ease="linear")
    )
    assert len(rest) == len(tilted) == 2
    for before, after in zip(rest, tilted, strict=True):
        assert np.add(after[0], after[2]) / 2 == pytest.approx(
            np.add(before[0], before[2]) / 2, abs=3
        )
        across, down = after[2] - after[0], after[3] - after[1]
        shrunk = down if axis == "from_tilt_x" else across
        unshrunk = (
            before[3] - before[1] if axis == "from_tilt_x" else before[2] - before[0]
        )
        assert shrunk == pytest.approx(unshrunk / 2, abs=4)


def letter_extents(picture):
    mask = (picture[..., 3] > 40).astype(np.uint8)
    count, labels = cv2.connectedComponents(mask)
    return sorted(extent(labels == n) for n in range(1, count))


def test_the_back_of_a_letter_shows_mirrored(chrome, drawn):
    settings = {"size": 0.3, "words": "L"}
    front = inked(shown(chrome, **settings))
    back = inked(shown(chrome, **settings, tilt_y=180))
    assert (front[:, ::-1] != back).sum() < 0.03 * front.sum()


def test_edge_on_words_draw_nothing_or_a_line(chrome, drawn):
    picture = shown(chrome, **SOLID, tilt_y=90)
    assert inked(picture).sum() < 200


def test_unused_tilt_settings_leave_the_page_as_it_was(drawn):
    plain = effects.check("text", WORDS)
    before = {
        name: value
        for name, value in plain.items()
        if name not in (*drawing.TILTING, "perspective", "depth_colour")
    }
    assert "depth" in plain and "depth" not in before
    unused = drawing.page({**plain, "perspective": 3}, 360, 640, 30, 45)
    assert drawing.page(plain, 360, 640, 30, 45) == unused
    assert drawing.page(before, 360, 640, 30, 45) == unused
    assert "preserve-3d" not in unused
    assert "preserve-3d" in drawing.page({**plain, "depth": 0.1}, 360, 640, 30, 45)


def open_page(browser, width, height, frames=60, **settings):
    checked = dict(
        effects.EFFECTS["text"].settings.model_validate({**WORDS, **settings})
    )
    on = effects.Canvas(width, height, FPS, 0, frames / FPS, Path(), 0, frames, "text")
    page = browser.new_page(viewport={"width": width, "height": height})
    page.set_content(
        drawing.page(
            text_effect.layer_settings(checked, on), width, height, FPS, frames
        )
    )
    return page


def test_deep_text_on_a_4k_video_is_whole_on_every_frame(chrome, drawn):
    settings = {
        "words": "BIG",
        "size": 0.2,
        "depth": 1,
        "tilt_y": 60,
        "colour": keys((0, "#ff0000"), (59, "#00ff00")),
    }
    small = open_page(chrome, 1080, 1920, **settings)
    whole = 4 * inked(screen(small)).sum()
    small.close()
    large = open_page(chrome, 2160, 3840, **settings)
    large.set_default_timeout(90_000)
    found = [inked(screen(large, time)).sum() for time in [1, 0.2, 1.5, 0.5]]
    large.close()
    assert found == pytest.approx([whole] * 4, rel=0.03)


@pytest.mark.parametrize("scale", [1.5, 3])
def test_a_scaled_up_piece_grows_in_depth_as_in_width(chrome, drawn, scale):
    settings = {**DEEP, "depth": 0.3, "size": 0.1, "fade": False, "perspective": FAR}
    swung = {"from_tilt_y": 80, "in_time": 1, "time": 0}
    left, top, right, bottom = extent(inked(shown(chrome, **settings, **swung)))
    grown = shown(chrome, **settings, **swung, from_scale=scale)
    assert extent(inked(grown))[2] - extent(inked(grown))[0] == pytest.approx(
        scale * (right - left), abs=4
    )
    _, top, _, bottom = extent(inked(grown))
    for row in range(top + 5, bottom - 4):
        columns = np.nonzero(inked(grown)[row])[0]
        assert len(columns) == columns.max() - columns.min() + 1, row


def soft_pixels(picture):
    return ((picture[..., 3] > 10) & (picture[..., 3] < 245)).sum()


def test_a_scaled_up_tilted_letter_stays_sharp(chrome, drawn):
    settings = {"words": "R", "size": 0.05, "from_scale": 6, "in_time": 2}
    settings |= {"fade": False, "ease": "linear"}
    flat = soft_pixels(shown(chrome, time=0.1, **settings))
    tilted = soft_pixels(shown(chrome, time=0.1, **settings, tilt_y=15))
    assert tilted < 2.5 * flat


@pytest.mark.parametrize(
    ("face", "side"),
    [
        ({"fill": False, "outline": 0.05, "outline_colour": "#ff0000"}, (179, 0, 0)),
        ({"colour": "black"}, (89, 89, 89)),
        ({"colour": "#0a0a28"}, (96, 96, 115)),
    ],
    ids=["hollow", "black", "nearly black"],
)
def test_the_default_sides_are_a_shade_that_shows_the_depth(chrome, drawn, face, side):
    settings = {**DEEP, "depth_colour": None, **face}
    picture = shown(chrome, **settings, tilt_y=35)
    assert of_colour(picture, *side).sum() > 500


@pytest.mark.parametrize(
    "change",
    [
        {"tilt_y": 80},
        {"tilt_y": keys((0, 0), (59, -80))},
        {"tilt_y": 30, "from_scale": 8, "in_time": 1},
        {"tilt_y": 150, "depth": 1, "size": 0.5},
        {
            "tilt_y": 70,
            "perspective": 1,
            "words": "ONE LINE THAT NEVER WRAPS",
            "spacing": keys((0, 0), (59, 0.01)),
        },
    ],
    ids=["tilted", "keyed", "scaled", "from behind", "keyed spacing"],
)
def test_text_that_passes_the_viewer_is_refused(tmp_path, drawn, change):
    on = canvas(tmp_path, start=0, end=60)
    wide = {"words": "A WIDE TITLE", "size": 0.2, "perspective": 0.3}
    tool = effects.EFFECTS["text"]
    settings = dict(tool.settings.model_validate({**WORDS, **wide, **change}))
    with pytest.raises(UserError, match="Fix: a larger perspective"):
        tool.make(on, **settings)
    assert drawn == []


@pytest.mark.parametrize(
    "leaving", [{"to_scale": 2}, {"to_x": 0.4}, {"to_tilt_x": 30}, {"to_tilt_y": 10}]
)
def test_text_that_swings_past_the_viewer_as_it_leaves_is_refused(
    tmp_path, drawn, leaving
):
    on = canvas(tmp_path, start=0, end=60)
    wide = {"words": "A WIDE TITLE", "size": 0.2, "perspective": 0.3}
    near = wide | {"tilt_y": 10, "out_time": 0.5} | leaving
    tool = effects.EFFECTS["text"]

    def made(out_ease):
        settings = {**WORDS, **near, "out_ease": out_ease}
        tool.make(on, **dict(tool.settings.model_validate(settings)))

    made("linear")
    with pytest.raises(UserError, match="Fix: a larger perspective"):
        made({"settle": 0.5})


def test_small_tilted_words_and_wide_flat_ones_are_not_refused(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=60)
    make(on, tilt_y=80, depth=0.3)
    make(on, words="A WIDE TITLE", size=0.2, perspective=0.3)


def test_an_overshooting_curve_near_the_viewer_is_taken_as_before(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=60)
    curve = [0.34, 1.56, 0.64, 1]
    flying = {"from_scale": 0, "from_x": -1, "from_tilt_x": 60, "in_time": 0.3}
    make(on, words="HELLO", size=0.2, perspective=0.3, ease=curve, **flying)


def box_at(page, time):
    seek(page, time)
    return box_of(page)


def transform_at(page, time):
    seek(page, time)
    return page.eval_on_selector("#text", "(piece) => piece.style.transform")


SETTLING = {"ease": {"settle": 0.2}, "in_time": 1, "from_y": 0.2}


def test_a_settling_piece_passes_its_place_and_ends_exactly_on_it(chrome, drawn):
    page = opened(chrome, **SETTLING)
    tops = [box_at(page, frame / FPS)[1] for frame in range(31)]
    rest = box_at(page, LAST_FRAME)[1]
    page.close()
    assert min(tops) == pytest.approx(rest - 0.2 * 0.2 * 640, abs=2)
    assert tops[-1] == pytest.approx(rest, abs=0.01)


def test_a_fade_does_not_swing_with_a_settling_ease(chrome, drawn):
    page = opened(chrome, words="a", piece="word", **SETTLING)
    found = []
    for frame in range(31):
        seek(page, frame / FPS)
        found.append(opacities(page)[0])
    page.close()
    assert found == sorted(found)
    assert found[15] == pytest.approx(1 - 0.5**3, abs=0.01)


def test_a_plate_wipe_does_not_swing_with_a_settling_ease(chrome, drawn):
    settling = opened(chrome, plate="black", plate_in=1, ease={"settle": 0.5})
    eased_out = opened(chrome, plate="black", plate_in=1, ease="cubic-out")
    for time in (0.2, 0.5):
        seek(settling, time)
        seek(eased_out, time)
        assert clips(settling, ".plate") == clips(eased_out, ".plate")
    settling.close()
    eased_out.close()


@pytest.mark.parametrize(
    ("settings", "gone_half_way"),
    [
        ({"ease": "linear"}, 0.5),
        ({"ease": "linear", "out_ease": "cubic-in"}, 0.125),
        ({"ease": "linear", "out_ease": "cubic-out"}, 0.875),
        ({"ease": {"settle": 0.2}}, 0.125),
    ],
)
def test_out_ease_shapes_leaving_and_after_a_settle_it_is_cubic_in(
    chrome, drawn, settings, gone_half_way
):
    page = opened(chrome, out_time=1, to_y=0.2, **settings)
    moved = box_at(page, LAST_FRAME - 0.5)[1] - box_at(page, 0.5)[1]
    page.close()
    assert moved == pytest.approx(gone_half_way * 0.2 * 640, abs=2)


def test_with_trail_the_turn_arrives_after_the_position(chrome, drawn):
    page = opened(
        chrome, ease="linear", in_time=0.5, trail=0.5, from_y=0.2, from_turn=90
    )
    assert transform_at(page, 0.5) == "translate(0px, 0px) scale(1) rotate(90deg)"
    assert transform_at(page, 0.75) == "translate(0px, 0px) scale(1) rotate(45deg)"
    assert transform_at(page, 1) == "translate(0px, 0px) scale(1) rotate(0deg)"
    page.close()


def test_the_time_check_counts_trail_as_part_of_the_arrival(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=10)
    with pytest.raises(UserError, match="need 0.40 s"):
        make(on, in_time=0.2, trail=0.2)
    with pytest.raises(UserError, match=r"in_time \+ trail \+ out_time \(0\.20 s\)"):
        make(
            canvas(tmp_path, start=0, end=30),
            words="a b",
            piece="word",
            gap=0.15,
            in_time=0.1,
            trail=0.1,
            one_at_a_time=True,
        )


def test_motion_blur_with_motion_fps_is_refused(tmp_path, drawn):
    with pytest.raises(UserError, match="held pictures have no movement to blur"):
        make(canvas(tmp_path), motion_blur=0.5, motion_fps=12)


def blur_of(page, time):
    seek(page, time)
    return page.eval_on_selector(
        "#text",
        """(piece) => {
          const found = piece.style.filter.match(/url\\("#([^"]+)"\\)/);
          if (!found) { return null; }
          const blur = document.getElementById(found[1]).firstElementChild;
          return blur.getAttribute("stdDeviation").split(" ").map(Number);
        }""",
    )


SIDEWAYS = {"ease": "linear", "in_time": 1, "from_x": -0.5, "motion_blur": 0.5}
BLURRED_SIDEWAYS = 0.5 * 360 / FPS * 0.5 / 12**0.5


def test_a_piece_moving_sideways_gets_a_sideways_blur_only(chrome, drawn):
    page = opened(chrome, **SIDEWAYS)
    assert blur_of(page, 0.5) == pytest.approx([BLURRED_SIDEWAYS, 0], abs=0.01)
    assert blur_of(page, 1.5) is None
    page.close()


@pytest.mark.parametrize(
    "turned", [{"angle": 90}, {"from_turn": 90, "to_turn": 90, "trail": 9}]
)
def test_keyed_movement_is_blurred_along_the_pieces_own_axes(chrome, drawn, turned):
    across = keys((0, 0.2), (59, 0.8))
    page = opened(chrome, x=across, motion_blur=1, in_time=0.1, **turned)
    sideways, down = blur_of(page, 1)
    page.close()
    assert sideways == pytest.approx(0, abs=0.01) and down > 0.5


def test_a_piece_without_in_time_or_out_time_is_never_smeared_as_it_cuts(chrome, drawn):
    page = opened(
        chrome,
        words="one two three",
        piece="word",
        one_at_a_time=True,
        gap=0.3,
        delay=0.1,
        from_x=-0.5,
        to_x=0.5,
        motion_blur=1,
    )
    smeared = []
    for frame in range(60):
        seek(page, frame / FPS)
        filters = page.eval_on_selector_all(
            ".word", "(boxes) => boxes.map((box) => box.style.filter)"
        )
        smeared += [frame for found in filters if "url" in found]
    page.close()
    assert smeared == []


def test_a_key_that_jumps_is_not_blurred(chrome, drawn):
    jump = [
        {"at": START, "value": 0.2},
        {"at": START + 1, "value": 0.8, "ease": "hold"},
    ]
    page = opened(chrome, x=jump, motion_blur=1)
    assert [blur_of(page, frame / FPS) for frame in (29, 30, 31)] == [None] * 3
    page.close()


def test_tilted_letters_on_a_curve_are_blurred_along_their_own_way(chrome, drawn):
    page = opened(
        chrome,
        words="HHH",
        piece="letter",
        curve=180,
        tilt_y=5,
        from_y=0.5,
        in_time=1,
        ease="linear",
        fade=False,
        motion_blur=1,
    )
    seek(page, 0.5)
    found = page.eval_on_selector_all(
        "div",
        """(boxes) => boxes.map((box) => box.style.filter.match(/#(scene-motion[^"]+)/))
          .filter(Boolean)
          .map(([, name]) => document.getElementById(name).firstElementChild
            .getAttribute("stdDeviation").split(" ").map(Number))""",
    )
    page.close()
    down = 0.5 * 640 / FPS / 12**0.5
    upright, leaning = sorted(found)
    assert upright == pytest.approx([0, down], abs=0.25)
    assert leaning == pytest.approx([down * 3**0.5 / 2, down / 2], abs=0.25)


@pytest.mark.parametrize("tilted", [{}, {"tilt_y": 5}])
def test_the_blur_is_drawn_along_the_movement_and_not_across_it(chrome, drawn, tilted):
    found = []
    for motion_blur in (0, 1):
        settings = {**SIDEWAYS, "from_x": -1, "fade": False, **tilted}
        page = opened(chrome, words="I", **{**settings, "motion_blur": motion_blur})
        seek(page, 0.9)
        found.append(ink(page))
        page.close()
    (sharp_left, sharp_top, sharp_right, sharp_bottom), blurred = found
    left, top, right, bottom = blurred
    assert left < sharp_left - 2 and right > sharp_right + 2
    assert (top, bottom) == pytest.approx((sharp_top, sharp_bottom), abs=1)


def test_a_page_without_the_new_settings_has_no_blur_and_no_trail(chrome, drawn):
    page = opened(chrome, ease="cubic-out", in_time=1, from_x=-0.5, from_turn=30)
    seek(page, 0.5)
    assert page.query_selector("svg") is None
    assert page.eval_on_selector("#text", "(t) => t.style.filter") == "none"
    assert transform_at(page, 0.5) == "translate(-22.5px, 0px) scale(1) rotate(3.75deg)"
    page.close()


NEON = {"neon": "#ff0000", "neon_edge": 0.05, "neon_start": 1}


def neon_look(page, frame):
    seek(page, frame / FPS)
    glow = page.eval_on_selector("#where", "(box) => getComputedStyle(box).filter")
    return colour_of_text(page), glow


def test_neon_blinks_twice_and_then_stays_lit(chrome, drawn):
    page = opened(chrome, **NEON, delay=0.1)
    dark = "rgb(77, 0, 0)"
    lit = "rgb(255, 255, 255)"
    looks = [neon_look(page, frame) for frame in range(60)]
    is_lit = [colour == lit for colour, _ in looks]
    assert looks[0][0] == dark and "rgba(255, 0, 0, 0)" in looks[0][1]
    assert is_lit.index(True) == 20
    assert not any(is_lit[24:33]) and all(is_lit[33:])
    brighter = [colour not in (dark, lit) for colour, _ in looks]
    assert brighter.index(True) == 9
    assert len(set(looks[33:])) == 1 and "rgb(255, 0, 0)" in looks[33][1]
    page.close()


def test_neon_without_a_start_is_lit_from_its_delay(chrome, drawn):
    page = opened(chrome, **NEON | {"neon_start": 0}, delay=0.1)
    looks = [neon_look(page, frame) for frame in (2, 3, 59)]
    assert looks[0] != looks[1] == looks[2]
    page.close()


def test_neon_with_a_short_start_blinks_faster(chrome, drawn):
    page = opened(chrome, **NEON | {"neon_start": 0.5})
    is_lit = [neon_look(page, n)[0] == "rgb(255, 255, 255)" for n in range(30)]
    assert is_lit.index(True) == 9 and all(is_lit[15:])
    page.close()


def test_tilted_neon_keeps_its_glow(chrome, drawn):
    settings = {**SOLID, **NEON, "neon_start": 0, "tilt_y": 18}
    bare = extent(inked(shown(chrome, **settings, neon_glow=0)))
    glowing = extent(inked(shown(chrome, **settings)))
    assert glowing[1] < bare[1] and glowing[3] > bare[3]


def test_the_neon_edge_and_glow_grow_with_their_settings(chrome, drawn):
    def edge_and_reach(**settings):
        page = opened(chrome, **NEON | {"neon_start": 0} | settings)
        seek(page, 0)
        edge = page.eval_on_selector(
            "#text", "(box) => parseFloat(getComputedStyle(box).webkitTextStrokeWidth)"
        )
        glow = page.eval_on_selector("#where", "(box) => box.style.filter")
        page.close()
        return edge, float(glow.split("px")[-2].split()[-1])

    edge, reach = edge_and_reach()
    assert edge == pytest.approx(2 * 0.05 * 0.2 * 640, abs=1)
    assert edge_and_reach(neon_edge=0.1)[0] == pytest.approx(2 * edge, abs=1)
    assert edge_and_reach(neon_glow=2)[1] == pytest.approx(2 * reach, rel=0.01)


@pytest.mark.parametrize(
    "change",
    [
        {"glass": True},
        {"colour_to": "white"},
        {"outline": 0.02},
        {"shadow": 0.5},
        {"depth": 0.1},
        {"fill": False, "outline": 0.02},
    ],
)
def test_neon_refuses_what_draws_the_letters_otherwise(drawn, change):
    with pytest.raises(UserError, match=f"neon draws its own.*{next(iter(change))}"):
        effects.check("text", {**WORDS, **NEON, **change})


def test_neon_that_never_stays_lit_is_refused(tmp_path, drawn):
    on = canvas(tmp_path, start=0, end=31)
    make(on, **NEON)
    with pytest.raises(UserError, match=r"1\.10 s.*for 1\.00 s"):
        make(on, **NEON, delay=0.1)
    with pytest.raises(UserError, match=r"for 0\.80 s"):
        make(on, **NEON, out_time=0.2)
    with pytest.raises(UserError, match=r"for 0\.70 s"):
        make(on, **NEON, out_time=0.2, delay=0.1)


def boxes_of(page, selector):
    return page.eval_on_selector_all(
        selector,
        "(all) => all.map((a) => { const b = a.getBoundingClientRect();"
        " return {left: b.left, right: b.right, top: b.top, bottom: b.bottom}; })",
    )


def picture(page, time):
    seek(page, time)
    return decoded(page).astype(int)


def inked_columns(shown, box):
    return shown[:, int(box["left"]) + 3 : int(box["right"]) - 3, 3].max() > 40


@pytest.mark.parametrize("start", ["empty", "first"])
def test_rolling_slots_start_a_gap_apart_and_the_rest_stands_from_delay(
    chrome, drawn, start
):
    roll = {"through": "digits", "count": 3, "each": 0.2, "start": start}
    price = {"words": "$2.0", "piece": "letter", "gap": 0.5, "delay": 0.2}
    page = opened(chrome, **price, size=0.1, roll=roll)
    sign, two, dot, zero = boxes_of(page, "#text .inner")
    waiting = start == "first"
    backward = opened(chrome, **price, size=0.1, roll=roll, order="backward")
    first_turn = picture(backward, 0.3)
    assert [inked_columns(first_turn, box) for box in (sign, two, dot, zero)] == [
        True,
        waiting,
        True,
        True,
    ]
    backward.close()
    assert not picture(page, 0.1)[..., 3].any()
    early, later = picture(page, 0.3), picture(page, 0.65)
    assert [inked_columns(early, box) for box in (sign, two, zero)] == [
        True,
        True,
        waiting,
    ]
    assert inked_columns(later, zero) == waiting
    column = slice(int(zero["left"]) + 3, int(zero["right"]) - 3)
    assert (early[:, column] == later[:, column]).all()
    assert inked_columns(picture(page, 0.8), zero)
    page.close()


def test_every_value_stands_as_long_as_the_first(chrome, drawn):
    roll = {"through": ["3", "2"], "each": 0.2, "rest": 0.6, "start": "first"}
    page = opened(chrome, words="1", size=0.2, roll=roll)
    for arrives in (0, 0.2):
        stands = picture(page, arrives + 0.001)
        assert (picture(page, arrives + 0.119) == stands).all()
        assert (picture(page, arrives + 0.17) != stands).any()
    page.close()
    held = opened(
        chrome,
        words="1",
        size=0.2,
        motion_fps=10,
        roll={**roll, "each": 0.4, "rest": 0},
    )
    shown = {picture(held, frame / FPS).tobytes() for frame in range(12)}
    assert 3 <= len(shown) <= 5
    held.close()


@pytest.mark.parametrize("spacing", [-0.3, 0.4])
def test_a_passing_letter_stays_as_narrow_as_its_slot(chrome, drawn, spacing):
    roll = {"through": "letters", "count": 30}
    page = opened(chrome, words="I", piece="letter", spacing=spacing, roll=roll)
    [box] = boxes_of(page, "#text .inner")
    gap = page.evaluate(
        "parseFloat(getComputedStyle(document.querySelector('#text .inner'))"
        ".letterSpacing)"
    )
    for frame in range(4, 60, 4):
        inked = np.flatnonzero((picture(page, frame / FPS)[..., 3] > 40).any(axis=0))
        assert inked.size, frame
        assert inked[0] >= box["left"] - 1, frame
        assert inked[-1] <= box["right"] - gap + 1, frame
    page.close()


@pytest.mark.parametrize(
    "settings",
    [
        {"words": "fly home now", "roll": {"through": ["swim", "I"], "pieces": [1]}},
        {
            "words": "Tomorrow morning we all fly together to Rome",
            "size": 0.05,
            "align": "left",
            "roll": {"through": ["Oslo", "Lima"], "pieces": [8]},
        },
        {
            "words": "\u05d0\u05e0\u05d9 \u05e8\u05e5 \u05d4\u05d9\u05d5\u05dd",
            "roll": {
                "through": ["\u05d4\u05d5\u05dc\u05da", "\u05e9\u05d8"],
                "pieces": [2],
            },
        },
        {
            "words": "Next stop\nRome",
            "piece": "line",
            "align": "right",
            "angle": 20,
            "roll": {"through": ["Oslo", "Lima"], "pieces": [2]},
        },
        {
            "words": "I",
            "piece": "letter",
            "size": 0.2,
            "roll": {"through": ["W", "M"], "pieces": [1]},
        },
    ],
)
def test_each_value_that_stands_is_laid_out_as_plain_text_of_it(
    chrome, drawn, settings
):
    settings = {"piece": "word", "size": 0.06, **settings}
    rolled = settings["roll"]
    number = rolled["pieces"][0] - 1
    parts = re.split(r"(\s)", settings["words"])
    each, rest = 0.5, 0.6
    roll = {
        **rolled,
        "pieces": [number + 1],
        "each": each,
        "rest": rest,
        "start": "first",
    }
    page = opened(chrome, **{**settings, "roll": roll})
    final = "Rome" if settings["piece"] == "line" else parts[2 * number]
    for at, value in enumerate([*rolled["through"], final]):
        words = settings["words"].replace(final, value)
        plain = opened(
            chrome,
            **{k: v for k, v in settings.items() if k != "roll"} | {"words": words},
        )
        time = at * each + rest * each / 2 if at < len(rolled["through"]) else 1.9
        apart = np.abs(picture(page, time) - picture(plain, time))
        assert (apart > 40).sum() < 20, value
        plain.close()
    page.close()


ROLLED_SENTENCE = {
    "words": "Go Rome now",
    "piece": "word",
    "size": 0.07,
    "roll": {"through": ["Amsterdam"], "pieces": [2], "start": "first"},
}


@pytest.mark.parametrize(
    "settings",
    [
        {
            "words": "2026",
            "piece": "letter",
            "outline": 0.08,
            "shadow": 1,
            "roll": {"through": "digits", "bounce": 0.3},
        },
        {
            **ROLLED_SENTENCE,
            "outline": 0.08,
            "shadow": 1,
            "out_time": 0.3,
            "to_y": 0.1,
        },
        {**ROLLED_SENTENCE, "colour_to": "#ff0000", "shadow": 1},
        {
            "words": "Go to Rome",
            "piece": "word",
            "size": 0.05,
            "wrap": 0.1,
            "roll": {"through": ["Amsterdam"], "pieces": [3], "start": "first"},
        },
    ],
)
def test_a_landed_roll_is_plain_text_and_was_no_jump_before_it(chrome, drawn, settings):
    page = opened(chrome, **settings)
    plain = opened(chrome, **{k: v for k, v in settings.items() if k != "roll"})
    roll = rolling.Roll(**settings["roll"])
    landed = rolling.rolling_seconds(roll)
    for time in (landed + 0.1, LAST_FRAME - 0.15):
        assert (picture(page, time) == picture(plain, time)).all(), time
    just_before, swapped = picture(page, landed - 0.001), picture(page, landed)
    assert np.abs(just_before - swapped).max() <= 40
    page.close()
    plain.close()


def last_value(page, time):
    seek(page, time)
    return page.evaluate(
        "() => { const value = document.querySelector('#where > div:last-child')"
        ".children[1].firstChild;"
        " return new DOMMatrix(value.style.transform).m42; }"
    )


def inked_height(shown):
    rows = np.flatnonzero((shown[..., 3] > 128).any(axis=1))
    return rows[-1] - rows[0]


@pytest.mark.parametrize(
    ("way", "bounce", "space"),
    [("down", 0, 0.25), ("down", 0.5, 0.6), ("up", 0.5, 0.25)],
)
def test_the_last_value_joins_at_the_rolling_speed_passes_by_bounce_and_stops(
    chrome, drawn, way, bounce, space
):
    roll = {
        "through": "digits",
        "count": 2,
        "each": 0.1,
        "way": way,
        "bounce": bounce,
        "space": space,
    }
    page = opened(chrome, words="7", piece="letter", roll=roll)
    [box] = boxes_of(page, "#text .inner")
    step = box["bottom"] - box["top"] + space * 0.2 * 640
    ahead = 1 if way == "down" else -1
    before, join, after = (
        ahead * last_value(page, time) for time in (0.199, 0.2, 0.201)
    )
    assert join == pytest.approx(-step, abs=0.1)
    for moved in (join - before, after - join):
        assert moved == pytest.approx(step * 0.001 / 0.1, rel=0.05)
    places = [ahead * last_value(page, 0.2 + n * 0.004) for n in range(100)]
    assert max(places) == pytest.approx(bounce * step, abs=1)
    assert places[-1] == pytest.approx(0, abs=0.1)
    furthest = 0.2 + max(range(100), key=places.__getitem__) * 0.004
    assert inked_height(picture(page, furthest)) == pytest.approx(
        inked_height(picture(page, 1.9)), abs=1
    )
    page.close()


def test_the_values_of_a_line_leave_no_ink_on_the_other_lines(chrome, drawn):
    roll = {"through": ["gj", "Ty"], "pieces": [2], "each": 0.2, "bounce": 0.5}
    page = opened(
        chrome, words="Hg\nJy\nTg", piece="word", outline=0.05, shadow=1, roll=roll
    )
    first, _, third = boxes_of(page, "#text .word")
    top_of_the_third_letters = int(third["top"] + 0.15 * 0.2 * 640)
    rest = picture(page, 1.5)
    for frame in range(30):
        shown = picture(page, frame / FPS)
        for rows in (
            slice(0, int(first["bottom"])),
            slice(top_of_the_third_letters, 640),
        ):
            assert np.abs(shown[rows] - rest[rows]).max() <= 100
    page.close()


def shown_values(page):
    return page.eval_on_selector_all(
        "#where > div:last-child > div > *",
        "(all) => all.map((a) => { const b = a.getBoundingClientRect();"
        " return {left: b.left, right: b.right, middle: (b.top + b.bottom) / 2}; })",
    )


@pytest.mark.parametrize(
    ("words", "rolls", "rest", "near"),
    [
        ("Go Rome now", 2, 0, "left"),
        ("Rome now", 1, 0, "right"),
        ("\u05d0\u05e0\u05d9 \u05e8\u05e5 \u05d4\u05d9\u05d5\u05dd", 2, 0, "right"),
        ("Go Rome now", 2, 0.6, None),
    ],
)
def test_a_wide_value_never_meets_its_neighbours_which_move_only_with_a_roll(
    chrome, drawn, words, rolls, rest, near
):
    roll = {
        "through": ["Amsterdam", "I"] if rest else ["I", "Amsterdam"],
        "pieces": [rolls],
        "each": 0.3,
        "rest": rest,
        "land": 0.4,
    }
    page = opened(chrome, words=words, piece="word", size=0.07, roll=roll)
    step = (1.2 + 0.25) * 0.07 * 640
    neighbours, near_edges = [], []
    for frame in range(36):
        seek(page, frame / FPS)
        found = [
            box for n, box in enumerate(boxes_of(page, "#text .word"), 1) if n != rolls
        ]
        neighbours.append([box["left"] for box in found])
        values = shown_values(page)
        near_edges.append({round(value[near]) for value in values} if near else set())
        for value in values:
            for box in found:
                apart = value["right"] <= box["left"] or value["left"] >= box["right"]
                off_the_line = abs(value["middle"] - (box["top"] + box["bottom"]) / 2)
                assert apart or off_the_line > 0.6 * step, frame
    if rest:
        assert neighbours[12] != neighbours[0]
    else:
        assert all(left == neighbours[0] for left in neighbours[:18])
        assert len(set.union(*near_edges[:18])) == 1
    assert neighbours[-1] != neighbours[0]
    assert all(left == neighbours[-1] for left in neighbours[33:])
    page.close()


def sharpest_row_step(shown):
    return np.abs(np.diff(shown[..., 3], axis=0)).max()


def test_rolling_values_are_blurred_along_their_movement_and_faded_as_set(
    chrome, drawn
):
    seven = {"words": "7", "piece": "letter"}
    roll = {"through": "digits"}
    plain_rolled = opened(chrome, **seven, roll=roll)
    blurred = opened(chrome, **seven, roll=roll, motion_blur=0.5)
    assert sharpest_row_step(picture(plain_rolled, 0.2)) == 255
    assert sharpest_row_step(picture(blurred, 0.2)) < 60
    assert sharpest_row_step(picture(blurred, 0.64)) < 100
    sharp = opened(chrome, **seven, roll={**roll, "soft": 0})
    soft = opened(chrome, **seven, roll={**roll, "soft": 0.5})
    [box] = boxes_of(sharp, "#text .inner")
    top = int((box["top"] + box["bottom"]) / 2 - (1.2 + 0.25) * 0.2 * 640 / 2) + 1
    at_the_top_edge = [
        max(
            picture(page, frame / FPS)[top : top + 4, :, 3].max() for frame in range(12)
        )
        for page in (sharp, soft)
    ]
    assert at_the_top_edge[0] == 255 and at_the_top_edge[1] < 60
    keyed = [{"at": 0, "value": 0.2}, {"at": 2.3, "value": 0.8, "ease": "linear"}]
    standing = {**seven, "x": keyed, "roll": {"through": ["1"], "start": "first"}}
    widths = []
    for motion_blur in (0, 1):
        page = opened(chrome, **standing, motion_blur=motion_blur)
        shown = picture(page, 0.001)
        widths.append(np.flatnonzero(shown[..., 3].max(axis=0) > 8).size)
        page.close()
    assert widths[1] > widths[0] + 3
    for page in (plain_rolled, sharp, blurred, soft):
        page.close()


def test_the_digits_roll_where_chrome_counts_more_letters_than_python(chrome, drawn):
    words = "\u0905\u094d\u0915 26"
    roll = {"through": "digits"}
    page = opened(chrome, words=words, piece="letter", size=0.07, roll=roll)
    seek(page, 0.2)
    hidden = page.eval_on_selector_all(
        ".inner",
        "(all) => all.filter((a) => a.style.opacity === '0').map((a) => a.textContent)",
    )
    assert hidden == ["2", "6"]
    passing_of_the_two, passing_of_the_six = page.eval_on_selector_all(
        "#where > div:last-child > div:nth-child(odd)",
        "(all) => all.map((a) => a.textContent)",
    )
    assert passing_of_the_two != passing_of_the_six
    page.close()
