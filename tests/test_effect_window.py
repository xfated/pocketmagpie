import re
from datetime import datetime

import pytest
from helpers import ffmpeg
from playwright.sync_api import expect
from test_page import PHONE, browser, button, new_page, page, sheet, visit, wait_for_in
from test_server import address
from test_talk import claude

from pocketmagpie import effect_choices, effect_examples, techniques

__all__ = ["address", "browser", "claude", "new_page", "page"]

GUIDE = "The idea: paper birds cross the sky. Draw three of them."


@pytest.fixture(autouse=True)
def example_files(tmp_path, monkeypatch):
    still, video = tmp_path / "example.jpg", tmp_path / "example.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=c=red:s=90x136", "-frames:v", "1", still)
    ffmpeg(
        "-f", "lavfi", "-i", "color=c=red:s=90x136:d=1", "-pix_fmt", "yuv420p", video
    )
    offline = []

    def kept(file):
        if offline:
            raise effect_examples.Unreachable("The internet can't be reached.")
        return still if file.endswith(".jpg") else video

    monkeypatch.setattr(effect_examples, "kept", kept)
    return offline


def fold(page, title):
    return page.locator("#style details").filter(
        has=page.locator("summary", has_text=title)
    )


def open_row(page, title, name):
    folded = fold(page, title)
    if folded.get_attribute("open") is None:
        folded.locator("summary").click()
    folded.get_by_role("button", name=re.compile(f"^{name}")).click()
    return sheet(page)


def answers():
    return {each.effect: each for each in effect_choices.every()}


def words_box(window):
    return window.locator("#effect-words")


def radio(window, name):
    return window.get_by_role("radio", name=name, exact=True)


def test_my_style_lists_answers_and_the_window_saves_a_changed_one(page, address):
    visit(page, address, "style")
    part = page.locator("#style .effects-part")
    expect(part).to_contain_text("Tap a heart on the Effects page, or tell Claude.")
    expect(part.get_by_role("link", name="Effects page")).to_have_attribute(
        "href", "#effects"
    )
    assert (
        part.get_by_role("link", name="See all effects").bounding_box()["height"] >= 44
    )
    expect(part.locator("details")).to_have_count(0)
    expect(part.get_by_role("link", name="See all effects")).to_have_attribute(
        "href", "#effects"
    )

    effect_choices.choose(["Flash"], "liked")
    effect_choices.choose(["Whip"], "disliked", condition="Too shaky")
    expect(part.locator("summary")).to_have_text(["You love (1)", "You don’t want (1)"])
    window = open_row(page, "You love", "Flash")
    expect(radio(window, "I love it")).to_be_checked()
    expect(window).to_contain_text("For every video")
    expect(window).to_contain_text("Good for")
    radio(window, "Only sometimes").check()
    expect(button(window, "Save")).to_be_disabled()
    words_box(window).fill("Only on beaches")

    effect_choices.choose(["Film burn"], "liked")
    expect(part.locator("summary").first).to_have_text("You love (2)")
    expect(words_box(window)).to_have_value("Only on beaches")

    radio(window, "I don’t want it").check()
    expect(words_box(window)).to_have_value("")
    words_box(window).fill("Hurts")
    radio(window, "Only sometimes").check()
    expect(words_box(window)).to_have_value("Only on beaches")

    button(window, "Change which videos it’s for").click()
    window.get_by_role("checkbox", name="Cinematic").check()
    button(window, "Save").click()
    expect(sheet(page)).to_be_hidden()
    expect(page.locator("#row-effect-flash")).to_be_focused()
    flash = answers()["Flash"]
    assert (flash.choice, flash.condition, flash.video_types) == (
        "sometimes",
        "Only on beaches",
        ["Cinematic"],
    )
    expect(fold(page, "Only sometimes")).to_contain_text("When: Only on beaches")
    expect(fold(page, "Only sometimes")).to_contain_text("Only in Cinematic videos")


def test_an_answer_changed_back_while_being_saved_can_still_be_saved(page, address):
    effect_choices.choose(["Flash"], "liked")
    held = []
    page.route("**/api/effects/answer", lambda route: held.append(route))
    visit(page, address, "style")
    window = open_row(page, "You love", "Flash")
    radio(window, "Only sometimes").check()
    words_box(window).fill("Only on beaches")
    button(window, "Save").click()
    wait_for_in(page, lambda: held)
    radio(window, "I love it").check()
    words_box(window).fill("")

    held.pop().continue_()

    wait_for_in(page, lambda: answers()["Flash"].choice == "sometimes")
    expect(button(window, "Save")).to_be_enabled()
    button(window, "Close").click()
    expect(fold(page, "Only sometimes")).to_contain_text("Flash")
    window = open_row(page, "Only sometimes", "Flash")
    expect(radio(window, "I love it")).to_be_checked()
    button(window, "Save").click()
    wait_for_in(page, lambda: held)
    held.pop().continue_()
    expect(sheet(page)).to_be_hidden()
    assert answers()["Flash"].choice == "liked"


def test_what_was_not_saved_comes_back_unless_the_answer_changed(page, address):
    effect_choices.choose(["Flash"], "liked", ["Night hikes"])
    visit(page, address, "style")
    window = open_row(page, "You love", "Flash")
    words_box(window).fill("Only when it is snappy")
    button(window, "Close").click()
    window = open_row(page, "You love", "Flash")
    expect(words_box(window)).to_have_value("Only when it is snappy")
    button(window, "Change which videos it’s for").click()
    expect(window.get_by_role("checkbox", name="Night hikes")).to_be_checked()
    button(window, "Close").click()

    effect_choices.choose(["Flash"], "liked", condition="Said to Claude")
    expect(fold(page, "You love")).to_contain_text("Said to Claude")
    window = open_row(page, "You love", "Flash")
    expect(words_box(window)).to_have_value("Said to Claude")


def test_an_own_effect_keeps_how_it_is_made_until_removed_after_a_question(
    page, address
):
    effect_choices.choose(["Paper birds"], "liked", guide=GUIDE, is_own_name=True)
    visit(page, address, "style")
    window = open_row(page, "You love", "Paper birds")
    window.get_by_text("How it’s made", exact=True).click()
    guide = window.get_by_role("textbox", name="How it’s made")
    expect(guide).to_have_value(GUIDE)
    guide.fill("")
    expect(button(window, "Save")).to_be_disabled()
    guide.fill("Draw five of them.")
    button(window, "Save").click()
    expect(sheet(page)).to_be_hidden()
    assert answers()["Paper birds"].guide == "Draw five of them."

    window = open_row(page, "You love", "Paper birds")
    expect(button(window, "Save")).to_be_hidden()
    words_box(window).fill("Only at dusk")
    button(window, "Remove my answer").click()
    expect(window).to_contain_text("Claude also forgets how it’s made.")
    expect(button(window, "Save")).to_be_hidden()
    button(window, "Keep it").click()
    expect(button(window, "Save")).to_be_visible()
    assert "Paper birds" in answers()
    button(window, "Remove my answer").click()
    button(window, "Remove").click()
    expect(sheet(page)).to_be_hidden()
    assert answers() == {}
    expect(page.locator("#style .effects-part")).to_contain_text("tell Claude")
    expect(page.get_by_role("link", name="See all effects")).to_be_focused()


def test_a_plain_answer_is_removed_without_a_question(page, address):
    effect_choices.choose(["Flash"], "liked")
    visit(page, address, "style")
    window = open_row(page, "You love", "Flash")

    button(window, "Remove my answer").click()

    expect(sheet(page)).to_be_hidden()
    assert answers() == {}


def test_a_saved_look_of_an_answer_is_shown_once_with_its_effect(page, address):
    techniques.folder().mkdir(parents=True, exist_ok=True)
    techniques.Technique(
        name="flash",
        about="A white blink",
        by="claude",
        at=datetime.now().astimezone(),
        length=1.5,
        shots=2,
        holes=[],
        fragment={"clips": []},
    ).save(techniques.folder() / "flash.json")
    effect_choices.choose(["Flash"], "liked")
    visit(page, address, "style")
    page.get_by_text("Looks to use again").click()
    expect(page.locator("#style-looks")).to_contain_text("with their effects")
    expect(page.locator("#style-looks button")).to_have_count(0)
    window = open_row(page, "You love", "Flash")
    button(window, "See the saved look").click()
    expect(window).to_contain_text("A white blink")
    button(window, "Delete this look").click()
    button(window, "Delete").click()
    expect(sheet(page)).to_be_hidden()
    assert techniques.names() == []


def test_the_window_plays_each_way_says_when_offline_and_fits_a_phone(
    new_page, address, example_files
):
    effect, way = next(
        (name, example.ways[0].name)
        for name, example in effect_examples.examples().items()
        if example.ways
    )
    effect_choices.choose([effect], "liked")
    page = new_page(viewport=PHONE)
    visit(page, address, "style")
    window = open_row(page, "You love", re.escape(effect))
    video = window.locator("video")
    usual = effect_examples.files(effect).video
    expect(video).to_have_attribute("src", f"/effect-example/{usual}")
    wait_for_in(page, lambda: video.evaluate("video => video.currentTime > 0"))
    window.get_by_role("group", name="Ways to use it").get_by_role(
        "button", name=re.compile(f"^{re.escape(way)}")
    ).click()
    other = effect_examples.files(effect, way).video
    expect(video).to_have_attribute("src", f"/effect-example/{other}")
    expect(words_box(window)).to_have_attribute("placeholder", f"Such as: only “{way}”")
    assert window.evaluate("box => box.scrollWidth <= box.clientWidth")

    example_files.append(True)
    window.get_by_role("group", name="Ways to use it").get_by_role(
        "button", name="Usual way"
    ).click()
    page.reload()
    window = open_row(page, "You love", re.escape(effect))
    expect(window).to_contain_text("needs the internet the first time")
    radio(window, "I don’t want it").check()
    button(window, "Save").click()
    expect(sheet(page)).to_be_hidden()
    assert answers()[effect].choice == "disliked"
