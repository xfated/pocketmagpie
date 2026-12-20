import subprocess
from pathlib import Path

import cv2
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


def test_the_page_has_only_the_settings_as_data_with_the_words_escaped(drawn):
    words = '</script><b>&"q" __WIDTH__\u2028 \u00e9'
    settings = effects.check("text", {**WORDS, "words": words})
    html = drawing.page(settings, 360, 640, 30, 45)
    assert "://" not in html and "//" not in html.replace("</", "")
    assert html.count("<script") == 2 and html.count("</script>") == 2
    assert "\u2028" not in html and "<b>" not in html
    start = html.index('type="application/json">') + len('type="application/json">')
    assert (
        drawing.json.loads(html[start : html.index("</script>", start)])["words"]
        == words
    )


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


@pytest.fixture(scope="module")
def chrome():
    with (
        sync_playwright() as playwright,
        playwright.chromium.launch(channel="chrome", args=["--disable-gpu"]) as browser,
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
        (
            f"Hello {ARABIC_12} \u201c {ARABIC_3_5}",
            ["Hello", ARABIC_3_5, "\u201c", ARABIC_12],
        ),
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
