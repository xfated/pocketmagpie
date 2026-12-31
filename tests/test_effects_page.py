import re

import pytest
from helpers import ffmpeg
from playwright.sync_api import expect
from test_page import (
    OFF_THE_SIDE,
    address,
    browser,
    button,
    claude,
    new_page,
    page,
    sheet,
    visit,
    wait_for_in,
)

from pocketmagpie import effect_choices

__all__ = ["address", "browser", "claude", "new_page", "page"]

TILES_AT_A_TIME = 36
PLAYING = """() => [...document.querySelectorAll('#effects video')]
    .filter((video) => !video.paused).length"""


class Internet:
    def __init__(self, place):
        self.is_up = True
        self.still = place / "still.jpg"
        self.video = place / "video.mp4"
        colour = "color=c=teal:s=90x136:r=10:d=2"
        ffmpeg("-f", "lavfi", "-i", colour, "-frames:v", "1", self.still)
        ffmpeg("-f", "lavfi", "-i", colour, "-pix_fmt", "yuv420p", self.video)

    def answer(self, route):
        if not self.is_up:
            return route.fulfill(status=502, json={"error": "No internet"})
        is_still = route.request.url.endswith(".jpg")
        path = self.still if is_still else self.video
        kind = "image/jpeg" if is_still else "video/mp4"
        return route.fulfill(body=path.read_bytes(), content_type=kind)


@pytest.fixture
def internet(tmp_path):
    return Internet(tmp_path)


def show_effects(page, address, internet):
    page.route("**/effect-example/**", internet.answer)
    visit(page, address, "effects")
    expect(tiles(page)).to_have_count(TILES_AT_A_TIME)


def tiles(page):
    return page.locator("#effects .grid > li")


def liked(page):
    return page.get_by_role("region", name="Liked")


def heart(page, name):
    return button(page, f"Love {name}")


def thumb(page, name):
    return button(page, f"I don’t want {name}")


def find(page, words):
    page.get_by_role("searchbox", name="Find an effect").fill(words)


def answers():
    return {each.effect: each.choice for each in effect_choices.every()}


def answer(name, choice, condition="", video_types=(), guide="", *, own=False):
    effect_choices.choose(
        [name], choice, list(video_types), condition, guide, is_own_name=own
    )


def test_a_tap_is_saved_listed_in_liked_and_taken_back(page, address, internet):
    show_effects(page, address, internet)
    find(page, "flash")
    expect(liked(page)).to_contain_text("Nothing here yet")

    heart(page, "Flash").click()

    expect(page.locator("#effects .offer")).to_contain_text("You love Flash.")
    expect(liked(page).get_by_role("button", name="Flash")).to_be_visible()
    assert answers() == {"Flash": "liked"}
    page.reload()
    find(page, "flash")
    expect(heart(page, "Flash")).to_have_attribute("aria-pressed", "true")

    thumb(page, "Flash").click()

    expect(tiles(page).first).to_contain_text("Not for you")
    expect(heart(page, "Flash")).to_have_attribute("aria-pressed", "false")
    expect(liked(page)).to_contain_text("Nothing here yet")
    wait_for_in(page, lambda: answers() == {"Flash": "disliked"})
    thumb(page, "Flash").click()
    expect(tiles(page).first).not_to_contain_text("Not for you")
    wait_for_in(page, lambda: answers() == {})


def test_an_answer_with_words_is_never_lost_to_a_tap(page, address, internet):
    answer("Flash", "liked", "only on the beat")
    show_effects(page, address, internet)
    find(page, "flash")
    expect(liked(page)).to_contain_text("only on the beat")

    heart(page, "Flash").click()

    expect(sheet(page)).to_be_visible()
    [kept] = effect_choices.every()
    assert (kept.choice, kept.condition) == ("liked", "only on the beat")
    page.keyboard.press("Escape")
    expect(heart(page, "Flash")).to_be_focused()

    find(page, "whip")
    heart(page, "Whip").click()
    button(page, "Say when or why").click()
    expect(sheet(page)).to_be_visible()
    page.keyboard.press("Escape")
    expect(heart(page, "Whip")).to_be_focused()


def test_edit_removes_at_once_with_undo_and_asks_before_words_are_lost(
    page, address, internet
):
    answer("Flash", "liked")
    answer("Whip", "sometimes", "when the camera swings", ["Cinematic"])
    answer("Rounded frame", "liked")
    answer("My wobble", "liked", guide="The idea: it wobbles", own=True)
    answer("Blend", "disliked")
    show_effects(page, address, internet)
    for words in ("Transitions", "Your own", "No example yet", "It wobbles"):
        expect(liked(page)).to_contain_text(words)
    expect(liked(page)).to_contain_text("Only in Cinematic videos")
    expect(liked(page)).not_to_contain_text("Blend")

    button(page, "Edit liked effects").click()
    button(page, "Remove Flash").click()

    expect(page.locator("#effects .removed")).to_contain_text("Removed Flash.")
    expect(button(page, "Remove Flash")).to_have_count(0)
    wait_for_in(page, lambda: "Flash" not in answers())
    button(page, "Undo").click()
    expect(button(page, "Remove Flash")).to_be_visible()
    wait_for_in(page, lambda: answers().get("Flash") == "liked")

    button(page, "Remove Whip").click()
    expect(sheet(page)).to_contain_text("Its words and kinds of video go too.")
    button(sheet(page), "Keep it").click()
    assert answers()["Whip"] == "sometimes"
    button(page, "Remove Whip").click()
    button(sheet(page), "Remove").click()
    expect(sheet(page)).to_be_hidden()
    expect(button(page, "Remove Whip")).to_have_count(0)
    assert "Whip" not in answers()


def test_effects_are_found_by_words_kind_and_what_was_filmed(page, address, internet):
    show_effects(page, address, internet)
    button(page, "Show 36 more").click()
    expect(tiles(page)).to_have_count(2 * TILES_AT_A_TIME)
    expect(tiles(page).nth(TILES_AT_A_TIME).locator(".see-effect")).to_be_focused()
    names = page.locator("#effects .grid b")

    find(page, "negative whip")
    expect(names.first).to_have_text("Whip")
    find(page, "dissolve")
    expect(names.first).to_have_text("Blend")
    find(page, "zzzz")
    expect(page.locator("#effects")).to_contain_text("Nothing matches.")
    button(page, "Show all").click()
    expect(tiles(page)).to_have_count(TILES_AT_A_TIME)

    button(page, "Transitions").click()
    button(page, "Camera moves").click()
    expect(names.filter(has_text=re.compile("^Whip$"))).to_be_visible()
    expect(names.filter(has_text=re.compile("^Flash$"))).to_have_count(0)
    button(page, "Text").click()
    expect(button(page, "Camera moves")).to_have_count(0)
    page.get_by_label("Good for").select_option("food")
    expect(names.filter(has_text="Neon title")).to_be_visible()


def test_marks_follow_answers_given_elsewhere_without_redrawing_tiles(
    new_page, address, internet
):
    first, second = new_page(), new_page()
    show_effects(first, address, internet)
    show_effects(second, address, internet)
    find(first, "flash")
    find(second, "flash")
    shown = tiles(first).first.element_handle()

    heart(second, "Flash").click()

    expect(heart(first, "Flash")).to_have_attribute("aria-pressed", "true")
    assert shown.evaluate("tile => tile.isConnected")
    expect(first.get_by_role("searchbox")).to_have_value("flash")


def test_without_internet_effects_are_still_answered_and_examples_come_later(
    page, address, internet
):
    internet.is_up = False
    show_effects(page, address, internet)
    line = page.locator("#effects-offline")
    expect(line).to_contain_text("need the internet the first time")
    find(page, "flash")
    heart(page, "Flash").click()
    wait_for_in(page, lambda: answers() == {"Flash": "liked"})

    internet.is_up = True
    button(page, "Try again").click()

    expect(line).to_be_hidden()
    video = tiles(page).first.locator("video")
    expect(video).to_have_attribute("src", re.compile("/effect-example/"))
    expect(video).to_have_attribute("poster", re.compile(r"\.jpg$"))


def test_few_examples_play_and_none_behind_the_window_or_on_another_page(
    new_page, address, internet
):
    page = new_page(viewport={"width": 1280, "height": 1400})
    show_effects(page, address, internet)
    wait_for_in(page, lambda: page.evaluate(PLAYING) == 4)
    page.wait_for_timeout(500)
    assert page.evaluate(PLAYING) == 4

    tiles(page).first.locator(".see-effect").click()
    wait_for_in(page, lambda: page.evaluate(PLAYING) == 0)
    page.keyboard.press("Escape")
    wait_for_in(page, lambda: page.evaluate(PLAYING) == 4)

    page.goto(f"http://{address}/#home")
    wait_for_in(page, lambda: page.evaluate(PLAYING) == 0)


def test_with_less_motion_only_stills_are_shown(new_page, address, internet):
    page = new_page(reduced_motion="reduce")
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    show_effects(page, address, internet)

    expect(tiles(page).first.locator("img")).to_have_attribute("src", re.compile("jpg"))
    expect(page.locator("#effects video")).to_have_count(0)
    assert not [url for url in asked if url.endswith(".mp4")]


@pytest.mark.parametrize("width", [360, 390])
def test_effects_fit_a_narrow_window_with_the_tabs_in_one_row(
    new_page, address, internet, width
):
    answer("Flash", "liked")
    answer("Rounded frame", "liked")
    page = new_page(viewport={"width": width, "height": 740})
    show_effects(page, address, internet)
    page.evaluate("document.body.classList.remove('no-folder')")

    assert page.evaluate(OFF_THE_SIDE) == []
    tops = page.locator("#tabs a").evaluate_all(
        "links => links.map((link) => link.getBoundingClientRect().top)"
    )
    assert len(tops) == 6 and len(set(tops)) == 1
