import hashlib
import io
import re
import urllib.error
import urllib.request

import pytest
from helpers import ffmpeg
from playwright.sync_api import expect
from test_effect_choices import keep_technique
from test_page import (
    OFF_THE_SIDE,
    address,
    browser,
    button,
    claude,
    new_page,
    page,
    sheet,
    trip,
    visit,
    wait_for_in,
)

from pocketmagpie import effect_choices, effect_examples
from pocketmagpie.effect_examples import Pinned

__all__ = ["address", "browser", "claude", "new_page", "page", "trip"]

TILES_AT_A_TIME = 36
PLAYING = """() => [...document.querySelectorAll('#effects video')]
    .filter((video) => !video.paused).length"""
READY_IN_VIEW = """() => [...document.querySelectorAll('#effects video')]
    .filter((video) => {
        const { top, bottom, height } = video.getBoundingClientRect();
        const shown = Math.min(bottom, innerHeight) - Math.max(top, 0);
        return video.getAttribute('src') && shown >= 0.35 * height;
    }).length"""
IN_VIEW = """(part) => {
    const { top, bottom } = part.getBoundingClientRect();
    return top >= 0 && bottom <= innerHeight;
}"""
TOP = "(part) => part.getBoundingClientRect().top"
UNCOVERED = """(part) => {
    const { x, y, width, height } = part.getBoundingClientRect();
    const found = document.elementFromPoint(x + width / 2, y + height / 2);
    return part.contains(found);
}"""
ABOVE_SAVE = """(part) => {
    const { top, bottom } = part.getBoundingClientRect();
    const sheet = document.querySelector('#sheet');
    const shown = sheet.querySelector('.more').getBoundingClientRect();
    const save = sheet.querySelector('.save-row').getBoundingClientRect();
    return top >= shown.top && bottom <= save.top;
}"""
NO_SCROLL_ANCHORS = "document.documentElement.style.overflowAnchor = 'none'"
CUT_TABS = """() => [...document.querySelectorAll('#tabs a')]
    .filter((link) => link.scrollWidth > link.clientWidth).map((link) => link.text)"""
TWO_FRAMES = "() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))"


def is_fetched_video(reply):
    return reply.url.endswith(".mp4") and reply.request.resource_type == "fetch"


class Internet:
    def __init__(self, place):
        self.still = place / "still.jpg"
        self.video = place / "video.mp4"
        colour = "color=c=teal:s=90x136:r=10:d=2"
        ffmpeg("-f", "lavfi", "-i", colour, "-frames:v", "1", self.still)
        ffmpeg("-f", "lavfi", "-i", colour, "-pix_fmt", "yuv420p", self.video)

    def body(self, url):
        return (self.still if url.endswith(".jpg") else self.video).read_bytes()

    def pin(self, name):
        body = self.body(name)
        return Pinned(len(body), hashlib.sha256(body).hexdigest())

    def answer(self, route):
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
    expect(liked(page)).to_have_count(0)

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
    expect(liked(page)).to_have_count(0)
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
    expect(button(page, "Remove Whip")).to_be_focused()
    wait_for_in(page, lambda: "Flash" not in answers())
    button(page, "Undo").click()
    expect(page.locator("#liked-heading")).to_be_focused()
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
    expect(names.filter(has_text="Glass title")).to_be_visible()
    page.get_by_label("Good for").select_option("food")
    expect(names.filter(has_text="Neon title")).to_be_visible()
    expect(names.filter(has_text="Glass title")).to_have_count(0)
    button(page, "All").click()
    find(page, "zoom")
    expect(names.first).to_have_text("Zoom through")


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


def test_only_the_internet_being_away_is_said_and_try_again_tries_at_once(
    page, address, internet, monkeypatch
):
    failure = [urllib.error.URLError("offline")]

    def urlopen(url, timeout):
        assert timeout <= 10
        if failure:
            raise failure[0]
        return io.BytesIO(internet.body(url))

    pins = {name: internet.pin(name) for name in effect_examples.pins()}
    monkeypatch.setattr(effect_examples, "pins", lambda: pins)
    monkeypatch.setattr(effect_examples, "_paused_until", 0.0)
    real = urllib.request.urlopen
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda url, timeout: (urlopen if "pocketmagpie.com" in str(url) else real)(
            url, timeout=timeout
        ),
    )
    visit(page, address, "effects")
    line = page.locator("#effects-offline")
    expect(line).to_contain_text("need the internet the first time")
    find(page, "flash")
    heart(page, "Flash").click()
    wait_for_in(page, lambda: answers() == {"Flash": "liked"})

    button(page, "Try again").click()

    expect(line).to_contain_text("Still can’t connect")
    expect(button(page, "Try again")).to_be_focused()

    failure.clear()
    button(page, "Try again").click()

    expect(line).to_be_hidden()
    expect(page.get_by_role("searchbox")).to_be_focused()
    video = tiles(page).first.locator("video")
    expect(video).to_have_attribute("src", re.compile("/effect-example/"))
    expect(video).to_have_attribute("poster", re.compile(r"\.jpg$"))

    failure.append(urllib.error.HTTPError("", 404, "gone", None, None))
    shown = page.locator("#effects .grid b").all_inner_texts()
    unseen = [name for name in effect_examples.examples() if name not in shown][-1]
    video_file = effect_examples.files(unseen).video
    with page.expect_response(f"**/effect-example/{video_file}") as missed:
        find(page, unseen)
    assert missed.value.status == 400
    expect(line).to_be_hidden()
    with page.expect_response(is_fetched_video) as looked_into:
        tiles(page).first.locator(".see-effect").click()
    looked_into.value.finished()
    page.evaluate(TWO_FRAMES)
    expect(sheet(page).get_by_text("needs the internet")).to_be_hidden()


def test_two_examples_are_fetched_at_a_time_stills_first_and_shown_when_found_again(
    page, address, internet
):
    held = []

    def hold(route):
        if route.request.resource_type != "fetch":
            return internet.answer(route)
        held.append(route)

    page.route("**/effect-example/**", hold)
    visit(page, address, "effects")
    wait_for_in(page, lambda: len(held) == 2)
    page.evaluate(TWO_FRAMES)
    assert [route.request.url[-4:] for route in held] == [".jpg", ".jpg"]

    find(page, "zzzz")
    for route in held[:2]:
        with page.expect_response(route.request.url):
            internet.answer(route)
    find(page, "")

    expect(tiles(page).first.locator("video")).to_have_attribute(
        "poster", re.compile("jpg")
    )


def test_an_example_the_app_did_not_answer_for_is_fetched_again(
    page, address, internet
):
    dropped = []

    def drop_the_first(route):
        if dropped or route.request.resource_type != "fetch":
            return internet.answer(route)
        dropped.append(route.request.url)
        return route.abort()

    page.route("**/effect-example/**", drop_the_first)
    visit(page, address, "effects")

    expect(tiles(page).first.locator("video")).to_have_attribute(
        "poster", re.compile("jpg")
    )
    assert dropped


def test_a_second_press_waits_for_the_first_to_be_saved(page, address, internet):
    held = []
    show_effects(page, address, internet)
    page.route("**/api/effects/tap", lambda route: held.append(route))
    find(page, "flash")

    heart(page, "Flash").click()
    heart(page, "Flash").click()
    wait_for_in(page, lambda: held)
    page.evaluate(TWO_FRAMES)

    assert len(held) == 1
    held[0].continue_()
    wait_for_in(page, lambda: len(held) == 2)
    held[1].continue_()
    wait_for_in(page, lambda: answers() == {})


def test_a_tap_the_app_refuses_says_so_in_view_and_changes_nothing(
    page, address, internet
):
    answer("Flash", "liked")
    answer("Whip", "liked")
    show_effects(page, address, internet)
    refused = {"status": 500, "json": {"error": "The answer couldn’t be saved."}}
    page.route("**/api/effects/tap", lambda route: route.fulfill(**refused))
    last = tiles(page).last.locator(".heart")
    last.scroll_into_view_if_needed()

    last.click()

    message = page.locator("#message")
    expect(message).to_have_text("The answer couldn’t be saved.")
    assert message.evaluate(IN_VIEW)
    expect(last).to_have_attribute("aria-pressed", "false")
    page.evaluate(TWO_FRAMES)
    expect(page.locator("#effects .offer")).to_have_count(0)
    button(page, "Edit liked effects").click()
    button(page, "Remove Whip").click()
    expect(message).to_be_visible()
    expect(button(page, "Remove Whip")).to_be_visible()
    expect(page.locator("#effects .removed")).to_be_empty()


@pytest.mark.parametrize("anchors", [True, False])
def test_the_pressed_heart_stays_where_it_is(new_page, address, internet, anchors):
    page = new_page(viewport={"width": 390, "height": 1400})
    show_effects(page, address, internet)
    if not anchors:
        page.evaluate(NO_SCROLL_ANCHORS)
    first, third = (tiles(page).nth(n).locator(".heart") for n in (0, 2))

    def stays(pressed, presses=1):
        pressed.scroll_into_view_if_needed()
        at = pressed.evaluate(TOP)
        box = pressed.bounding_box()
        with page.expect_response("**/api/effects/tap"):
            for _ in range(presses):
                page.mouse.click(box["x"] + 22, box["y"] + 22)
        for _ in range(2):
            with page.expect_response("**/api/effects"):
                pass
        if pressed.get_attribute("aria-pressed") == "true":
            tile = pressed.locator("xpath=ancestor::li[1]")
            expect(tile.locator(".offer")).to_be_visible()
        page.evaluate(TWO_FRAMES)
        assert abs(pressed.evaluate(TOP) - at) <= 1

    stays(first)
    expect(liked(page)).to_be_visible()
    stays(third)
    stays(third)
    page.evaluate("scrollTo(0, 0)")
    first.click()
    expect(liked(page)).to_have_count(0)
    intro = page.locator("#effects .learn-style").bounding_box()
    filters = page.locator("#effects .filter-row").bounding_box()
    assert filters["y"] - intro["y"] - intro["height"] < 24
    stays(third, presses=2)
    wait_for_in(page, lambda: answers() == {})

    if not anchors:
        tiles(page).nth(2).locator(".thumb-down").click()
        expect(page.locator("#effects .offer")).to_be_visible()
        scrolled = page.evaluate("scrollY")
        answer("Film burn", "liked")
        expect(liked(page)).to_be_visible()
        assert page.evaluate("scrollY") == scrolled


def test_an_earlier_name_that_is_disliked_only_rules_out_that_way(
    page, address, internet
):
    answer("Negative whip", "disliked")
    show_effects(page, address, internet)
    find(page, "negative whip")
    expect(tiles(page).first.locator(".heart")).to_have_attribute(
        "aria-pressed", "false"
    )
    expect(liked(page)).to_have_count(0)

    tiles(page).first.locator(".heart").click()

    window = sheet(page)
    expect(window.get_by_role("radio", checked=True)).to_have_count(0)
    expect(window).to_contain_text("Not: ")
    expect(button(window, "Save")).to_be_hidden()
    button(window, "Close").click()

    answer("Whip", "disliked")
    answer("Negative whip", "disliked")
    tiles(page).first.locator(".see-effect").click()

    expect(window.get_by_role("radio", name="I don’t want it")).to_be_checked()


def test_a_saved_look_without_a_guide_is_asked_about_before_it_is_forgotten(
    page, address, internet
):
    keep_technique("slow_door")
    answer("slow_door", "liked")
    answer("Flash", "liked")
    show_effects(page, address, internet)
    liked(page).get_by_role("button", name="Slow_door").click()
    button(sheet(page), "Remove my answer").click()
    expect(sheet(page)).to_contain_text("Remove your answer?")
    button(sheet(page), "Keep it").click()
    button(sheet(page), "Close").click()
    button(page, "Edit liked effects").click()

    button(page, "Remove Slow_door").click()

    expect(sheet(page)).to_contain_text("Claude will forget your answer about")
    expect(sheet(page)).not_to_contain_text("too.")
    button(sheet(page), "Remove").click()
    expect(sheet(page)).to_be_hidden()
    wait_for_in(page, lambda: answers() == {"Flash": "liked"})
    button(page, "Remove Flash").click()
    expect(page.locator("#effects .removed")).to_contain_text("Removed Flash.")
    expect(liked(page)).to_have_count(0)
    expect(page.get_by_role("searchbox")).to_be_focused()


@pytest.mark.parametrize(
    "width, height",
    [(1280, 800), (844, 390), (640, 400), (320, 568), (390, 844)],
)
def test_the_window_shows_the_effect_bigger_and_keeps_save_in_view(
    new_page, address, internet, width, height
):
    page = new_page(viewport={"width": width, "height": height})
    show_effects(page, address, internet)
    find(page, "flash")
    tile = tiles(page).first.locator(".picture").bounding_box()

    tiles(page).first.locator(".see-effect").click()

    window = sheet(page)
    video = window.locator("video").bounding_box()
    is_much_bigger = (width, height) in [(1280, 800), (640, 400), (320, 568)]
    assert video["width"] > (1.5 if is_much_bigger else 1.1) * tile["width"]
    if (width, height) == (1280, 800):
        assert 330 <= video["width"] <= 360
    expect(button(window, "Save")).to_be_hidden()
    question = window.get_by_role("group", name="Do you want it in your videos?")
    plain = window.locator(".effect-plain")
    assert plain.evaluate(TOP) < question.evaluate(TOP)
    words = window.locator("#effect-words")
    question.get_by_role("radio", name="Only sometimes").check()
    assert words.evaluate(ABOVE_SAVE)
    if height > 500:
        assert window.get_by_text("When do you want it?").evaluate(UNCOVERED)
    words.fill("Only on beaches")
    words.evaluate("box => box.blur()")
    words.evaluate(
        """box => {
            const part = box.closest('.more');
            const save = part.querySelector('.save-row').getBoundingClientRect();
            part.scrollTop += box.getBoundingClientRect().bottom - 30 - save.top;
        }"""
    )
    words.click(position={"x": 30, "y": 8})
    assert words.evaluate(ABOVE_SAVE)
    question.get_by_role("radio", name="I love it").check()
    button(window, "Change which videos it’s for").click()
    for part in (button(window, "Save"), button(window, "Close")):
        assert part.evaluate(IN_VIEW)
    assert window.evaluate("box => box.scrollWidth <= box.clientWidth")
    assert page.evaluate(OFF_THE_SIDE) == []

    page.route("**/api/effects/answer", lambda route: route.abort())
    window.locator(".more").evaluate("part => (part.scrollTop = part.scrollHeight)")
    button(window, "Save").click()

    expect(window.locator("#sheet-said")).to_contain_text("isn’t running")
    expect(button(window, "Save")).to_be_focused()
    assert question.get_by_role("radio", name="I don’t want it").evaluate(UNCOVERED)
    assert words.evaluate(ABOVE_SAVE)


def test_home_shows_one_example_on_the_way_to_effects(page, address, trip, internet):
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    page.route("**/effect-example/**", internet.answer)
    visit(page, address)
    still = page.locator("#home .stop[href='#effects'] img")

    expect(still).to_have_attribute("src", re.compile("/effect-example/.*jpg"))
    page.set_viewport_size({"width": 500, "height": 700})
    expect(still).to_be_visible()
    circle = page.locator("#home .stop[href='#effects'] i")
    assert still.bounding_box()["width"] >= circle.bounding_box()["width"] - 8
    stills = {url for url in asked if "/effect-example/" in url}
    assert len(stills) == 1

    page.unroute("**/effect-example/**")
    page.route("**/effect-example/**", lambda route: route.fulfill(status=503))
    with page.expect_response("**/effect-example/**"):
        page.reload()

    mark = page.locator("#home .stop[href='#effects'] .icon")
    expect(mark).to_be_visible()
    expect(still).to_be_hidden()
    assert mark.evaluate("part => getComputedStyle(part).color") == page.evaluate(
        "getComputedStyle(document.body).color"
    )


def test_few_examples_play_and_none_behind_the_window_or_on_another_page(
    new_page, address, internet
):
    page = new_page(viewport={"width": 1280, "height": 1400})
    show_effects(page, address, internet)
    wait_for_in(page, lambda: page.evaluate(READY_IN_VIEW) > 4)
    wait_for_in(page, lambda: page.evaluate(PLAYING) == 4)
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


@pytest.mark.parametrize("width", [320, 360, 381])
def test_effects_fit_a_narrow_window_with_tabs_big_enough_to_tap(
    new_page, address, trip, internet, width
):
    answer("Flash", "liked", condition="Only on beaches, never on people")
    answer("Rounded frame", "liked")
    answer("Whip", "liked")
    page = new_page(viewport={"width": width, "height": 740})
    show_effects(page, address, internet)
    expect(page.locator("#tabs")).to_be_visible()

    assert page.evaluate(OFF_THE_SIDE) == []
    tops = page.locator("#tabs a").evaluate_all(
        "links => links.map((link) => link.getBoundingClientRect().top)"
    )
    assert len(tops) == 7 and len(set(tops[:5])) == len(set(tops[5:])) == 1
    assert tops[5] > tops[0]
    assert page.evaluate(CUT_TABS) == []
    assert all(
        min(box["width"], box["height"]) >= 44
        for box in (tab.bounding_box() for tab in page.locator("#tabs a").all())
    )
    assert button(page, "All").bounding_box()["width"] >= 44
    noted, plain = (
        liked(page).locator("li").filter(has_text=name).bounding_box()["width"]
        for name in ("Flash", "Whip")
    )
    assert plain < 100
    assert noted > 130
    intro = page.get_by_text(
        "Tap a heart, and Claude uses it where it fits. Thumb down, and it leaves "
        "it out. Tap a picture to see it bigger."
    )
    expect(intro).to_be_hidden()
    effect_choices.forget("Flash")
    effect_choices.forget("Rounded frame")
    effect_choices.forget("Whip")
    expect(intro).to_be_visible()


def test_on_a_computer_the_search_is_beside_the_kinds(new_page, address, internet):
    page = new_page(viewport={"width": 1280, "height": 800})
    show_effects(page, address, internet)
    search = page.get_by_role("searchbox").bounding_box()
    kinds = page.get_by_role("group", name="Which kind to show").bounding_box()
    assert (
        search["y"] < kinds["y"] + kinds["height"] / 2 < search["y"] + search["height"]
    )
