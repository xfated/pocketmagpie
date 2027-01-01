import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import pairwise

import pytest
from helpers import add_question_of, ffmpeg, pmag, save_a_used_song
from playwright.sync_api import expect, sync_playwright
from test_page_server import got
from test_server import (
    SYNTHETIC,
    add_reference_file,
    address,
    keep_pitches,
    wait_for,
)
from test_talk import claude

from pocketmagpie import (
    by_hand,
    cards,
    chat,
    colour,
    colour_choices,
    effect_choices,
    health,
    inbox,
    proxies,
    questions,
    recipes,
    scenes,
    server,
    talk,
    techniques,
    tools,
    used_songs,
    workflows,
)
from pocketmagpie.assemble import Clip, Head, Revision, load_revision
from pocketmagpie.comments import (
    add_comment,
    comments,
    describe,
    finish_comment,
    keep_comment,
    remove_comment,
)
from pocketmagpie.machines import cancel_render
from pocketmagpie.moments import add_moment
from pocketmagpie.notes import (
    brief,
    mark_changed_on_page,
    owner_notes,
    set_brief,
    set_note,
)
from pocketmagpie.picks import mark_dont_use, pick_rows, tick
from pocketmagpie.pitches import pitches
from pocketmagpie.project import ProjectSettings
from pocketmagpie.questions import changed_questions, withdraw_question
from pocketmagpie.render import Rendered, render
from pocketmagpie.scan import library, scan
from pocketmagpie.song import Bar, Song, Waveform
from pocketmagpie.state import (
    Brief,
    ColourChoice,
    Director,
    Folder,
    FolderSettings,
    UserError,
    open_folder,
)
from pocketmagpie.taste import add_taste, taste_rows
from pocketmagpie.variants import add_variant, variants
from pocketmagpie.vet import Vetting
from pocketmagpie.watch import ClipNotes, ClipResult

__all__ = ["address", "claude"]

FPS = 30
DRAFT_SECONDS = 4
FORMAT = "reels_vertical"
DRAFT = "trip-reels_vertical-r{}-draft-0123abcd.mp4"
PHONE = {"width": 390, "height": 844}

# app/app.js polls with exactly this 1000 ms wait; change both together.
FAST_POLL = """
const wait = window.setTimeout;
window.setTimeout = (run, ms, ...rest) => wait(run, ms === 1000 ? 50 : ms, ...rest);
"""
WATCH_THE_PAGE = """
window.broken = [];
document.addEventListener('securitypolicyviolation', (e) => broken.push(e.violatedDirective));
window.played = new Set();
document.addEventListener('play', (e) => played.add(e.target.ariaLabel), true);
"""


def video(path, size, seconds, hue=0):
    source = f"testsrc2=s={size}:r={FPS}:d={seconds},hue=h={hue}"
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", path)


def save_cut(folder, revision, lengths=(2, 2)):
    files = library(folder).files
    clips = [
        Clip(
            slot=n,
            shot=f"s{n}",
            file=files[(n - 1) % 2].id,
            **{"in": 0, "out": length},
            why=f"Shot {n} of cut {revision}",
        )
        for n, length in enumerate(lengths, 1)
    ]
    head = Head(alternative="a", revision=revision)
    edits = folder.artifacts / "edits"
    settings = ProjectSettings(formats=[FORMAT])
    facts = {"parent": None, "command": "assemble", "clips": clips}
    Revision(**head.model_dump(), **facts, settings=settings).save(
        edits / f"a/r{revision:04}.json"
    )
    head.save(edits / "head.json")


def save_what_was_seen(folder, words):
    [file, *_] = library(folder).files
    notes = ClipNotes(action_arc=words, camera="static", mood="calm")
    result = ClipResult(clip="c001", start=0, end=3, watched=True, notes=notes)
    result.save(folder.analysis / f"watch/{file.id}-0.000-3.000-local.json")


def make_trip(place):
    for n, name in enumerate(("a", "b", "c")):
        video(place / f"{name}.mp4", "160x90", 3, hue=110 * n)
    folder = open_folder(place)
    FolderSettings(presets={"proxy": {"long_edge": 160}}).save(
        folder.state / "folder.json"
    )
    scan(folder)
    proxies.make_proxies(folder)
    add_moment(folder, "c001", 0.5, 1.5, "sea,people", "", "A quiet start.")
    add_moment(folder, "c001", 1.5, 3, "sea", "", "Still quiet.")
    add_moment(folder, "c002", 1, 2, "sea", "", "Waves.")
    add_moment(folder, "c003", 1, 2, "food", "", "Noodles.")
    save_what_was_seen(folder, "We set off early.")
    save_cut(folder, 1)
    save_cut(folder, 2)
    for number in (1, 2):
        draft = folder.output / DRAFT.format(number)
        video(draft, "90x160", DRAFT_SECONDS, hue=90 * number)
        os.utime(draft, (number, number))
    add_reference_file(folder, "ref", DRAFT_SECONDS, added=1)
    beats = [n / 2 for n in range(2 * DRAFT_SECONDS)]
    bar = Bar(start=0, end=DRAFT_SECONDS, energy=0, band="low")
    Song(duration=DRAFT_SECONDS, beats=beats, downbeats=[0], bars=[bar]).save(
        folder.artifacts / "beats.json"
    )
    peaks = [0.5] * (10 * DRAFT_SECONDS)
    Waveform(peaks_per_second=10, peaks=peaks).save(folder.artifacts / "waveform.json")


@pytest.fixture
def trip(tmp_path, shared_template):
    made = shared_template("page-trip", lambda place: make_trip(place / "Trip"))
    shutil.copytree(made / "Trip", tmp_path / "Trip")
    return open_folder(tmp_path / "Trip")


@pytest.fixture(scope="module")
def browser():
    with (
        sync_playwright() as playwright,
        # No computer of CI has a graphics chip, and no test needs one.
        playwright.chromium.launch(channel="chrome", args=["--disable-gpu"]) as chrome,
    ):
        yield chrome


@pytest.fixture
def new_page(browser, address, claude):
    pages, contexts, errors, outside = [], [], [], []

    def open_page(**options):
        context = browser.new_context(**options)
        contexts.append(context)
        context.add_init_script(FAST_POLL + WATCH_THE_PAGE)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(error))
        page.on(
            "request",
            lambda request: (
                request.url.startswith((f"http://{address}/", "data:", "blob:"))
                or outside.append(request.url)
            ),
        )
        pages.append(page)
        return page

    yield open_page
    for page in pages:
        page.unroute_all(behavior="ignoreErrors")
    broken = [each for page in pages for each in page.evaluate("window.broken")]
    for context in contexts:
        context.close()
    assert (errors, broken, outside) == ([], [], [])


@pytest.fixture
def page(new_page):
    return new_page()


def visit(page, address, name="home", *, key=True):
    page.goto(f"http://{address}/{'#key=key' if key else ''}")
    page.goto(f"http://{address}/#{name}")


def button(place, name, **options):
    return place.get_by_role("button", name=name, exact=True, **options)


def sheet(page):
    return page.get_by_role("dialog")


def checkbox(place, name):
    return place.get_by_role("checkbox", name=name, exact=True)


def ticked(folder, clip):
    [row] = [row for row in pick_rows(folder).values() if row.clip == clip]
    return row.ticked


class Held:
    def __init__(self, page, pattern, *, answered=True):
        self.holding, self.routes, self.answered = False, [], answered
        page.route(pattern, self.answer)

    def answer(self, route):
        if not self.holding:
            return route.continue_()
        self.routes.append((route, route.fetch() if self.answered else None))

    def release(self):
        route, response = self.routes.pop(0)
        if response:
            route.fulfill(response=response)
        else:
            route.continue_()


START = "A quiet start is in the video"
WAVES = "Waves is in the video"


def test_a_tick_shows_at_once_is_saved_and_a_stale_answer_does_not_undo_it(
    page, address, trip
):
    visit(page, address, "scenes")
    box = checkbox(page, WAVES)
    expect(box).to_be_checked()
    stale = Held(page, "**/api/scenes")
    stale.holding = True
    wait_for_in(page, lambda: stale.routes)
    stale.holding = False
    saving = Held(page, "**/api/picks", answered=False)
    saving.holding = True

    box.click()

    expect(box).not_to_be_checked()
    assert ticked(trip, "c002")
    wait_for_in(page, lambda: saving.routes)
    with page.expect_response("**/api/scenes"):
        saving.release()
    wait_for_in(page, lambda: not ticked(trip, "c002"))
    with page.expect_response("**/api/scenes"):
        pass
    stale.holding = True
    wait_for_in(page, lambda: len(stale.routes) > 1)
    stale.release()
    page.wait_for_timeout(200)
    expect(box).not_to_be_checked()


def wait_for_in(page, check):
    """`wait_for` sleeps, and Playwright answers the page only while it waits itself."""
    for _ in range(250):
        if check():
            return
        page.wait_for_timeout(20)
    pytest.fail("That never happened.")


def test_a_tick_that_the_server_refuses_is_put_back(page, address, trip):
    visit(page, address, "scenes", key=False)
    checkbox(page, WAVES).click()
    expect(page.get_by_role("status").filter(has_text="can only look")).to_be_visible()
    expect(checkbox(page, WAVES)).to_be_checked()
    assert ticked(trip, "c002")


def test_a_group_folds_keeps_its_count_and_stays_folded_and_ticks_as_one(
    page, address, trip
):
    visit(page, address, "scenes")
    group = page.locator("#scenes section").filter(
        has=page.get_by_role("heading", name="sea")
    )
    expect(group).to_contain_text("2 of 2 in the video")

    checkbox(page, "All of sea in the video").click()
    expect(group).to_contain_text("0 of 2 in the video")
    wait_for_in(page, lambda: not ticked(trip, "c001") and not ticked(trip, "c002"))
    assert ticked(trip, "c003") is False

    button(page, "Fold sea").click()
    expect(checkbox(page, WAVES)).to_be_hidden()
    expect(group).to_contain_text("0 of 2 in the video")
    page.reload()
    expect(button(page, "Open sea")).to_be_visible()
    expect(group).to_contain_text("0 of 2 in the video")
    expect(checkbox(page, WAVES)).to_be_hidden()


def test_a_scene_marked_dont_use_is_shown_as_that_until_it_is_ticked(
    page, address, trip
):
    visit(page, address, "scenes")
    [second] = [file for file, row in pick_rows(trip).items() if row.clip == "c002"]
    filtered = button(page, "Don’t use")
    looks = page.get_by_role("button", name=re.compile("^Look at"))
    group = page.locator("#scenes section").filter(
        has=page.get_by_role("heading", name="sea")
    )
    unwanted = checkbox(page, f"{WAVES}, don’t use")
    in_the_video = checkbox(sheet(page), "In the video")
    expect(filtered).to_be_hidden()
    expect(page.locator("#scenes")).to_contain_text("Don’t want one? Open it.")

    button(page, "Look at Waves, a good moment").click()
    chip = button(sheet(page), "Don’t use this scene")
    saving = Held(page, "**/api/picks/dont-use", answered=False)
    saving.holding = True
    chip.click()
    expect(chip).to_have_attribute("aria-pressed", "true")
    expect(sheet(page)).to_contain_text("Claude won’t use it in this video.")
    in_the_video.check()
    expect(chip).to_have_attribute("aria-pressed", "false")
    wait_for_in(page, lambda: saving.routes)
    saving.holding = False
    with page.expect_response("**/api/picks"):
        saving.release()
    assert ticked(trip, "c002") and not pick_rows(trip)[second].dont_use
    chip.click()
    wait_for_in(page, lambda: pick_rows(trip)[second].dont_use)
    page.keyboard.press("Escape")

    tile = group.get_by_role("listitem").filter(
        has=button(page, "Look at Waves, a good moment, don’t use")
    )
    expect(unwanted).not_to_be_checked()
    expect(tile.locator("label")).to_have_text("", use_inner_text=True)
    expect(tile.get_by_title("Good moment")).to_be_hidden()
    tile.get_by_text("Don’t use", exact=True).click()
    expect(in_the_video).not_to_be_checked()
    page.keyboard.press("Escape")
    expect(group).to_contain_text("1 of 1 in the video")
    every = checkbox(page, "All of sea in the video")
    expect(every).to_be_checked()
    every.click()
    expect(group).to_contain_text("0 of 1 in the video")
    every.click()
    expect(group).to_contain_text("1 of 1 in the video")
    expect(tile).to_be_visible()

    for width in (320, 360, 390):
        page.set_viewport_size({"width": width, "height": 740})
        for name in ("All", "In video", "Good moments", "Don’t use"):
            assert button(page, name).bounding_box()["width"] >= 44, (width, name)

    button(page, "In video").click()
    button(page, "Look at A quiet start, a good moment").click()
    chip.click()
    page.keyboard.press("Escape")
    expect(button(page, "All")).to_be_focused()

    filtered.click()
    expect(looks).to_have_count(2)
    expect(page.locator("#scenes")).to_contain_text("Claude won’t use these.")
    expect(every).to_be_hidden()
    expect(group).not_to_contain_text("in the video", use_inner_text=True)
    unwanted.press("Space")
    expect(
        button(page, "Look at A quiet start, a good moment, don’t use")
    ).to_be_focused()
    wait_for_in(page, lambda: ticked(trip, "c002"))
    mark_dont_use(trip, ["c002"], True)
    expect(looks).to_have_count(2)
    checkbox(page, "A quiet start is in the video, don’t use").press("Space")
    expect(button(page, "Look at Waves, a good moment, don’t use")).to_be_focused()
    filtered.focus()
    tick(trip, ["c002"], True)
    expect(filtered).to_be_hidden()
    expect(button(page, "All")).to_be_focused()
    expect(looks).to_have_count(3)
    expect(checkbox(page, WAVES)).to_be_checked()


def test_two_chosen_tags_show_only_scenes_with_both(page, address, trip):
    visit(page, address, "scenes")
    tags = page.get_by_role("group", name="Find by tag")
    tags.get_by_role("button", name=re.compile("^sea")).click()
    expect(page.get_by_role("button", name=re.compile("^Look at"))).to_have_count(2)
    tags.get_by_role("button", name=re.compile("^people")).click()
    expect(page.get_by_role("button", name=re.compile("^Look at"))).to_have_count(1)
    expect(checkbox(page, START)).to_be_visible()


def open_start(page):
    page.get_by_role("button", name=re.compile("^Look at A quiet start")).click()
    return sheet(page)


def test_a_corrected_description_is_kept_over_refreshes_and_can_be_taken_back(
    page, address, trip
):
    visit(page, address, "scenes")
    scene = open_start(page)
    words = scene.get_by_label("What is this?")
    again = button(scene, "Use Claude’s words again")
    expect(words).to_have_value("We set off early.")
    expect(again).to_be_hidden()
    scene.get_by_text("What Claude saw").click()
    expect(scene.get_by_role("definition").first).to_have_text("We set off early.")

    words.fill("Grandpa's boat.")
    add_moment(trip, "c001", 2, 2.5, "lamp", "", "Then this.")
    expect(button(scene, "Remove the tag lamp")).to_be_visible()
    expect(words).to_have_value("Grandpa's boat.")
    button(scene, "Save").click()

    expect(again).to_be_visible()
    assert owner_notes(trip) == {"c001": "Grandpa's boat."}
    again.click()
    expect(words).to_have_value("We set off early.")
    expect(again).to_be_hidden()
    assert owner_notes(trip) == {}


def test_what_claude_ticked_is_said_and_can_be_undone_or_accepted(
    page, address, trip, pmag, monkeypatch
):
    def claude_unticks():
        monkeypatch.setenv("PMAG_ACTOR", "claude")
        assert pmag("picks", "untick", "c002").exit_code == 0
        monkeypatch.setenv("PMAG_ACTOR", "you-ui")

    claude_unticks()
    visit(page, address, "scenes")
    told = page.get_by_text("Claude changed 1 scene")
    expect(told).to_be_visible()
    expect(checkbox(page, WAVES)).not_to_be_checked()
    button(page, "Undo").click()
    expect(checkbox(page, WAVES)).to_be_checked()
    expect(told).to_be_hidden()

    claude_unticks()
    expect(told).to_be_visible()
    button(page, "OK").click()
    expect(told).to_be_hidden()
    cards = got(address, "/api/scenes")["scenes"]
    changed = [row["changed"] for card in cards for row in card["scenes"]]
    assert (ticked(trip, "c002"), set(changed)) == (False, {None})


def test_a_part_chosen_on_the_bar_is_saved(page, address, trip):
    visit(page, address, "scenes")
    scene = open_start(page)
    start = scene.get_by_role("slider", name="Where the part starts")
    start.hover()
    bar = start.locator("xpath=..").bounding_box()
    middle = bar["y"] + bar["height"] / 2

    def part():
        [row] = [row for row in pick_rows(trip).values() if row.clip == "c001"]
        return row.parts and row.parts[0]

    page.mouse.move(bar["x"] + bar["width"] * 0.25, middle)
    page.mouse.down()
    page.mouse.move(bar["x"] + bar["width"] * 0.75, middle, steps=4)
    page.mouse.up()
    wait_for_in(page, part)
    assert part() == pytest.approx((0.75, 2.25), abs=0.05)
    expect(scene).to_contain_text("Using 0:00 to 0:02 of 0:03")
    start.press("ArrowRight")
    wait_for_in(page, lambda: part()[0] > 1)
    assert part() == pytest.approx((1.25, 2.25), abs=0.05)


def colours_in_turn(path, *colours):
    path.parent.mkdir(parents=True, exist_ok=True)
    sources = [f"color={colour}:s=160x90:r={FPS}:d=5" for colour in colours]
    inputs = [word for source in sources for word in ("-f", "lavfi", "-i", source)]
    joined = f"concat=n={len(colours)}"
    ffmpeg(*inputs, "-filter_complex", joined, "-pix_fmt", "yuv420p", path)


def test_each_scene_of_a_clip_gets_a_tile_of_its_own_once_all_are_found(
    page, address, tmp_path, monkeypatch
):
    root = tmp_path / "Two"
    colours_in_turn(root / "a.mp4", "red", "blue", "green")
    colours_in_turn(root / "b.mp4", "green", "red")
    colours_in_turn(root / "broken.mp4", "red")
    folder = open_folder(root)
    scan(folder)
    proxies.make_proxies(folder)
    measure = scenes._measure
    may_go = {name: threading.Event() for name in ("a.mp4", "b.mp4", "c.mp4", "d.mp4")}

    def measure_and_wait(folder, file, path):
        if file.path == "broken.mp4":
            raise UserError("It is broken.")
        may_go[file.path].wait(20)
        measure(folder, file, path)

    monkeypatch.setattr(scenes, "_measure", measure_and_wait)
    looks = page.get_by_role("button", name=re.compile("^Look at"))
    asked = []
    page.on("request", lambda each: "/api/scenes/find" in each.url and asked.append(1))
    page.route(
        "**/api/scenes/find",
        lambda route: route.fulfill(status=500, json={"error": "No room."}),
        times=1,
    )

    page.clock.install()

    visit(page, address, "scenes")

    wait_for_in(page, lambda: asked)
    page.wait_for_timeout(500)
    assert len(asked) == 1
    page.clock.fast_forward("05:00")
    line = page.get_by_text("Finding the scenes in your clips.")
    expect(line).to_contain_text("0 of 3 are done. Tick a clip now to use all of it.")
    colours_in_turn(root / "c.mp4", "blue")
    scan(folder)
    proxies.make_proxies(folder)
    may_go["a.mp4"].set()
    expect(line).to_contain_text("1 of 4 are done.")
    page.reload()
    expect(line).to_contain_text("1 of 4 are done.")
    expect(looks).to_have_count(4)

    button(page, "Look at b.mp4").click()
    scene = sheet(page)
    player = scene.locator("video")
    end = scene.get_by_role("slider", name="Where the part ends")
    wait_for_in(page, lambda: time_of(player) > 0)
    player.evaluate("video => (video.pause(), (video.currentTime = 7))")
    may_go["b.mp4"].set()
    may_go["c.mp4"].set()
    expect(looks).to_have_count(7)
    expect(line).to_have_count(0)
    expect(end).to_have_attribute("aria-valuenow", "10.0")
    expect(scene).not_to_contain_text("0:00 to 0:05")
    expect(scene).not_to_contain_text("Your words count")
    assert time_of(player) == pytest.approx(7)
    page.keyboard.press("Escape")
    expect(button(page, "Look at b.mp4, 0:00 to 0:05")).to_be_focused()

    colours_in_turn(root / "d.mp4", "yellow")
    scan(folder)
    proxies.make_proxies(folder)
    expect(line).to_contain_text("3 of 5 are done.")
    expect(looks).to_have_count(8)
    may_go["d.mp4"].set()
    expect(line).to_have_count(0)

    first = checkbox(page, "a.mp4, 0:00 to 0:05 is in the video")
    second = checkbox(page, "a.mp4, 0:05 to 0:10 is in the video")
    look = button(page, "Look at a.mp4, 0:05 to 0:10")
    expect(look.locator("span")).to_have_text("0:05 to 0:10")
    expect(look.locator("small")).to_have_text("a.mp4")
    [a] = [file for file in library(folder).files if file.path == "a.mp4"]
    expect(look.locator("img")).to_have_attribute(
        "src", re.compile(rf"/still/{a.id}\b(?!@).*7\.5")
    )

    def rows():
        cards = got(address, "/api/scenes")["scenes"]
        [card] = [card for card in cards if card["id"] == a.id]
        return card["scenes"]

    second.click()
    wait_for_in(page, lambda: rows()[1]["ticked"])
    expect(second).to_be_checked()
    expect(first).not_to_be_checked()
    assert not rows()[0]["ticked"]

    look.click()
    expect(scene.get_by_role("heading")).to_have_text("0:05 to 0:10")
    expect(scene).to_contain_text("a.mp4")
    words = scene.get_by_label("What is this clip? Your words count for all 3 scenes.")
    words.fill("Half a description")
    wait_for_in(page, lambda: time_of(player) > 0)
    assert 5 <= time_of(player) < 10
    player.evaluate("""video => {
        video.latest = 0;
        video.addEventListener("timeupdate", () =>
            (video.latest = Math.max(video.latest, video.currentTime)));
        video.currentTime = 9.7;
    }""")
    wait_for_in(page, lambda: 5 <= time_of(player) < 7)
    assert player.evaluate("video => video.latest") < 11
    player.evaluate("video => video.play().then(() => (video.currentTime = 11))")
    wait_for_in(page, lambda: time_of(player) > 11.3)
    button(scene, "★ Good moment").click()
    wait_for_in(page, lambda: rows()[1]["good"])
    assert not rows()[0]["good"]

    start = scene.get_by_role("slider", name="Where the part starts")
    bar = start.locator("xpath=..").bounding_box()
    middle = bar["y"] + bar["height"] / 2
    page.mouse.move(bar["x"] + bar["width"] * 0.2, middle)
    page.mouse.down()
    page.mouse.move(bar["x"] + bar["width"] * 0.8, middle, steps=4)
    with page.expect_response("**/api/picks"):
        page.mouse.up()
    assert rows()[1]["parts"] == [pytest.approx((6, 9), abs=0.05)]
    for handle, key in ((start, "ArrowLeft"), (end, "ArrowRight")):
        for _ in range(3):
            with page.expect_response("**/api/picks"):
                handle.press(key)
    assert pick_rows(folder)[a.id].parts == [pytest.approx((5, 10))]
    assert [row["ticked"] for row in rows()] == [False, True, False]
    tick(folder, ["c001"], True, parts=[(5.5, 6.5), (8, 9)])
    expect(scene).to_contain_text("Using 0:05 to 0:06 and 0:08 to 0:09.")
    expect(end).to_have_attribute("aria-valuenow", "9.0")
    page.keyboard.press("Escape")
    using = "using 0:05 to 0:06 and 0:08 to 0:09"
    good = button(page, f"Look at a.mp4, 0:05 to 0:10, {using}, a good moment")
    expect(good.locator("span")).to_have_text("Using 0:05 to 0:06 and 0:08 to 0:09")
    button(page, "Look at a.mp4, 0:00 to 0:05").click()
    expect(scene.get_by_label("What is this clip?")).to_have_value("Half a description")
    page.keyboard.press("Escape")
    button(page, "Find or sort").click()
    search = page.get_by_role("searchbox", name="Find a scene")
    search.fill("0:10")
    expect(looks).to_have_count(3)
    search.fill(using)
    expect(looks).to_have_count(1)
    assert len(asked) == 4


def videos(page):
    return page.get_by_label(re.compile("^Your draft")), page.get_by_label(
        re.compile("^Your inspo video")
    )


def strip(page):
    return page.get_by_role("slider", name="Moment in the video")


def time_of(video):
    return video.evaluate("video => video.currentTime")


def on_frame(video, frame):
    expect(video).to_have_js_property("seeking", False)
    wait_for(lambda: time_of(video) == pytest.approx((frame + 0.5) / FPS, abs=1e-3))


def wait_for_the_page_to_be_drawn(page):
    page.evaluate(
        "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
    )


def watch(page, address, number=2):
    visit(page, address, "watch")
    draft, _ = videos(page)
    expect(draft).to_have_attribute("src", re.compile(f"-r{number}-draft-"))
    expect(draft).to_have_js_property("readyState", 4)
    return draft


def drag_by_mouse(page, box, to):
    y = box["y"] + 20
    page.mouse.move(box["x"] + box["width"] * 0.2, y)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] * to, y, steps=5)
    page.mouse.up()


def drag_by_finger(page, box, to):
    session = page.context.new_cdp_session(page)
    y = box["y"] + 20
    for kind, share in [("Start", 0.2), ("Move", 0.4), ("Move", to), ("End", None)]:
        points = (
            [] if share is None else [{"x": box["x"] + box["width"] * share, "y": y}]
        )
        session.send(
            "Input.dispatchTouchEvent", {"type": f"touch{kind}", "touchPoints": points}
        )
        page.wait_for_timeout(30)


@pytest.mark.parametrize("finger", [True, False], ids=["touch", "mouse"])
def test_dragging_the_timeline_moves_a_draft_and_inspo_that_never_played(
    new_page, address, trip, finger
):
    options = {"viewport": PHONE, "has_touch": True, "is_mobile": True}
    page = new_page(**(options if finger else {}))
    draft = watch(page, address)
    _, inspo = videos(page)
    expect(inspo).to_have_js_property("readyState", 4)
    assert page.evaluate("[...played]") == []

    (drag_by_finger if finger else drag_by_mouse)(
        page, strip(page).bounding_box(), 0.625
    )

    wait_for_in(page, lambda: time_of(draft) == pytest.approx(2.5, abs=0.1))
    wait_for_in(page, lambda: time_of(inspo) == pytest.approx(time_of(draft), abs=1e-3))
    expect(draft).to_have_js_property("paused", True)
    expect(inspo).to_have_js_property("paused", True)
    if finger:
        # A phone draws no picture for a video that has never played, and headless
        # Chrome does, so the play is what can be checked here.
        wait_for_in(page, lambda: len(page.evaluate("[...played]")) == 2)


def test_frames_beats_and_the_film_strip_move_the_video(page, address, trip):
    draft = watch(page, address)
    on_frame(draft, 0)
    page.keyboard.press(".")
    on_frame(draft, 1)
    page.keyboard.press(".")
    page.keyboard.press(",")
    on_frame(draft, 1)
    page.keyboard.press("ArrowRight")
    on_frame(draft, FPS // 2)

    page.keyboard.press("f")
    frames = page.get_by_role("region", name="Frame by frame")
    button(frames, "Forward one frame").click()
    on_frame(draft, FPS // 2 + 1)
    reel = button(frames, "Back one frame").locator("xpath=..").bounding_box()
    y = reel["y"] + reel["height"] / 4
    page.mouse.move(reel["x"] + reel["width"] * 0.7, y)
    page.mouse.down()
    page.mouse.move(reel["x"] + reel["width"] * 0.3, y, steps=8)
    page.mouse.up()
    wait_for_in(page, lambda: time_of(draft) > 0.6)
    expect(draft).to_have_js_property("seeking", False)
    frame = time_of(draft) * FPS - 0.5
    assert frame == pytest.approx(round(frame), abs=0.05)


def play_past(page, draft, second):
    page.keyboard.press("Space")
    wait_for_in(page, lambda: time_of(draft) > second)
    page.keyboard.press("Space")
    expect_paused(draft, True)


def note_box(page):
    return page.get_by_role("textbox", name="Your note")


def test_a_note_carries_its_moment_part_and_spot_on_a_letterboxed_video(
    page, address, trip
):
    draft = watch(page, address)
    words = note_box(page)

    def said():
        return [(c.text, c.start, c.end, c.revision) for c in comments(trip)]

    def add(text, total):
        words.fill(text)
        words.press("Enter")
        expect(words).to_have_value("")
        assert len(said()) == total

    page.keyboard.press("ArrowRight")
    on_frame(draft, FPS // 2)
    add("A moment", 1)
    words.focus()
    page.get_by_title("Tap to mark from here to a later moment").click()
    page.get_by_role("region", name="Your comment").get_by_role("heading").click()
    page.locator("body").press("ArrowRight")
    words.fill("A part")
    title = comment_section(page).get_by_role("heading")
    title.click()
    page.keyboard.press("Space")
    expect(title).to_contain_text("0:02")
    page.keyboard.press("Space")
    expect_paused(draft, True)
    marked_to = time_of(draft)
    add("A part", 2)
    assert said() == [
        ("A moment", pytest.approx(0.5, abs=0.03), None, 2),
        ("A part", pytest.approx(0.5, abs=0.03), pytest.approx(marked_to, abs=0.03), 2),
    ]

    expect(page.get_by_role("button", name="Make draft 3")).to_be_visible()
    draft.evaluate(
        """video => {
            video.parentElement.style.maxWidth = 'none';
            video.style.aspectRatio = '16 / 9';
        }"""
    )
    draft.scroll_into_view_if_needed()
    wait_for_the_page_to_be_drawn(page)
    box = draft.bounding_box()
    width = box["height"] * 90 / 160
    assert box["width"] > 1.5 * width
    left = (box["width"] - width) / 2
    draft.click(position={"x": left / 2, "y": box["height"] / 2})
    expect(words).not_to_be_focused()
    spot = {"x": left + width * 0.25, "y": box["height"] * 0.75}
    draft.click(position=spot)
    expect(words).to_be_focused()
    add("A spot", 3)
    third = comments(trip)[2]
    assert (third.x, third.y) == pytest.approx((0.25, 0.75), abs=0.01)
    assert third.format == FORMAT
    page.locator("#watch .notes li").filter(has_text="A spot").get_by_role(
        "button", name=re.compile("a spot$")
    ).click()
    pin = page.locator("#watch i.pin")
    expect(pin).to_have_count(1)
    box = draft.bounding_box()
    at = pin.bounding_box()
    assert at["x"] + at["width"] / 2 == pytest.approx(box["x"] + spot["x"], abs=2)
    assert at["y"] + at["height"] / 2 == pytest.approx(box["y"] + spot["y"], abs=2)


def save_a_cut_with_a_look(folder, revision, lengths=(2, 2)):
    save_cut(folder, revision, lengths)
    saved = folder.artifacts / f"edits/a/r{revision:04}.json"
    cut = Revision.model_validate_json(saved.read_text())
    cut.settings.grade.warmth = 0.4
    whole = {"from": 0, "to": DRAFT_SECONDS, "settings": {}}
    vignette = {"effect": "vignette", **whole}
    Revision.model_validate(cut.model_dump() | {"effects": [vignette]}).save(saved)


def comment_section(page):
    return page.get_by_role("region", name="Your comment")


def moment_rows(page):
    return page.get_by_role("group", name="What is in the video at this moment")


def row(page, name):
    return moment_rows(page).get_by_role("button", name=re.compile(f"^{name}"))


def rests_at(page, share):
    box = strip(page).bounding_box()
    page.mouse.click(box["x"] + box["width"] * share, box["y"] + 20)


def test_a_paused_moment_shows_what_is_in_it_and_a_note_names_the_part(
    page, address, trip
):
    save_a_cut_with_a_look(trip, 2)
    page.set_viewport_size({"width": 1000, "height": 900})
    page.route("**/api/layers?*", lambda route: route.abort(), times=1)
    draft = watch(page, address)
    words, section = note_box(page), comment_section(page)
    expect(section).to_contain_text("We can’t show what’s in this moment.")
    button(section, "Try again").click()
    rows = moment_rows(page).get_by_role("button")
    expect(rows).to_contain_text(["Clip", "Look"])
    expect(words).not_to_be_focused()
    beside = section.bounding_box()
    assert beside["x"] > draft.bounding_box()["x"] + draft.bounding_box()["width"]

    held_at = words.bounding_box()["y"]
    page.keyboard.press("Space")
    expect(moment_rows(page)).to_be_hidden()
    expect(section.get_by_role("button", name=re.compile("^Love"))).to_be_hidden()
    assert words.bounding_box()["y"] == held_at
    page.keyboard.press("Space")
    expect(rows.first).to_be_visible()
    rests_at(page, 0.2)

    words.fill("Too slow")
    row(page, "Clip").click()
    expect(rows).to_have_text([re.compile("^Clip"), "Swap this clip"])
    expect(words).to_have_attribute("placeholder", "What do you think of the clip?")
    rests_at(page, 0.7)
    expect(row(page, "Clip")).to_have_attribute("aria-pressed", "false")
    expect(words).to_have_value("Too slow")
    rests_at(page, 0.2)
    row(page, "Clip").click()
    page.reload()
    expect(words).to_have_value("Too slow")
    expect(row(page, "Clip")).to_have_attribute("aria-pressed", "true")
    section.get_by_role("button", name=re.compile("^Change this")).click()
    expect(section).to_contain_text("Noted. Press “Make draft 3” to see it")
    expect(row(page, "Clip")).to_contain_text("noted")

    section.get_by_role("button", name=re.compile("^Love this")).click()
    expect(section).to_contain_text("Saved. Claude learns from it")
    button(section, "Say why").click()
    words.fill("So calm")
    words.press("Enter")
    expect(page.locator("#watch .notes li")).to_have_count(2)
    expect(page.locator("#watch .notes li").filter(has_text="So calm")).to_be_visible()

    button(section, "Write a note on the whole video").click()
    expect(section.get_by_role("heading")).to_have_text("The whole video")
    words.press("Escape")
    page.keyboard.press("Escape")
    expect(section.get_by_role("heading")).to_contain_text("Paused at")
    button(section, "Write a note on the whole video").click()
    words.fill("More sea")
    words.press("Enter")
    expect(button(page, "Whole video")).to_be_visible()
    assert page.locator("#watch .dot").count() == 2
    saved = [(c.text, c.part, c.loved, c.start > 0) for c in comments(trip)]
    assert saved == [
        ("Too slow", "clips/1", False, True),
        ("So calm", None, True, True),
        ("More sea", "whole_video", False, False),
    ]

    noted = page.locator("#watch .notes li").filter(has_text="Too slow")
    button(noted, "0:00").click()
    expect(row(page, "Clip")).to_have_attribute("aria-pressed", "true")
    page.locator("#watch .notes li").filter(has_text="Too slow").get_by_role(
        "button", name=re.compile("^Edit")
    ).click()
    expect(words).to_have_value("Too slow")
    words.fill("Much too slow")
    page.route("**/api/comment", lambda route: route.abort(), times=1)
    words.press("Enter")
    expect(section).to_contain_text("PocketMagpie isn’t running.")
    expect(words).to_have_value("Much too slow")
    assert "Too slow" in [c.text for c in comments(trip)]
    button(section, "Save").click()
    expect(words).to_have_value("")
    expect(
        page.locator("#watch .notes li").filter(has_text="Much too slow")
    ).to_be_visible()
    wait_for_in(page, lambda: len(comments(trip)) == 3)
    assert [(c.text, c.part) for c in comments(trip)][-1] == (
        "Much too slow",
        "clips/1",
    )

    for width in (999, 390):
        page.set_viewport_size({"width": width, "height": 844})
        expect(rows.first).to_be_visible()
        wait_for_in(
            page,
            lambda: (
                section.bounding_box()["y"]
                > strip(page).bounding_box()["y"] + strip(page).bounding_box()["height"]
            ),
        )
        assert page.evaluate(OFF_THE_SIDE) == []
        page.evaluate("scrollTo(0, 0)")
        words.fill(f"At {width}")
        words.press("Enter")
        expect(section.get_by_text("Press “Make draft 3”")).to_be_in_viewport(ratio=1)


def pressed_row(page):
    return moment_rows(page).locator("[aria-pressed=true]")


def open_draft(page, number):
    page.get_by_role("button", name=re.compile("^Draft [0-9]")).click()
    sheet(page).get_by_role("button", name=re.compile(f"Draft {number}")).click()
    draft, _ = videos(page)
    expect(draft).to_have_attribute("src", re.compile(f"-r{number}-draft-"))


def test_typed_words_stay_about_what_they_were_until_the_person_moves_them(
    page, address, trip
):
    for number in (1, 2):
        save_a_cut_with_a_look(trip, number)
    add_comment(trip, "Look here", 3, revision=2, alternative="a")
    draft = watch(page, address)
    words, section = note_box(page), comment_section(page)
    title = section.get_by_role("heading")
    whole = button(section, "Write a note on the whole video")

    def send(total):
        words.press("Enter")
        expect(words).to_have_value("")
        wait_for_in(page, lambda: len(comments(trip)) == total)
        said = comments(trip)[-1]
        return said.revision, said.part, said.start

    rests_at(page, 0.2)
    row(page, "Clip").click()
    words.fill("Too slow")
    button(page.locator("#watch .notes"), "0:03").click()
    wait_for_in(page, lambda: time_of(draft) > 2.9)
    page.keyboard.press(",")
    play_past(page, draft, 3.1)
    expect(title).to_have_text("Your note on the clip, 0:00")
    expect(pressed_row(page)).to_have_count(0)
    open_draft(page, 1)
    expect(title).to_have_text("Your note on the clip, 0:00, on draft 2")
    open_draft(page, 2)
    expect(pressed_row(page)).to_have_text(re.compile("^Clip"))
    assert send(2) == (2, "clips/1", pytest.approx(0.8, abs=0.03))

    words.focus()
    button(section, "From here to…").click()
    rests_at(page, 0.4)
    words.fill("This stretch")
    button(page.locator("#watch .notes"), "0:03").click()
    wait_for_in(page, lambda: time_of(draft) > 2.9)
    page.keyboard.press(",")
    play_past(page, draft, 3.1)
    assert send(3) == (2, None, pytest.approx(0.8, abs=0.03))
    assert comments(trip)[-1].end == pytest.approx(1.6, abs=0.03)

    rests_at(page, 0.2)
    whole.click()
    words.fill("More sea")
    open_draft(page, 1)
    open_draft(page, 2)
    expect(title).to_have_text("The whole video")
    open_draft(page, 1)
    row(page, "Look").click()
    assert send(4) == (1, "look", pytest.approx(0.8, abs=0.03))

    words.fill("Here")
    open_draft(page, 2)
    whole.click()
    draft.click()
    assert send(5) == (2, None, pytest.approx(0.8, abs=0.03))
    assert comments(trip)[-1].x == pytest.approx(0.5, abs=0.02)

    row(page, "Clip").click()
    words.fill("While it plays")
    words.press("Escape")
    page.keyboard.press("Space")
    wait_for_in(page, lambda: time_of(draft) > 1.2)
    rests_at(page, 0.4)
    wait_for_in(page, lambda: time_of(draft) > 2.1)
    page.keyboard.press("Space")
    expect_paused(draft, True)
    expect(title).to_contain_text("Paused at 0:02")
    expect(pressed_row(page)).to_have_count(0)
    stopped_at = time_of(draft)
    page.reload()
    expect(title).to_contain_text("Paused at 0:02")
    assert send(6) == (2, None, pytest.approx(stopped_at, abs=0.03))

    rests_at(page, 0.9)
    words.fill("Near the end")
    words.press("Escape")
    page.keyboard.press("Space")
    wait_for_in(page, lambda: time_of(draft) > 3.9)
    expect(button(page, "Play")).to_be_visible()
    assert send(7) == (2, None, pytest.approx(3.6, abs=0.03))


def test_an_open_note_changes_only_by_what_is_done_to_it(page, address, trip):
    save_a_cut_with_a_look(trip, 2)
    about = {"revision": 2, "alternative": "a"}
    add_comment(trip, "Too warm", 0.5, part="settings/grade", **about)
    add_comment(trip, "Later", 3, **about)
    add_comment(trip, "All of this", 1, 2.5, **about)
    draft = watch(page, address)
    words, section = note_box(page), comment_section(page)
    title = section.get_by_role("heading")
    page.get_by_role("button", name="Edit the note: Colours, 0:00: Too warm").click()
    expect(title).to_have_text("Your note on the colours, 0:00")
    expect(words).to_have_value("Too warm")
    words.press("Escape")
    page.keyboard.press("Escape")
    expect(words).to_have_value("")

    page.get_by_role("button", name=re.compile("^Edit.*Too warm")).click()
    words.fill("Far too warm")
    page.get_by_role("button", name=re.compile("^Edit.*Later")).click()
    refusal = section.get_by_text("Save or cancel the note in the box first.")
    expect(refusal).to_be_in_viewport(ratio=1)
    expect(words).to_have_value("Far too warm")
    for _ in range(3):
        page.keyboard.press("Escape")
    button(page.locator("#watch .notes"), "0:03").click()
    wait_for_in(page, lambda: time_of(draft) > 2.9)
    page.keyboard.press("x")
    wait_for_in(page, lambda: len(comments(trip)) == 4)
    page.keyboard.press("k")
    wait_for_in(page, lambda: len(comments(trip)) == 5)
    open_draft(page, 1)
    open_draft(page, 2)
    page.reload()
    expect(title).to_have_text("Your note on the colours, 0:00")
    expect(words).to_have_value("Far too warm")
    expect(draft).to_have_js_property("readyState", 4)
    draft.click()
    button(section, "Save").click()
    expect(words).to_have_value("")
    page.get_by_role("button", name=re.compile("^Edit.*All of this")).click()
    words.fill("All of that")
    words.press("Enter")
    expect(words).to_have_value("")

    first, shot, kept, edited, longer = comments(trip)
    assert first.text == "Later"
    assert (longer.text, longer.start, longer.end) == ("All of that", 1, 2.5)
    assert (shot.text, shot.start, shot.end, shot.part) == ("Take this out", 2, 4, None)
    assert (kept.text, kept.start > 2.9, kept.liked) == ("Keep this bit", True, True)
    assert (edited.text, edited.part) == ("Far too warm", "settings/grade")
    assert edited.x == pytest.approx(0.5, abs=0.02)


def test_love_is_said_once_and_can_be_taken_back(page, address, trip):
    save_a_cut_with_a_look(trip, 2)
    watch(page, address)
    section = comment_section(page)
    love = section.get_by_role("button", name=re.compile("^Love this"))
    saving = Held(page, "**/api/comment", answered=False)
    saving.holding = True
    row(page, "Clip").click()
    love.dblclick()
    wait_for_in(page, lambda: saving.routes)
    expect(note_box(page)).to_have_js_property("readOnly", True)
    love.press("Enter")
    saving.release()
    saving.holding = False
    expect(section).to_contain_text("Saved. Claude learns from it")
    row(page, "Clip").click()
    expect(section).to_contain_text("You love this")
    expect(love).to_be_hidden()
    assert [(each.part, each.loved) for each in comments(trip)] == [("clips/1", True)]

    take_back = button(section, "Take your heart back")
    stale = Held(page, "**/api/review*")
    stale.holding = True
    wait_for_in(page, lambda: stale.routes)
    stale.holding = False
    newer = Held(page, "**/api/folder", answered=False)
    newer.holding = True
    take_back.click()
    expect(love).to_be_focused()
    with page.expect_response("**/api/review*"):
        stale.release()
    wait_for_in(page, lambda: newer.routes)
    page.wait_for_timeout(200)
    expect(love).to_be_visible()
    expect(love).to_be_focused()
    newer.holding = False
    newer.release()
    assert comments(trip) == []

    words, loved = note_box(page), section.get_by_text("You love this", exact=True)
    rests_at(page, 0.4)
    love.click()
    expect(section).to_contain_text("Saved.")
    rests_at(page, 0.1)
    row(page, "Clip").click()
    expect(loved).to_be_visible()
    words.fill("So calm")
    expect(loved).to_be_hidden()
    love.click()
    expect(words).to_have_value("")
    assert [each.text for each in comments(trip)] == ["Love this", "So calm"]
    expect(page.locator("#watch .notes li")).to_have_count(2)
    row(page, "Clip").click()
    take_back.click()
    expect(take_back).to_be_hidden()
    expect(loved).to_be_visible()
    assert [each.text for each in comments(trip)] == ["So calm"]

    row(page, "Clip").click()
    love.press("Enter")
    expect(loved).to_be_visible()
    expect(section.locator(":focus")).to_have_count(1)


class LookPictures:
    def __init__(self, page, tmp_path):
        picture = tmp_path / "look.jpg"
        ffmpeg("-f", "lavfi", "-i", "color=red:s=90x160", "-frames:v", "1", picture)
        self.asked, self.kept, self.refusal = [], [], None
        page.route("**/sheet/*", lambda route: route.fulfill(path=picture))
        page.route("**/api/look?*", self.answer)

    def answer(self, route):
        shot = int(re.search(r"shot=(\d+)", route.request.url)[1])
        self.asked.append(shot)
        if self.refusal:
            return route.fulfill(status=400, json={"error": self.refusal})
        self.kept.append((shot, route))

    def arrive(self, wanted):
        [route] = [route for shot, route in self.kept if shot == wanted]
        names = {half: f"shot{wanted}-{half}.jpg" for half in ("without", "with")}
        route.fulfill(json=names)


def test_the_look_is_compared_at_once_for_the_shot_that_is_paused(
    page, address, trip, tmp_path
):
    save_a_cut_with_a_look(trip, 2, lengths=(1, 1, 1, 1))
    pictures = LookPictures(page, tmp_path)
    (trip.output / DRAFT.format(2)).unlink()
    video(trip.output / DRAFT.format(2), "160x90", DRAFT_SECONDS)
    draft = watch(page, address)
    for width, is_beside in ((1279, False), (1280, True)):
        page.set_viewport_size({"width": width, "height": 720})
        wait_for_in(
            page,
            lambda beside=is_beside: (
                (
                    comment_section(page).bounding_box()["x"]
                    > draft.bounding_box()["x"] + draft.bounding_box()["width"]
                )
                is beside
            ),
        )
    comparison = page.get_by_role("group", name="Before and after")
    line = comparison.get_by_role("slider", name="Slide between before and after")
    rows = moment_rows(page).get_by_role("button")
    row(page, "Look").click()
    expect(comparison).to_contain_text("Loading before and after…")
    caption = comparison.get_by_text("Slide to compare.")
    expect(caption).to_be_hidden()
    height = comparison.bounding_box()["height"]
    wait_for_in(page, lambda: pictures.asked == [1])
    pictures.arrive(1)
    expect(line).to_have_value("50")
    expect(caption).to_be_visible()
    assert comparison.bounding_box()["height"] == pytest.approx(height, abs=1)
    page.wait_for_function(
        "() => [...document.querySelectorAll('.sliding img')].every((i) => i.complete && i.naturalWidth)"
    )

    line.click()
    page.keyboard.press(".")
    on_frame(draft, 1)
    was_at = time_of(draft)
    for _ in range(3):
        page.keyboard.press("ArrowLeft")
    expect(line).to_have_value("47")
    assert time_of(draft) == was_at
    add_comment(trip, "From elsewhere", 0.5, revision=2, alternative="a", part="look")
    expect(page.locator("#watch .notes li")).to_have_count(1)
    expect(line).to_be_focused()
    expect(line).to_have_value("47")

    small = line.bounding_box()
    button(comparison, "See bigger").click()
    enlarged = sheet(page).get_by_role("slider")
    expect(enlarged).to_have_value("50")
    expect(enlarged).to_be_in_viewport(ratio=1)
    assert enlarged.bounding_box()["height"] > 1.3 * small["height"]
    expect(sheet(page).get_by_text("Slide to compare.")).to_be_in_viewport()
    page.keyboard.press("Escape")
    expect(sheet(page)).to_be_hidden()
    expect(button(comparison, "See bigger")).to_be_focused()

    row(page, "Darker edges").click()
    expect(row(page, "Darker edges")).to_have_attribute("aria-pressed", "true")
    expect(comparison).to_be_visible()
    line.focus()
    page.keyboard.press("Escape")
    expect(row(page, "Look")).to_be_focused()
    page.keyboard.press("c")
    page.keyboard.press("Escape")
    expect(row(page, "Look")).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Escape")
    expect(comparison).to_be_hidden()
    expect(rows).to_have_count(2)

    row(page, "Look").click()
    rests_at(page, 0.375)
    wait_for_in(page, lambda: pictures.asked == [1, 2])
    page.evaluate(
        """for (const _ of [1, 2]) document.body.dispatchEvent(
            new KeyboardEvent('keydown', { key: ']', bubbles: true }))"""
    )
    wait_for_in(page, lambda: pictures.asked == [1, 2, 4])
    pictures.arrive(2)
    page.wait_for_timeout(200)
    expect(comparison.get_by_text("Loading before and after…")).to_be_visible()
    pictures.arrive(4)
    expect(comparison.locator("img").first).to_have_attribute(
        "src", re.compile("shot4-with")
    )

    pictures.refusal = "A video is being made. Fix: try again when it is done"
    page.keyboard.press("[")
    expect(comparison).to_contain_text("A video is being made.")
    expect(comparison).not_to_contain_text("Fix")
    pictures.refusal = None
    button(comparison, "Try again").click()
    wait_for_in(page, lambda: pictures.kept[-1][0] == 3)
    pictures.arrive(3)
    expect(line).to_be_focused()


def test_a_note_started_by_accident_is_cancelled(page, address, trip):
    draft = watch(page, address)
    words, pin = note_box(page), page.locator("#watch i.pin")
    draft.click()
    expect(pin).to_have_count(1)
    expect(words).to_be_in_viewport(ratio=1)
    words.fill("Not this")
    button(page, "Cancel this note").click()
    expect(pin).to_have_count(0)
    expect(words).to_have_value("")
    expect(button(page, "Cancel this note")).to_be_hidden()
    page.reload()
    expect(words).to_have_value("")
    expect(draft).to_have_js_property("readyState", 4)

    draft.click()
    expect(pin).to_have_count(1)
    page.get_by_role("region", name="Your comment").get_by_role("heading").click()
    expect(pin).to_have_count(0)
    expect(button(page, "Cancel this note")).to_be_hidden()
    assert not comments(trip)


def test_the_draft_fills_the_screen_where_a_press_plays_it(page, address, trip):
    draft = watch(page, address)
    small = draft.bounding_box()["height"]
    button(page, "Full screen").click()
    expect(button(page, "Leave full screen")).to_be_visible()
    page.wait_for_function(
        "small => document.querySelector('#watch .mine video').clientHeight > small",
        arg=small * 1.3,
    )
    expect(button(page, "Play")).to_be_in_viewport(ratio=1)
    draft.click()
    expect(button(page, "Pause")).to_be_visible()
    draft.click()
    expect(button(page, "Play")).to_be_visible()
    expect(page.locator("#watch i.pin")).to_have_count(0)

    page.keyboard.press("c")
    expect(note_box(page)).to_be_focused()
    assert page.evaluate("document.fullscreenElement") is None
    note_box(page).press("Escape")
    page.keyboard.press("l")
    expect(button(page, "Leave full screen")).to_be_visible()
    page.keyboard.press("l")
    expect(button(page, "Full screen")).to_be_visible()


def test_only_the_open_drafts_notes_are_listed_and_words_survive_the_switch(
    page, address, trip
):
    add_comment(trip, "On the first", 0.5, revision=1, alternative="a")
    add_comment(trip, "On the second", 1, revision=2, alternative="a")
    add_comment(trip, "Already fixed", 1.5, revision=1, alternative="a", part="clips/1")
    finish_comment(trip, 3, "Cut it")
    draft = watch(page, address)
    notes = page.locator("#watch li p")
    expect(notes).to_contain_text(["On the second", "Already fixed"])
    expect(notes).to_have_count(2)
    fixed = page.locator("#watch .notes li").filter(has_text="Already fixed")
    button(fixed, "0:01").click()
    wait_for_in(page, lambda: time_of(draft) > 1.4)
    expect(row(page, "Clip")).to_have_attribute("aria-pressed", "false")
    note_box(page).fill("Half a thought")

    page.get_by_role("button", name=re.compile("^Draft 2")).click()
    sheet(page).get_by_role("button", name=re.compile("Draft 1")).click()

    expect(draft).to_have_attribute("src", re.compile("-r1-draft-"))
    expect(notes).to_contain_text(["On the first", "Already fixed"])
    expect(notes).to_have_count(2)
    expect(page.locator("#watch")).to_contain_text("Cut it")
    expect(note_box(page)).to_have_value("Half a thought")
    note_box(page).press("Escape")
    expect(note_box(page)).not_to_be_focused()
    expect(note_box(page)).to_have_value("Half a thought")
    button(page, "Open again").click()
    expect(page.locator("#watch")).not_to_contain_text("Cut it")
    assert comments(trip)[0].done is None


def test_a_late_answer_for_the_draft_left_behind_is_ignored(page, address, trip):
    draft = watch(page, address)
    late = Held(page, re.compile("/api/review"))
    late.holding = True
    wait_for_in(page, lambda: late.routes)
    late.holding = False
    page.goto(f"http://{address}/#watch/{DRAFT.format(1)}")
    expect(draft).to_have_attribute("src", re.compile("-r1-draft-"))
    late.holding = True
    wait_for_in(page, lambda: len(late.routes) > 1)
    late.release()
    page.wait_for_timeout(200)
    assert "-r1-draft-" in draft.get_attribute("src")


def test_shortcuts_do_nothing_while_typing_composing_or_with_a_sheet_open(
    page, address, trip
):
    draft = watch(page, address)
    on_frame(draft, 0)
    frames = page.get_by_role("region", name="Frame by frame")

    def nothing_happened():
        page.wait_for_timeout(150)
        assert time_of(draft) == pytest.approx(0.5 / FPS, abs=1e-3)
        expect(draft).to_have_js_property("paused", True)
        expect(frames).to_be_hidden()

    note_box(page).press_sequentially("f . ")
    nothing_happened()
    note_box(page).blur()
    page.evaluate(
        """for (const key of ['.', 'f', ' ']) document.body.dispatchEvent(
            new KeyboardEvent('keydown', { key, isComposing: true, bubbles: true }))"""
    )
    nothing_happened()
    page.keyboard.press("?")
    expect(sheet(page)).to_contain_text("Shortcuts")
    for key in (".", "f"):
        page.keyboard.press(key)
    nothing_happened()
    page.keyboard.press("Escape")
    page.keyboard.press(".")
    on_frame(draft, 1)


def test_the_inspo_covers_the_draft_only_while_r_is_held(page, address, trip):
    watch(page, address)
    _, inspo = videos(page)
    expect(inspo).to_be_hidden()
    page.keyboard.down("r")
    expect(inspo).to_be_visible()
    page.keyboard.up("r")
    expect(inspo).to_be_hidden()
    page.keyboard.down("r")
    expect(inspo).to_be_visible()
    page.evaluate("window.dispatchEvent(new Event('blur'))")
    expect(inspo).to_be_hidden()
    page.keyboard.up("r")
    note_box(page).press("r")
    expect(inspo).to_be_hidden()


def current_is(monkeypatch, revision):
    drafts_made = server._unfinished
    monkeypatch.setattr(
        server,
        "_unfinished",
        lambda folder: [
            each.model_copy(update={"current": each.revision == revision()})
            for each in drafts_made(folder)
        ],
    )


def test_save_sends_the_cut_that_the_last_look_showed(page, address, trip, monkeypatch):
    current_is(monkeypatch, lambda: load_revision(trip).revision)
    watch(page, address)
    button(page, "Save this video").click()
    expect(sheet(page)).to_contain_text("2 shots, 0:04")
    save_cut(trip, 3, lengths=(1, 1, 1))
    expect(page.get_by_role("button", name="Use this draft again")).to_be_visible()
    button(sheet(page), "Save it").click()
    expect(
        page.get_by_role("status").filter(has_text="changed after you saw it")
    ).to_be_visible()
    assert not (trip.root / "Exports").exists() or not list(
        (trip.root / "Exports").glob("*.mp4")
    )


def test_a_draft_is_saved_from_export(page, address, trip):
    song = trip.artifacts / "audio/song.flac"
    song.parent.mkdir(exist_ok=True)
    ffmpeg("-f", "lavfi", "-i", f"sine=d={DRAFT_SECONDS}", song)
    drafts = sorted(trip.output.glob("*-draft-*.mp4"))
    for draft in drafts:
        draft.rename(draft.with_suffix(".aside"))
    visit(page, address, "clips")
    tabs = page.locator("#tabs")
    expect(tabs).to_contain_text("Export, not yet")
    expect(tabs.get_by_role("link", name="Draft")).to_be_visible()
    expect(tabs.get_by_role("link")).to_have_count(6)
    for draft in drafts:
        draft.with_suffix(".aside").rename(draft)
    expect(tabs.get_by_role("link")).to_have_count(7)

    page.goto(f"http://{address}/#finished")
    finished = page.locator("#finished")
    expect(tabs.get_by_role("link", name="Export")).to_have_attribute(
        "aria-current", "page"
    )
    expect(finished).to_contain_text("When your draft looks right, save it here.")
    expect(finished.get_by_role("link", name="Go to your draft")).to_be_visible()
    expect(button(finished, "Save this video")).to_have_count(0)
    back = page.get_by_role("link", name="Back to Trip")
    expect(back).to_have_attribute("href", "#home")

    def drawn_from_the_cut(found):
        videos = [video | {"current": True} for video in found["videos"]]
        return found | {"videos": videos}

    answer_with(page, "**/api/project", drawn_from_the_cut)
    expect(finished).to_contain_text("Draft 2 is ready to save.")
    saved_final(trip, "trip-landscape_3x2-r1-2222bbbb.mp4", "180x120", -60)
    copy = "trip-square_with_bars-r1-3333cccc.mp4"
    saved_final(trip, copy, "120x120", time.time() + 3600)
    expect(finished.locator("li")).to_have_count(2)
    expect(finished).to_contain_text("Draft 2 is ready to save.")
    expect(finished.locator(".go")).to_have_count(1)
    button(finished, "Save this video").click()
    saving = Held(page, "**/api/render", answered=False)
    saving.holding = True
    button(sheet(page), "Save it").click()
    wait_for_in(page, lambda: saving.routes)
    expect(button(finished, "Save this video")).to_have_count(0)
    expect(finished.locator(".making")).to_be_focused()
    saving.release()

    done = finished.get_by_role("heading", name="Your video is finished")
    expect(done).to_be_visible(timeout=60_000)
    said = page.locator("#message")
    expect(said).to_contain_text("Saved. It’s here.")
    expect(said).to_contain_text("a little softer than your clips, because")
    expect(said).not_to_contain_text("times larger")
    expect(button(finished, "Show it in Finder")).to_be_visible()
    expect(button(finished, "Save this video")).to_have_count(0)
    expect(finished).not_to_contain_text("save it here")
    expect(finished).not_to_contain_text("without the changes")
    expect(finished.locator("li")).to_have_count(2)
    expect(page.locator("#finished-player")).not_to_have_attribute(
        "src", re.compile("with_bars")
    )
    page.goto(f"http://{address}/#home")
    expect(page.locator("#home")).to_contain_text("Your video is finished")
    expect(page.locator("#brand")).not_to_have_attribute("aria-label", re.compile("."))
    button(page, "Get your video").click()
    expect(page).to_have_url(re.compile("#finished$"))
    answer_with(page, "**/api/scenes", lambda found: found | {"added": 1})
    expect(finished).to_contain_text("without the changes that are waiting")
    expect(finished.get_by_role("link", name="See your draft")).to_be_visible()

    def without_draft_files(found):
        videos = [video for video in found["videos"] if video["final"]]
        return found | {"videos": videos}

    page.unroute("**/api/project")
    answer_with(page, "**/api/project", without_draft_files)
    finished.get_by_role("link", name="Make a draft").click()
    expect(page).to_have_url(re.compile("#watch$"))


def test_an_older_draft_can_be_gone_back_to(page, address, trip):
    visit(page, address, f"watch/{DRAFT.format(1)}")
    button(page, "Use this draft again").click()
    expect(
        page.get_by_role("status").filter(has_text="back to draft 1")
    ).to_be_visible()
    now = load_revision(trip)
    assert [clip.why for clip in now.clips] == ["Shot 1 of cut 1", "Shot 2 of cut 1"]


def clips_are_analysed(trip):
    lengths = {file.id: file.video.duration for file in library(trip).files}
    facts = {"shots": [], "lengths": lengths}
    (trip.analysis / "shots.json").write_text(json.dumps(facts))


def drawn_as_a_copy(trip, monkeypatch, problems=()):
    problems = list(problems)
    may_fail = threading.Event()

    def draw(folder, *, final):
        if problems:
            may_fail.wait(10)
            raise UserError(problems.pop())
        revision = load_revision(folder).revision
        made = folder.output / DRAFT.format(revision)
        shutil.copy(folder.output / DRAFT.format(1), made)
        return Rendered(files=[str(made)], revision=revision, warnings=[], credits=[])

    clips_are_analysed(trip)
    monkeypatch.setattr("pocketmagpie.edit.analyse_song", lambda *_: None)
    monkeypatch.setattr("pocketmagpie.by_hand.render", draw)
    monkeypatch.setattr("pocketmagpie.layers.text.font_set.file_of", lambda name: None)
    monkeypatch.setattr(
        "pocketmagpie.layers.text.installed_font", lambda name: (name, name)
    )
    return may_fail


def scenes_read_after(revision):
    return lambda answer: (
        answer.url.endswith("/api/scenes")
        and answer.json()["edit"]["revision"] > revision
    )


def asked_of_claude(monkeypatch):
    asked = []
    monkeypatch.setattr(server._talk, "send", lambda folder, text: asked.append(text))
    return asked


def save_a_cut_with_words(folder, revision, *words, lengths=(2, 2)):
    save_cut(folder, revision, lengths)
    saved = folder.artifacts / f"edits/a/r{revision:04}.json"
    cut = Revision.model_validate_json(saved.read_text())
    style = {"font": "Figtree", "size": 0.1, "colour": "#ffffff"}
    effects = [
        {
            "effect": "text",
            "from": 2 * n,
            "to": 2 * n + 1.5,
            "settings": {"words": each, **style},
        }
        for n, each in enumerate(words)
    ]
    Revision.model_validate(cut.model_dump() | {"effects": effects}).save(saved)


def waits_by_hand(page):
    return page.locator("#watch .by-hand-waiting li")


def pick(page, share, name):
    rests_at(page, share)
    row(page, name).click()


def test_a_shot_is_swapped_by_hand_and_drawn_without_claude(
    page, address, trip, monkeypatch
):
    drawn_as_a_copy(trip, monkeypatch)
    asked = asked_of_claude(monkeypatch)
    save_cut(trip, 2)
    shots = trip.analysis / "shots.json"
    facts = json.loads(shots.read_text())
    del facts["lengths"][next(f.id for f in library(trip).files if f.clip == "c003")]
    shots.write_text(json.dumps(facts))
    page.route("**/api/by-hand", lambda route: route.fulfill(status=500), times=1)
    draft = watch(page, address)
    section, window = comment_section(page), sheet(page)
    swap = button(section, "Swap this clip")
    make = page.locator("#make-draft")
    pick(page, 0.7, "Clip")
    expect(section).to_contain_text("We can’t show what you can change here.")
    button(section, "Try again").press("Enter")
    expect(swap).to_be_focused()
    row(page, "Clip").click()
    expect(row(page, "Clip")).to_contain_text("swap it, or say what you think")
    row(page, "Clip").click()

    swap.press("Enter")
    off = button(window, "Pick another moment or scene")
    expect(off).to_be_disabled()
    expect(window.locator(".swap-scene[title=Noodles]")).to_have_count(0)
    expect(window).to_have_accessible_name("Swap this clip")
    expect(window).to_contain_text("Your video is upright, so the sides are cut off.")
    moment = window.get_by_role("slider", name="Slide to another moment")
    for _ in range(3):
        moment.press("ArrowRight")
    expect(button(window, "Use this")).to_be_enabled()
    for _ in range(3):
        moment.press("ArrowLeft")
    expect(off).to_be_disabled()
    window.get_by_role("button", name=re.compile("^A quiet start")).click()
    moment.press("End")
    expect(moment).to_have_js_property("value", "1")
    button(window, "Use this").press("Enter")
    expect(window).to_be_hidden()
    expect(button(section, "Change again")).to_be_focused()
    expect(section).to_contain_text("Got it. Press “Make draft 3” to see it")
    expect(page.locator("#watch .changes")).to_contain_text("1 changed by you")
    expect(waits_by_hand(page)).to_contain_text(["0:02Another scene"])

    button(section, "Change again").click()
    window.get_by_role("button", name=re.compile("as it is now$")).click()
    button(window, "Use this").click()
    expect(waits_by_hand(page)).to_have_count(0)
    expect(section).to_contain_text("OK. This clip stays as it is.")
    expect(swap).to_be_focused()
    swap.click()
    moment.press("End")
    button(window, "Use this").click()
    button(section, "Undo").press("Enter")
    expect(waits_by_hand(page)).to_have_count(0)
    expect(swap).to_be_focused()
    swap.click()
    moment.press("End")
    button(window, "Use this").click()
    expect(waits_by_hand(page)).to_contain_text(["Another moment"])
    page.reload()
    expect(waits_by_hand(page)).to_contain_text(["Not in this draft yet"])
    open_draft(page, 1)
    expect(waits_by_hand(page)).to_contain_text(["For your newest draft"])
    open_draft(page, 2)
    pick(page, 0.7, "Clip")
    was_at = time_of(draft)

    before = load_revision(trip).revision
    make.dblclick()
    expect(draft).not_to_have_attribute("src", re.compile("-r2-draft-"))
    expect(section).to_contain_text(
        "Draft 3 has your changes. Draft 2 is still there: press “Draft 3 ▾”."
    )
    expect(waits_by_hand(page)).to_have_count(0)
    expect(make).to_have_count(0)
    expect(section.get_by_role("heading")).to_be_focused()
    wait_for_in(page, lambda: time_of(draft) == pytest.approx(was_at, abs=0.05))
    made = load_revision(trip)
    assert made.parent == before
    assert made.clips[1].in_ == pytest.approx(1, abs=0.05)
    assert asked == []

    open_draft(page, 1)
    pick(page, 0.2, "Clip")
    expect(section).to_contain_text("press “Use this draft again” first.")
    expect(swap).to_have_count(0)


def claude_talks_while(page, asked):
    lines = []
    answer_with(
        page,
        "**/api/talk",
        lambda found: found | {"lines": lines, "working": bool(asked)},
    )
    return lines


def test_words_change_by_hand_first_and_claude_does_the_notes_after(
    page, address, trip, monkeypatch
):
    may_fail = drawn_as_a_copy(trip, monkeypatch, ["The disk is full."])
    asked = asked_of_claude(monkeypatch)

    lines = claude_talks_while(page, asked)
    save_a_cut_with_words(trip, 2, "DAY ONE", "DAY ONE")
    add_comment(trip, "Shorter", 0.5, revision=2, alternative="a")
    visit(page, address, "scenes")
    expect(page.locator("#scenes #make-draft")).to_be_visible()
    draft = watch(page, address)
    section, window = comment_section(page), sheet(page)
    bar = page.locator("#watch .changes")
    revision = load_revision(trip).revision

    pick(page, 0.6, "“DAY ONE”")
    button(section, "Change the words").click()
    expect(window).to_contain_text("They change everywhere they stand")
    words = window.get_by_role("textbox", name="The words")
    expect(words).to_be_focused()
    expect(button(window, "Use these words")).to_be_disabled()
    words.fill("DAY\nTWO")
    button(window, "Use these words").click()
    expect(bar).to_contain_text("1 changed by you, 1 note")
    expect(bar).to_contain_text("Your changes first, then Claude does the rest.")

    with page.expect_response(scenes_read_after(revision)):
        button(page, "Make draft 3").click()
    expect(bar).to_contain_text("Making draft 3 with your changes")
    expect(bar.locator("#make-draft")).to_be_focused()
    expect(waits_by_hand(page)).to_have_count(1)
    expect(button(page, "Save this video")).to_be_disabled()
    expect(button(section, "Change again")).to_be_disabled()
    expect(waits_by_hand(page).locator(".x")).to_be_disabled()
    note_box(page).fill("Warmer")
    note_box(page).press("Enter")
    expect(section).to_contain_text("Noted.")
    with page.expect_response("**/api/scenes"), page.expect_response("**/api/review*"):
        pass
    wait_for_the_page_to_be_drawn(page)
    expect(section).to_contain_text("Noted.")
    other = page.context.new_page()
    drawing = {"jobs": [{"step": "draft", "state": "running"}]}
    answer_with(other, "**/api/review*", lambda found: found | drawing)
    visit(other, address, "watch")
    expect(waits_by_hand(other)).to_contain_text(["Not in this draft yet"])
    pick(other, 0.6, "“DAY ONE”")
    expect(comment_section(other)).to_contain_text("Your next draft is on its way.")
    may_fail.set()
    expect(bar).to_contain_text(
        "The disk is full. Your changes are still here: press “Make draft 3” to try again."
    )
    expect(button(page, "Make draft 3")).to_be_focused()
    expect(waits_by_hand(page)).to_contain_text(["“DAY TWO”"], use_inner_text=True)
    expect(waits_by_hand(other)).to_have_count(1)
    other.close()
    assert asked == []
    assert [each.settings["words"] for each in load_revision(trip).effects] == [
        "DAY ONE",
        "DAY ONE",
    ]

    button(page, "Make draft 3").click()
    note_box(page).focus()
    expect(draft).not_to_have_attribute("src", re.compile("-r2-draft-"))
    expect(bar).to_contain_text(
        "Draft 3 has your changes. Claude does your notes next."
    )
    expect(section).to_contain_text("Draft 2 is still there: press “Draft 3 ▾”.")
    wait_for_in(page, lambda: asked == [talk.NEXT_DRAFT_MESSAGE])
    expect(page.locator("#talk")).to_be_visible()
    expect(note_box(page)).to_be_focused()
    assert [each.settings["words"] for each in load_revision(trip).effects] == [
        "DAY\nTWO",
        "DAY\nTWO",
    ]
    earlier = page.locator("#watch .notes:not(.by-hand-waiting) li")
    expect(earlier).to_contain_text(["Shorter"])
    earlier.get_by_role("button", name=re.compile("^Edit")).click()
    note_box(page).fill("Much shorter")
    note_box(page).press("Enter")
    expect(earlier).to_contain_text(["Much shorter"])
    assert [each.revision for each in comments(trip) if each.is_open] == [2]
    pick(page, 0.1, "“DAY TWO”")
    button(section, "Change the words").click()
    button(window, "Take the words out").click()
    expect(section).to_contain_text("Your changes wait here until Claude is done.")
    expect(waits_by_hand(page)).to_contain_text(["No words"])
    button(page.locator("#talk"), "Close").click()
    now = datetime.now().astimezone().isoformat()
    lines.append({"from": "pmag", "text": "Claude reached its limit.", "at": now})
    set_brief(trip, {"director": Director.movie})
    road = {"label": "Road", "detail": "They lose it."}
    add_question_of(trip, {"story": True, "options": [road]})
    agree = bar.get_by_role("link", name="Agree on your story first")
    expect(agree).to_be_visible()
    asked.clear()
    expect(bar.locator("#make-draft")).to_be_enabled()
    expect(agree).to_be_visible()
    set_brief(trip, {"director": Director.story_first})
    expect(bar).to_contain_text("Claude wrote to you.")
    button(bar, "Read it").click()
    expect(page.locator("#talk")).to_contain_text("Claude reached its limit.")
    expect(bar).to_contain_text("1 changed by you, 1 note")
    after = load_revision(trip).revision + 1
    save_a_cut_with_words(trip, after, "DAY THREE")
    saved = trip.artifacts / f"edits/a/r{after:04}.json"
    saved.write_text(json.dumps(json.loads(saved.read_text()) | {"parent": after - 1}))
    shutil.copy(trip.output / DRAFT.format(2), trip.output / DRAFT.format(after))
    expect(waits_by_hand(page)).to_have_count(0)
    button(page, "Open it").click()
    expect(earlier).to_have_count(0)


def test_changes_by_hand_are_made_from_your_idea_and_without_a_clip_that_is_gone(
    page, address, trip, monkeypatch
):
    drawn_as_a_copy(trip, monkeypatch, ["The disk is full."]).set()
    asked = asked_of_claude(monkeypatch)
    lines = claude_talks_while(page, asked)
    monkeypatch.setattr(
        cards, "_has_new_song", lambda folder: load_revision(folder).revision == 2
    )
    draft = watch(page, address)
    section, window = comment_section(page), sheet(page)
    pick(page, 0.2, "Clip")
    button(section, "Swap this clip").click()
    window.locator("summary").click()
    button(window, "Noodles").click()
    button(window, "Use this").click()
    expect(page.locator("#watch .changes")).to_contain_text("1 changed by you")
    pick(page, 0.7, "Clip")
    button(section, "Swap this clip").click()
    window.get_by_role("slider").press("End")
    button(window, "Use this").click()
    expect(page.locator("#watch .changes")).to_contain_text("2 changed by you")

    (trip.root / "c.mp4").unlink()
    scan(trip)
    expect(waits_by_hand(page).first).to_contain_text(
        "The clip you picked isn’t in your folder any more"
    )
    expect(page.locator("#watch .changes")).to_contain_text("1 changed by you")
    pick(page, 0.2, "Clip")
    button(section, "Change again").click()
    expect(
        window.get_by_role("button", name=re.compile("as it is now$"))
    ).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Escape")

    page.goto(f"http://{address}/#wishes")
    place = page.locator("#wishes .make")
    expect(place).to_contain_text("Your changes first, then Claude does the rest.")
    drawing = Held(page, "**/api/by-hand")
    drawing.holding = True
    button(page, "Make draft 3").click()
    expect(place).to_contain_text("Making draft 3 with your changes…")
    wait_for_in(page, lambda: drawing.routes)
    drawing.holding = False
    drawing.release()
    expect(place).to_contain_text("The disk is full. Your changes are still here")
    button(page, "Make draft 3").click()
    expect(draft).to_have_attribute("src", re.compile("-r4-draft-"))
    expect(waits_by_hand(page)).to_have_count(1)
    wait_for_in(page, lambda: asked == [talk.NEXT_DRAFT_MESSAGE])
    bar = page.locator("#watch .changes")
    expect(bar).to_contain_text("Claude does the rest next.")
    button(page.locator("#talk"), "Close").click()

    save_cut(trip, 5, (2, 2))
    shutil.copy(trip.output / DRAFT.format(4), trip.output / DRAFT.format(5))
    with page.expect_response(scenes_read_after(4)):
        pass
    now = datetime.now().astimezone().isoformat()
    lines.append({"from": "claude", "text": "Draft 4 is ready.", "at": now})
    asked.clear()
    expect(bar).to_have_count(0)


@pytest.mark.parametrize("on", ["watch", "wishes"])
def test_a_story_that_waits_holds_claude_but_not_the_changes_by_hand(
    page, address, trip, monkeypatch, on
):
    drawn_as_a_copy(trip, monkeypatch)
    asked = asked_of_claude(monkeypatch)
    save_a_cut_with_words(trip, 2, "DAY ONE", "DAY ONE")
    add_comment(trip, "Shorter", 0.5, revision=2, alternative="a")
    set_brief(trip, {"director": Director.movie})
    road = {"label": "Road", "detail": "They lose it."}
    add_question_of(trip, {"story": True, "options": [road]})
    watch(page, address)
    section, window = comment_section(page), sheet(page)
    pick(page, 0.6, "“DAY ONE”")
    button(section, "Change the words").click()
    window.get_by_role("textbox", name="The words").fill("DAY TWO")
    button(window, "Use these words").click()
    bar = page.locator("#watch .changes")
    expect(bar).to_contain_text("1 changed by you, 1 note")
    expect(bar.get_by_role("link", name="Agree on your story first")).to_be_visible()
    held = "Draft 3 gets what you changed by hand. The rest waits for your story."
    expect(bar).to_contain_text(held)

    if on == "wishes":
        visit(page, address, "wishes")
        expect(page.locator("#wishes .make")).to_contain_text(held)
        said = {"working": True}
        answer_with(page, "**/api/talk", lambda found: found | said)
        expect(page.locator("#wish-make")).to_be_disabled()
        expect(page.locator("#wishes .make")).not_to_contain_text(held)
        said.clear()
        expect(page.locator("#wish-make")).to_be_enabled()
    button(page, "Make draft 3").click()

    wait_for_in(page, lambda: load_revision(trip).command == "by-hand")
    visit(page, address, "watch")
    expect(bar.get_by_role("link", name="Agree on your story first")).to_be_visible()
    expect(bar.locator("#make-draft")).to_have_count(0)
    expect(bar).not_to_contain_text("changed by you")
    assert asked == []


OPEN_THE_SWAP_WINDOW = """async (now) => {
    const { openSwap } = await import('/swap-sheet.js');
    const { scenes: [real] } = await (await fetch('/api/scenes')).json();
    const scene = { ...real.scenes[0], parts: [], ticked: true, dont_use: false };
    const clip = (name, spans, more) => ({ ...real, clip: name, left_out: false, ...more,
        scenes: spans.map(([start, end, facts]) =>
            ({ ...scene, name: `${name} ${start}`, start, end, ...facts })) });
    const clips = [
        clip('own', [[0, 1.5], [1.5, 3, { dont_use: true }]]),
        clip('used', [[0, 3]]),
        clip('best', [[0, 3, { parts: [[0.5, 0.9]] }]]),
        clip('late', [[0, 3, { parts: [[2.6, 3]] }]]),
        clip('short', [[0, 0.7]]),
        clip('left out', [[0, 3]], { left_out: true }),
        clip('unticked', [[0, 3, { ticked: false }]]),
        clip('photo', [[0, 0.2]], { kind: 'photo' }),
    ];
    const shot = { part: 'clips/1', clip: 'own', in: 0.345, start: 0, seconds: 1,
        footage_seconds: 0.5, earliest: 0.1, latest: 2.4 };
    window.used ??= [];
    openSwap({ shot, now, clips, shots: [shot, { ...shot, clip: 'used', in: 1 }],
        frame: { ratio: 9 / 16, fillsWithThisClip: false, fillsWithOthers: true },
        onUse: (moment) => window.used.push(moment) });
}"""


def test_the_swap_window_offers_what_fits_and_starts_where_the_engine_can(
    page, address, trip
):
    visit(page, address, "watch")
    as_it_was = {"clip": "own", "at": 0.345}
    page.evaluate(OPEN_THE_SWAP_WINDOW, as_it_was)
    window = sheet(page)
    labels = "tiles => tiles.map(tile => tile.ariaLabel)"
    offered = window.locator(".swap-scene").evaluate_all(labels)
    assert offered[0].endswith("as it is now")
    used = "used 0, already in the video"
    assert offered[1:] == ["best 0", "late 0", "photo 0", used, "unticked 0"]
    moment = window.get_by_role("slider")
    warning = window.get_by_text("You marked this Don’t use.")

    def slider():
        return moment.evaluate("range => [range.min, range.value, range.max]")

    times = []

    def started_again():
        times.append(time_of(window.locator("video")))
        return len(times) > 1 and times[-1] < times[-2]

    wait_for_in(page, started_again)
    assert max(times) < 1.2
    assert slider() == ["0.1", "0.3", "2.4"]
    expect(window).not_to_contain_text("cut off")
    for key, value in (
        ("ArrowLeft", "0.2"),
        ("ArrowRight", "0.3"),
        ("ArrowRight", "0.4"),
    ):
        moment.press(key)
        assert slider()[1] == value
        expect(button(window, "Use this")).to_have_count(int(value != "0.3"))
    moment.press("End")
    expect(warning).to_be_visible()
    button(window, "best 0").click()
    expect(warning).to_be_hidden()
    expect(window).to_contain_text("cut off")
    assert slider() == ["0", "0.5", "2"]
    button(window, "late 0").click()
    button(window, "Use this").click()
    page.evaluate(OPEN_THE_SWAP_WINDOW, as_it_was)
    button(window, "photo 0").click()
    expect(moment).to_be_hidden()
    expect(button(window, "photo 0")).to_have_attribute("aria-pressed", "true")
    button(window, "Use this").click()
    assert page.evaluate("window.used") == [
        {"clip": "late", "at": 2},
        {"clip": "photo", "at": 0},
    ]


def test_changes_by_hand_wait_for_the_shot_they_are_about(
    page, address, trip, monkeypatch
):
    drawn_as_a_copy(trip, monkeypatch)
    asked_of_claude(monkeypatch)
    page.set_viewport_size(PHONE)
    draft = watch(page, address)
    section, window = comment_section(page), sheet(page)
    bar = page.locator("#watch .changes")
    for count, share in enumerate((0.2, 0.7), 1):
        pick(page, share, "Clip")
        button(section, "Swap this clip").click()
        window.get_by_role("slider").press("End")
        assert page.evaluate(OFF_THE_SIDE) == []
        assert page.evaluate(TOO_SMALL_TO_PRESS) == []
        button(window, "Use this").click()
        expect(bar).to_contain_text(f"{count} changed by you")
    assert page.evaluate(OFF_THE_SIDE) == []

    save_cut(trip, 3, lengths=(0.5, 0.5, 1.2, 0.8))
    expect(section).to_contain_text("The newest changes aren’t in a draft yet.")
    expect(bar).to_have_count(0)
    expect(waits_by_hand(page)).to_have_count(2)
    shutil.copy(trip.output / DRAFT.format(2), trip.output / DRAFT.format(3))
    page.keyboard.press("Escape")
    expect(draft).to_have_attribute("src", re.compile("-r3-draft-"))
    expect(bar).to_contain_text("2 changed by you")
    expect(waits_by_hand(page)).to_contain_text(["0:00", "0:02"])
    button(waits_by_hand(page), "0:02").click()
    wait_for_in(page, lambda: time_of(draft) == pytest.approx(2.2, abs=0.1))

    grand = make_another_workflow(trip)
    save_cut(grand, 3, lengths=(0.5, 0.5, 1.2, 0.8))
    grand.output.mkdir(parents=True, exist_ok=True)
    grand_draft = DRAFT.format(3).replace("trip-", "trip--grand-")
    shutil.copy(trip.output / DRAFT.format(3), grand.output / grand_draft)
    workflows.switch_workflow(trip.root, "Grand", chat_running=False)
    page.reload()
    expect(draft).to_have_attribute("src", re.compile("-r3-draft-"))
    expect(bar).to_have_count(0)
    expect(waits_by_hand(page)).to_have_count(0)
    workflows.switch_workflow(trip.root, "first", chat_running=False)
    page.reload()
    expect(waits_by_hand(page)).to_have_count(2)

    save_cut(trip, 4, lengths=(1,))
    shutil.copy(trip.output / DRAFT.format(2), trip.output / DRAFT.format(4))
    expect(draft).to_have_attribute("src", re.compile("-r4-draft-"))
    gone = waits_by_hand(page).filter(has_text="This clip isn’t in the newest draft")
    expect(gone).to_have_count(1)
    expect(bar).to_contain_text("1 changed by you")
    page.goto(f"http://{address}/#wishes")
    button(page, "Make draft 5").click()
    wish_words(page).press_sequentially("xk")
    expect(page.locator("#message")).to_have_text(
        "Draft 5 is ready. You’ll find it under Draft."
    )
    expect(wish_words(page)).to_be_focused()
    expect(wish_words(page)).to_have_value("xk")
    wish_words(page).fill("")
    page.goto(f"http://{address}/#watch")
    expect(draft).to_have_attribute("src", re.compile("-r5-draft-"))
    expect(waits_by_hand(page)).to_have_count(1)
    pick(page, 0.1, "Clip")
    button(section, "Swap this clip").click()
    window.get_by_role("slider").press("Home")
    button(window, "Use this").click()
    expect(section).to_contain_text("Got it.")
    gone.get_by_role("button").press("Enter")
    expect(waits_by_hand(page)).to_have_count(1)
    expect(section).not_to_contain_text("Got it.")
    expect(
        waits_by_hand(page).get_by_role("button", name=re.compile("^Drop"))
    ).to_be_focused()
    waits_by_hand(page).get_by_role("button", name=re.compile("^Drop")).press("Enter")
    expect(section.get_by_role("heading")).to_be_focused()
    expect(bar).to_have_count(0)


def test_a_shot_that_can_not_be_swapped_says_why(page, address, trip):
    save_a_cut_with_a_look(trip, 2)
    saved = trip.artifacts / "edits/a/r0002.json"
    cut = Revision.model_validate_json(saved.read_text())
    cut.clips[1].reverse = True
    cut.save(saved)
    watch(page, address)
    section = comment_section(page)
    pick(page, 0.7, "Clip")
    expect(section).to_contain_text(
        "Claude can swap this one for you. Say above what you’d like to see."
    )
    expect(section).to_contain_text(by_hand.PLAYS_ANOTHER_WAY)
    expect(note_box(page)).to_have_attribute(
        "placeholder", "What should be here instead?"
    )
    expect(button(section, "Swap this clip")).to_have_count(0)
    pick(page, 0.2, "Clip")
    expect(button(section, "Swap this clip")).to_be_visible()


def test_two_versions_are_compared_and_one_is_picked(page, address, trip):
    add_variant(trip, "pacing", "1", "fast", "2", "slow")
    watch(page, address)
    page.get_by_role("button", name=re.compile("^Draft 2")).click()
    button(sheet(page), "Two versions to choose from").click()
    why = sheet(page).get_by_label("Why, if you like")
    why.fill("Calmer")
    sheet(page).get_by_role("button", name="Pick this one").nth(1).click()
    expect(button(sheet(page), "Picked")).to_have_count(1)
    [compared] = variants(trip)
    assert (compared.picked, compared.why) == (2, "Calmer")


def test_crowded_shots_show_only_the_pictures_that_have_room(page, address, trip):
    save_cut(trip, 2, lengths=[0.1] * 40)
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="160"/>'
    page.route(
        "**/still/**",
        lambda route: route.fulfill(body=svg, content_type="image/svg+xml"),
    )
    watch(page, address)
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(200)
        shown = (
            strip(page)
            .locator("img")
            .evaluate_all(
                """all => all.filter((each) => each.checkVisibility())
                .map((each) => each.getBoundingClientRect())
                .map(({ left, right }) => [left, right])"""
            )
        )
        assert 1 < len(shown) < 40
        assert all(a[1] <= b[0] + 0.5 for a, b in pairwise(shown))
        box = strip(page).bounding_box()
        assert shown[-1][1] <= box["x"] + box["width"] + 0.5


def test_watch_says_what_is_wrong_with_a_draft(page, address, trip, monkeypatch):
    bad = Vetting(places=3, not_vetted=0, bad=1)
    monkeypatch.setattr(server, "vetting_if_readable", lambda _: bad)
    current_is(monkeypatch, lambda: 2)
    watch(page, address)
    watch_page = page.locator("#watch")
    message = watch_page.get_by_text("comments.json")
    expect(watch_page).to_contain_text("one place doesn’t look right")
    listing = trip.artifacts / "comments.json"
    listing.write_text("{")
    expect(message).to_be_visible()
    expect(videos(page)[0]).to_be_visible()
    listing.unlink()
    expect(message).to_be_hidden()


def panel(page):
    return page.get_by_role("complementary", name="Claude")


def message_box(page):
    return page.get_by_role("textbox", name="Your message to Claude")


def test_a_message_to_claude_is_sent_shown_and_answered(page, address, trip, claude):
    visit(page, address, "scenes")
    button(page, "Ask Claude").click()
    box = message_box(page)
    box.fill("こんにちは")
    box.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    page.wait_for_timeout(200)
    assert claude() == []
    expect(box).to_have_value("こんにちは")

    box.fill("hello")
    box.press("Enter")

    log = page.get_by_role("log")
    expect(log).to_contain_text("hello")
    expect(log).to_contain_text("Heard hello")
    expect(box).to_have_value("")
    assert [call["text"] for call in claude()] == ["hello"]


def test_claude_is_offered_once_the_page_knows_its_folder(page, address, trip):
    folder = Held(page, "**/api/folder", answered=False)
    folder.holding = True
    visit(page, address, "scenes")
    wait_for_in(page, lambda: folder.routes)
    expect(button(page, "Ask Claude")).to_be_hidden()
    folder.holding = False
    while folder.routes:
        folder.release()
    expect(button(page, "Ask Claude")).to_be_visible()


def test_stop_ends_what_claude_is_doing(page, address, trip, claude):
    visit(page, address, "scenes")
    button(page, "Ask Claude").click()
    message_box(page).fill("slow")
    button(panel(page), "Send").click()
    working = panel(page).get_by_text("Claude is working…")
    expect(working).to_be_visible()
    wait_for_in(page, claude)
    button(panel(page), "Stop").click()
    expect(working).to_be_hidden()
    claude.go()
    page.wait_for_timeout(200)
    expect(page.get_by_role("log")).not_to_contain_text("Heard")


def test_the_clips_are_prepared_by_themselves_and_only_once(page, address, tmp_path):
    (tmp_path / "New").mkdir()
    folder = open_folder(tmp_path / "New")
    shutil.copy(SYNTHETIC / "landscape.mp4", folder.root)
    asked = []
    page.on("request", lambda each: "/api/prepare" in each.url and asked.append(each))

    visit(page, address, "scenes")

    expect(checkbox(page, "landscape.mp4 is in the video")).to_be_visible()
    expect(page.get_by_role("heading", name="All clips")).to_be_visible()
    wait_for_in(page, lambda: list((folder.analysis / "proxies").glob("*.mp4")))
    for proxy in (folder.analysis / "proxies").glob("*.mp4"):
        proxy.unlink()
    expect(page.get_by_text("1 clip isn’t ready.")).to_be_visible()
    expect(page.get_by_text("Still getting")).to_have_count(0)
    page.wait_for_timeout(300)
    assert len(asked) == 1


def take_copy_away(folder, clip):
    [file] = [each for each in library(folder).files if each.clip == clip]
    copy = proxies.proxy_path(folder, file)
    aside = folder.root.parent / copy.name
    copy.rename(aside)
    return lambda: aside.rename(copy)


def stub_preparing(page):
    page.route("**/api/prepare", lambda route: route.fulfill(json={"warnings": []}))
    clips = {"ready": 2, "total": 3, "working": True}
    answer_with(
        page,
        "**/api/status",
        lambda found: found | {"project": found["project"] | {"clips": clips}},
    )
    return clips


def lose_status(route):
    route.abort()


GETTING_READY = (
    "This clip is still getting ready. You can watch it here as soon as it is."
)
NOT_READY = "This clip isn’t ready to play."
COULD_NOT = "We couldn’t get this clip ready."


def wait_for_two_looks_at_the_missing_copy(page):
    def has_looked(response):
        return response.url.endswith("/api/scenes") and not all(
            each["proxy"] for each in response.json()["scenes"]
        )

    for _ in range(2):
        with page.expect_response(has_looked):
            pass


def test_an_open_scene_says_its_clip_is_not_ready_and_plays_it_once_it_is(
    page, address, trip
):
    bring_back = take_copy_away(trip, "c001")
    clips = stub_preparing(page)
    page.route("**/api/status", lose_status)
    visit(page, address, "scenes")
    scene = open_start(page)
    button(scene, "Get it ready").click()
    page.unroute("**/api/status", lose_status)
    expect(page.get_by_text("Still getting 1 clip ready")).to_be_visible()
    words, tag = scene.get_by_label("What is this?"), scene.get_by_label("Add a tag")
    start = scene.get_by_role("slider", name="Where the part starts")
    get_ready, again = button(scene, "Get it ready"), button(scene, "Try again")
    ask_claude = button(scene, "Ask Claude")
    getting_ready = scene.get_by_role("status").filter(has_text=GETTING_READY)
    so_far = scene.get_by_text("2 of 3 clips are ready.")
    expect(getting_ready).to_have_text(GETTING_READY)
    expect(so_far).to_be_visible()
    expect(get_ready).to_be_hidden()
    expect(start).to_be_hidden()
    words.fill("Half a description")
    tag.press_sequentially("lan")

    wait_for_two_looks_at_the_missing_copy(page)
    clips["working"] = False
    expect(scene.get_by_text(NOT_READY)).to_be_visible()
    expect(page.get_by_text("1 clip isn’t ready.")).to_be_visible()
    expect(page.get_by_text("Still getting")).to_have_count(0)
    expect(scene.get_by_text(GETTING_READY)).to_have_count(0)
    expect(so_far).to_be_hidden()
    expect(ask_claude).to_be_hidden()

    preparing = Held(page, "**/api/prepare", answered=False)
    preparing.holding = True

    def answer(press, how):
        press.click()
        expect(getting_ready).to_be_focused()
        wait_for_in(page, lambda: preparing.routes)
        how(preparing.routes.pop()[0])
        expect(scene.get_by_text(COULD_NOT)).to_be_visible()
        expect(again).to_be_visible()
        expect(ask_claude).to_be_visible()

    def refuse(route):
        route.fulfill(status=400, json={"error": "No proxy for c001."})

    def stop_the_app(route):
        clips["working"] = True
        wait_for_two_looks_at_the_missing_copy(page)
        page.route("**/api/status", lose_status)
        route.abort()

    answer(get_ready, refuse)
    expect(page.get_by_text("No proxy for c001.")).to_have_count(0)
    answer(again, lambda route: route.fulfill(json={"warnings": []}))
    answer(again, stop_the_app)
    page.unroute("**/api/status", lose_status)
    expect(getting_ready).to_be_visible()
    expect(again).to_be_hidden()
    clips["working"] = False
    expect(scene.get_by_text(NOT_READY)).to_be_visible()
    expect(so_far).to_be_hidden()

    get_ready.click()
    expect(getting_ready).to_be_focused()
    bring_back()
    expect(scene.locator("video")).to_have_js_property("paused", False)
    expect(scene.locator("video")).to_be_focused()
    expect(scene.locator("img.big")).to_have_count(0)
    expect(scene.get_by_text(COULD_NOT)).to_be_hidden()
    expect(again).to_be_hidden()
    expect(words).to_have_value("Half a description")
    expect(tag).to_have_value("lan")
    preparing.holding = False
    preparing.routes.pop()[0].fulfill(json={"warnings": []})

    start.focus()
    page.keyboard.down("ArrowRight")
    expect(scene.locator("video")).to_have_js_property("paused", True)
    wait_for_in(
        page,
        lambda: time_of(scene.locator("video")) == pytest.approx(0.5, abs=0.05),
    )
    page.keyboard.up("ArrowRight")

    take_copy_away(trip, "c001")
    wait_for_two_looks_at_the_missing_copy(page)
    expect(scene.get_by_text(COULD_NOT)).to_be_hidden()
    expect(start).to_be_visible()

    button(scene, "Close").click()
    open_start(page)
    expect(scene.get_by_text(NOT_READY)).to_be_visible()
    preparing.holding = True
    get_ready.click()
    wait_for_in(page, lambda: preparing.routes)
    button(scene, "Close").click()
    refuse(preparing.routes.pop()[0])
    expect(page.get_by_text("No proxy for c001.")).to_be_visible()
    open_start(page)
    get_ready.click()
    wait_for_in(page, lambda: preparing.routes)
    button(scene, "Close").click()
    open_start(page)
    refuse(preparing.routes.pop()[0])
    expect(scene.get_by_text("No proxy for c001.")).to_be_visible()
    answer(get_ready, refuse)
    ask_claude.click()
    expect(scene).to_be_hidden()
    expect(message_box(page)).to_have_value(
        "Getting c001 ready didn’t work. Can you fix it?"
    )


def has_the_shape(picture, size):
    width, height = map(int, size.split("x"))
    box = picture.bounding_box()
    return box["width"] / box["height"] == pytest.approx(width / height, 0.02)


def test_the_video_takes_the_picture_s_place_without_moving_what_is_below(
    page, address, tmp_path
):
    video(tmp_path / "Shape" / "a.mp4", "90x160", 3)
    folder = open_folder(tmp_path / "Shape")
    scan(folder)
    proxies.make_proxies(folder)
    bring_back = take_copy_away(folder, "c001")
    stub_preparing(page).update(ready=0, total=1)
    page.route("**/thumbnail/**", lambda route: route.fulfill(status=404))
    visit(page, address, "scenes")
    look = page.get_by_role("button", name=re.compile("^Look at "))
    look.click()
    scene = sheet(page)
    below = [checkbox(scene, "In the video"), scene.get_by_label("What is this?")]
    picture, player = scene.locator("img.big"), scene.locator("video")

    def tops():
        return [each.bounding_box()["y"] for each in below]

    expect(picture).to_be_visible()
    expect(picture).not_to_have_attribute("src", re.compile("."))
    assert has_the_shape(picture, "90x160")
    expect(scene.get_by_text(GETTING_READY)).to_be_visible()
    expect(scene.get_by_text("clips are ready")).to_be_hidden()
    below[1].evaluate("box => box.focus({ preventScroll: true })")
    before = tops()
    loading = Held(page, "**/video/*", answered=False)
    loading.holding = True

    bring_back()

    expect(player).to_have_js_property("readyState", 0)
    assert tops() == pytest.approx(before, abs=1)
    loading.holding = False
    while loading.routes:
        loading.release()
    expect(player).to_have_js_property("readyState", 4)
    assert tops() == pytest.approx(before, abs=1)
    expect(below[1]).to_be_focused()

    button(scene, "Close").click()
    look.click()
    expect(player).to_be_visible()
    assert has_the_shape(player, "90x160")


def test_a_photo_stays_a_picture(page, address, trip):
    def as_a_photo(found):
        [first, *rest] = found["scenes"]
        return found | {"scenes": [first | {"kind": "photo"}, *rest]}

    bring_back = take_copy_away(trip, "c001")
    clips = stub_preparing(page)
    answer_with(page, "**/api/scenes", as_a_photo)
    page.set_viewport_size({"width": 390, "height": 844})
    visit(page, address, "clips")
    in_clips = page.locator("#clips").get_by_role("button", name=re.compile("^Look at"))
    expect(in_clips).to_have_accessible_name(re.compile("Photo, getting ready$"))
    visit(page, address, "scenes")
    tile = page.get_by_role("button", name=re.compile("^Look at A quiet start"))
    expect(tile.locator("img")).not_to_have_attribute("src", re.compile("."))
    scene = open_start(page)
    picture = scene.locator("img.big")
    getting_ready = scene.get_by_text(
        "This photo is still getting ready. It shows up here as soon as it is."
    )
    not_ready = scene.get_by_text("This photo isn’t ready.")
    could_not = scene.get_by_text("We couldn’t get this photo ready.")
    below = checkbox(scene, "In the video")

    def is_no_video():
        expect(scene.locator("video")).to_have_count(0)
        expect(scene.locator("[role=slider]")).to_have_count(0)

    def place_below():
        scrolled = sheet(page).evaluate("dialog => dialog.scrollTop")
        return below.bounding_box()["y"] + scrolled

    expect(getting_ready).to_be_visible()
    is_no_video()
    before = place_below()
    clips["working"] = False
    expect(not_ready).to_be_visible()
    assert place_below() == pytest.approx(before, abs=1)
    button(scene, "Get it ready").click()
    expect(could_not).to_be_focused()
    assert place_below() == pytest.approx(before, abs=1)

    bring_back()
    expect(picture).to_have_attribute("src", re.compile("^/still/"))
    expect(tile.locator("img")).to_have_attribute("src", re.compile("^/still/"))
    expect(could_not).to_be_hidden()
    expect(picture).to_have_accessible_name("A quiet start")
    expect(picture).to_be_focused()
    assert place_below() == pytest.approx(before, abs=1)
    is_no_video()

    button(scene, "Close").click()
    open_start(page)
    expect(picture).to_have_attribute("src", re.compile("^/still/"))
    expect(not_ready).to_be_hidden()
    expect(picture).not_to_be_focused()
    assert below.bounding_box()["y"] < before - 20
    is_no_video()


def saved_final(folder, name, size, at):
    path = folder.root / "Exports" / name
    video(path, size, 1)
    os.utime(path, (at, at))
    return path


def test_a_wide_video_is_saved_upright_with_black_bars(page, address, trip):
    saved_final(trip, "trip-landscape_3x2-r2-2222bbbb.mp4", "180x120", 5)
    asked = Held(page, "**/api/black-bars/*")
    asked.holding = True
    visit(page, address, "finished")
    top = page.locator("#finished .featured")
    films = page.locator("#finished li")
    expect(top).to_contain_text("Landscape 3:2")
    player = top.locator("video")
    player.evaluate("video => (video.kept = true)")
    wait_for_in(page, lambda: asked.routes)
    asked.release()
    asked.holding = False
    shape = top.get_by_role("combobox", name="Shape")
    expect(shape.locator("option")).to_have_count(7)
    expect(shape.locator("optgroup[label='More shapes'] option")).to_have_count(4)
    expect(top).to_contain_text("black at the sides")
    expect(player).to_have_js_property("kept", True)

    shape.focus()
    page.keyboard.type("9:16")
    expect(shape).to_have_value("reels_vertical")
    expect(top).to_contain_text("black above and below")
    saving = Held(page, "**/api/black-bars", answered=False)
    saving.holding = True
    button(top, "Save this shape").click()
    wait_for_in(page, lambda: saving.routes)
    expect(page.locator("#finished .making")).to_be_focused()
    saving.release()

    expect(page.locator("#message")).to_contain_text("Saved in 9:16, with black bars.")
    expect(films).to_contain_text("9:16, black bars")
    expect(films).to_contain_text("For TikTok, Reels and Shorts")
    expect(top).to_contain_text("Landscape 3:2")
    expect(shape).to_be_visible()
    expect(shape.locator("option[value=reels_vertical]")).to_have_count(0)
    films.get_by_role("button").click()
    expect(sheet(page).locator("video")).to_be_visible()
    with page.expect_response("**/api/black-bars/*"):
        page.reload()
    expect(top.locator("video")).to_be_visible()
    expect(sheet(page).get_by_role("combobox")).to_have_count(0)


def test_finished_lists_only_finished_videos_and_an_upright_one_fits(
    new_page, address, trip, monkeypatch
):
    revealed = []
    monkeypatch.setattr(server, "show_in_finder", revealed.append)
    final = saved_final(trip, "trip-reels_vertical-r2-2222bbbb.mp4", "90x160", 5)
    (trip.root / "Exports/my own.mp4").write_bytes(b"not ours")
    newest = saved_final(trip, "trip-landscape_3x2-r3-3333cccc.mp4", "180x120", 9)
    page = new_page(viewport={"width": 1000, "height": 520})
    visit(page, address, "finished")
    films = page.locator("#finished li")
    expect(films).to_have_count(1)
    expect(films).to_contain_text("Upright")

    films.get_by_role("button").click()

    player = sheet(page).locator("video")
    expect(player).to_have_js_property("videoHeight", 160)
    box = player.bounding_box()
    assert box["y"] >= 0 and box["y"] + box["height"] <= 520
    assert box["width"] / box["height"] == pytest.approx(90 / 160, abs=0.02)
    button(sheet(page), "Show it in Finder").click()
    wait_for_in(page, lambda: revealed)
    button(sheet(page), "Close").click()
    top = page.locator("#finished .featured")
    button(top, "Show it in Finder").click()
    wait_for_in(page, lambda: len(revealed) > 1)
    assert revealed == [final, newest]
    button(top, "Change something").click()
    expect(page).to_have_url(re.compile("#watch$"))


def test_a_video_being_saved_can_be_stopped(page, address, trip, monkeypatch):
    started = threading.Event()

    def make(*_, **__):
        started.set()
        tools._run("sleep", ["/bin/sleep", "60"], 120)

    monkeypatch.setattr("pocketmagpie.render.render_cut", make)
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render, trip, final=True)
        assert started.wait(10)
        visit(page, address, "finished")
        expect(page.locator("#finished")).to_contain_text("Your video is being made")
        button(page.locator("#finished"), "Stop").click()
        with pytest.raises(UserError, match="was cancelled"):
            running.result(10)

    page.goto("about:blank")
    saved_final(trip, "trip-landscape_3x2-r2-2222bbbb.mp4", "3240x2160", 5)
    visit(page, address, "finished")
    top = page.locator("#finished .featured")
    save = button(top, "Save this shape")
    started.clear()
    with ThreadPoolExecutor() as pool:
        running = pool.submit(render, trip, final=False)
        assert started.wait(10)
        expect(save).to_be_disabled()
        options = top.locator("option")
        expect(options.filter(has_text="3840 × 2160")).to_have_count(1)
        top.locator("video").evaluate("video => (video.kept = true)")
        cancel_render(trip.artifacts / "stamps")
        with pytest.raises(UserError, match="was cancelled"):
            running.result(10)
    padding = threading.Event()

    def pad(*_):
        padding.set()
        tools._run("sleep", ["/bin/sleep", "60"], 120)

    monkeypatch.setattr("pocketmagpie.black_bars._pad", pad)
    sent = Held(page, "**/api/black-bars", answered=False)
    sent.holding = True
    save.click()
    expect(page.locator("#finished")).to_contain_text("Your video is being made")
    expect(page.locator("#finished-making")).to_be_focused()
    wait_for_in(page, lambda: sent.routes)
    for _ in range(4):
        with page.expect_response("**/api/status"):
            pass
    expect(button(page.locator("#finished"), "Stop")).to_be_disabled()
    sent.release()
    sent.holding = False
    assert padding.wait(10)
    expect(save).to_be_disabled()
    expect(top).to_contain_text("once the video being made is ready")
    expect(top.locator("video")).to_have_js_property("kept", True)
    cancel_render(trip.artifacts / "stamps")
    expect(page.locator("#message")).to_have_text("Stopped. Nothing was saved.")
    expect(top.get_by_role("heading", name="Your video is finished")).to_be_focused()

    with monkeypatch.context() as short_of_memory:
        short_of_memory.setattr(health, "light", lambda: health.Light("critical", 0.0))
        save.click()
        button(page.locator("#finished"), "Stop").click()
        expect(page.locator("#message")).to_have_text("Stopped. Nothing was saved.")

    def full(*_):
        raise UserError("The disk is full.")

    monkeypatch.setattr(server, "save_with_bars", full)
    sent.holding = True
    save.click()
    reveal = button(top, "Show it in Finder")
    reveal.focus()
    wait_for_in(page, lambda: sent.routes)
    sent.release()
    expect(page.locator("#message")).to_have_text("The disk is full.")
    expect(reveal).to_be_focused()


def test_my_style_needs_no_folder_to_add_edit_and_forget_a_note(page, address):
    visit(page, address, "style")
    new = page.get_by_role("textbox", name="Something you like, or don’t")
    new.fill("Slow cuts")
    add_taste("like", "Calm music", "sound")
    expect(page.locator("#style")).to_contain_text("Calm music")
    expect(new).to_have_value("Slow cuts")
    button(page, "I like this").click()
    expect(new).to_have_value("")
    assert "Slow cuts" in [row["text"] for row in taste_rows([])]

    page.get_by_role("button", name=re.compile("^Slow cuts")).click()
    words = sheet(page).get_by_label("In your words")
    words.fill("Slower cuts")
    add_taste("like", "Warm colours", "look")
    expect(page.locator("#style")).to_contain_text("Warm colours")
    expect(words).to_have_value("Slower cuts")
    button(sheet(page), "Save").click()
    expect(sheet(page)).to_be_hidden()
    expect(page.locator("#style")).to_contain_text("Slower cuts")

    page.get_by_role("button", name=re.compile("^Slower cuts")).click()
    button(sheet(page), "Forget this").click()
    expect(page.locator("#style")).not_to_contain_text("Slower cuts")
    texts = sorted(row["text"] for row in taste_rows([]))
    assert texts == ["Calm music", "Warm colours"]
    assert page.url.endswith("#style")


def test_learn_my_style_fills_the_box_and_asks_for_a_trip_first(
    page, address, trip, tmp_path
):
    config = tmp_path / "home/.pocketmagpie/config.json"
    kept = config.read_bytes()
    config.unlink()
    learn = button(page, "Learn my style")
    for name in ("effects", "style"):
        visit(page, address, name)
        main = page.locator(f"#{name}")
        expect(main).to_contain_text("Open a trip first, then Claude can learn")
        expect(main.get_by_role("link", name="Open a trip")).to_be_visible()
        expect(learn).to_be_hidden()

    config.write_bytes(kept)
    effect_choices.tap("Flash", "liked")
    visit(page, address, "style")
    above, below = box_of(page.locator("#style .lead")), box_of(learn)
    assert below["y"] - above["y"] - above["height"] >= 16
    empty = page.locator(".talk-lines")
    box, suggestions = message_box(page), page.locator(".talk-ideas button").first
    for name in ("effects", "style"):
        visit(page, address, name)
        if name == "style":
            expect(page.locator("#style")).to_contain_text("You love (1)")
        learn.click()
        expect(box).to_have_value("Learn my style.")
        expect(empty).to_have_text("Press Send, and Claude asks you a question or two.")
    expect(suggestions).to_be_hidden()
    box.fill("")
    expect(suggestions).to_be_visible()
    expect(empty).to_contain_text("Say what you’d like different")

    box.fill("More of the sea.\n" * 30)
    box.evaluate("box => (box.scrollTop = 0)")
    learn.click()
    assert box.evaluate(
        "box => box.scrollHeight - box.scrollTop - box.clientHeight < 2"
    )
    full = "x" * 3990
    box.fill(full)
    learn.click()
    expect(box).to_have_value(full)
    expect(page.locator(".talk-problem")).to_contain_text("Your message is full")
    for width, height in ((320, 568), (640, 400), (667, 375)):
        page.set_viewport_size({"width": width, "height": height})
        send = box_of(button(page, "Send"))
        assert send["y"] >= 0 and send["y"] + send["height"] <= height, (width, height)
    box.press("Backspace")
    expect(page.locator(".talk-problem")).to_be_hidden()


def put_effect_question(folder, made):
    made.mkdir()
    video(made / "1.mp4", "90x136", 2)
    labels = ["Real laughs", "A quiet ending", "Torn like paper"]
    draft = questions.QuestionDraft(
        ask="Which do you want?",
        several=True,
        options=[questions.Option(label=label) for label in labels],
    )
    shown = questions.Media(kind="video", file="1.mp4", is_effect_example=True)
    media = questions.QuestionMedia(options=[[], [], [shown]])
    questions.media_folder(folder).mkdir(parents=True, exist_ok=True)
    questions.add_question(folder, draft, media, made)


def box_of(locator):
    locator.wait_for()
    return locator.bounding_box()


def test_a_card_of_effect_examples_is_easy_to_find_see_tick_and_send(
    page, address, trip, tmp_path, monkeypatch
):
    put_effect_question(trip, tmp_path / "made")
    visit(page, address)
    button(page, "Ask Claude").click()
    answer_it = button(page, "Answer Claude’s question")
    answer_it.press("Enter")
    expect(page).to_have_url(re.compile("#ask$"))
    expect(page.locator(".ask-title")).to_be_focused()
    chat_panel = page.get_by_role("complementary", name="Claude")
    cards = page.locator(".ask-card")
    example = page.locator(".ask-card video")
    first, other = box_of(cards.first), box_of(cards.last)
    assert first["x"] > 0
    assert other["x"] + other["width"] < box_of(chat_panel)["x"]

    page.wait_for_function("() => window.played.size")
    assert example.get_attribute("controls") is None
    assert example.get_attribute("tabindex") == "-1"
    ticked = page.get_by_role("checkbox", name="Torn like paper", exact=True)
    expect(ticked).to_have_count(1)
    assert example.evaluate("video => video.muted && video.loop")

    laughs, ending = box_of(cards.nth(1)), box_of(cards.nth(2))
    assert laughs["y"] == ending["y"] > first["y"] + first["height"]
    assert laughs["height"] < first["height"] / 2
    assert other["y"] > laughs["y"]
    assert other["width"] == box_of(page.locator(".ask-options"))["width"]

    none = button(page, "None of these")
    expect(none).to_be_enabled()
    example.click()
    page.get_by_text("Real laughs").click()
    expect(none).to_be_hidden()

    def no_room(*args, **kwargs):
        raise UserError("No room. Fix: make some")

    with monkeypatch.context() as broken:
        broken.setattr(server, "answer_question", no_room)
        button(page, "Send answer").press("Enter")
        expect(page.locator(".ask-bar")).to_contain_text("No room")
        expect(button(page, "Send answer")).to_be_focused()
        expect(page.locator("#message")).to_be_empty()

    page.set_viewport_size(PHONE)
    page.emulate_media(reduced_motion="reduce")
    page.reload()
    button(page, "Ask Claude").click()
    answer_it.click()
    expect(chat_panel).to_be_hidden()
    expect(page.locator(".ask-title")).to_be_focused()
    expect(example).to_be_visible()
    assert example.evaluate("video => video.paused && !video.autoplay")
    assert example.get_attribute("controls") is not None
    assert example.get_attribute("tabindex") is None

    name_size = "name => parseFloat(getComputedStyle(name).fontSize)"
    usual = page.locator(".ask-name").first.evaluate(name_size)
    page.evaluate("document.documentElement.style.fontSize = '200%'")
    assert page.locator(".ask-name").first.evaluate(name_size) == 2 * usual
    options = box_of(page.locator(".ask-options"))["width"]
    for each in range(3):
        assert box_of(cards.nth(each))["width"] == options
    assert page.evaluate(OFF_THE_SIDE) == []

    expect(ticked).to_be_checked()
    expect(page.get_by_role("checkbox", name="Real laughs")).to_be_checked()
    button(page, "Send answer").press("Enter")
    expect(page.locator(".ask-next")).to_be_focused()
    assert questions.question(trip, 1).answer.picked == [1, 3]
    button(page, "Ask Claude").click()
    expect(answer_it).to_be_hidden()


def test_a_look_is_deleted_only_after_a_question(page, address):
    techniques.folder().mkdir(parents=True, exist_ok=True)
    techniques.Technique(
        name="grid",
        about="Cells land one by one",
        by="claude",
        at=datetime.now().astimezone(),
        length=1.5,
        shots=2,
        holes=[],
        fragment={"clips": []},
    ).save(techniques.folder() / "grid.json")
    visit(page, address, "style")
    page.get_by_text("Looks to use again").click()
    page.get_by_role("button", name=re.compile("^grid")).click()
    button(sheet(page), "Delete this look").click()
    expect(sheet(page)).to_contain_text("It can’t be brought back")
    assert techniques.names() == ["grid"]
    button(sheet(page), "Keep it").click()
    button(sheet(page), "Delete this look").click()
    button(sheet(page), "Delete").click()
    expect(sheet(page)).to_be_hidden()
    expect(page.locator("#style")).to_contain_text("None yet")
    assert techniques.names() == []


def test_a_used_song_is_picked_renamed_played_and_deleted(
    page, address, trip, tmp_path, monkeypatch
):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    monkeypatch.setattr(
        "pocketmagpie.cards.recipe_fingerprints",
        lambda folder, video: {recipes.SONG_KEY: recipes.MISSING},
    )
    visit(page, address, "style")
    page.get_by_text("Songs you’ve used").click()
    expect(page.locator("#style")).to_contain_text("once a draft uses it")
    (tmp_path / "Before").mkdir()
    used_id = save_a_used_song(open_folder(tmp_path / "Before"))
    used_songs.rename_used(used_id, "Night drive")
    open_folder(trip.root)
    page.goto("about:blank")
    visit(page, address, "scenes")
    open_add(page)
    expect(page.locator("body")).not_to_contain_text("new song", ignore_case=True)
    button(sheet(page), "A song you’ve used From videos you’ve made").click()
    expect(sheet(page)).to_contain_text("0:03 · Before")

    button(sheet(page), "Use this: Night drive").click()

    expect(sheet(page)).to_contain_text("“Night drive” is in use. It’s 0:03")
    expect(sheet(page)).to_contain_text("Night drive is in use, 0:03 long")
    expect(sheet(page)).not_to_contain_text("A song you’ve used")
    button(sheet(page), "Close").click()
    page.goto(f"http://{address}/#wishes")
    expect(page.locator("#wishes")).to_contain_text("Song: Night drive.")
    expect(page.locator("#wishes .not-yet:visible")).to_have_count(1)
    page.goto(f"http://{address}/#scenes")
    changes = page.locator("#scenes .changes").get_by_role("status")
    expect(changes).to_have_text("New song")
    mark_changed_on_page(trip, "inspo", None, "ref")
    expect(changes).to_have_text("New song, your idea changed")

    visit(page, address, "style")
    page.get_by_text("Songs you’ve used").click()
    row = page.get_by_role("button", name=re.compile("^Night drive"))
    row.click()
    playing = "() => { const a = document.querySelector('#sheet audio'); return a && a.currentTime > 0 }"
    page.wait_for_function(playing)
    expect(sheet(page).get_by_label("Name")).to_be_hidden()
    button(sheet(page), "Rename").click()
    sheet(page).get_by_label("Name").fill("Road trip")
    button(sheet(page), "Save").click()
    expect(sheet(page)).to_be_hidden()
    page.get_by_role("button", name=re.compile("^Road trip")).click()
    button(sheet(page), "Delete").click()
    expect(sheet(page)).to_contain_text("Videos and drafts that use it keep it")
    button(sheet(page), "Keep it").click()
    button(sheet(page), "Delete").click()
    button(sheet(page), "Delete").click()
    expect(sheet(page)).to_be_hidden()
    expect(page.locator("#used-deleted")).to_have_text("“Road trip” is deleted.")
    expect(page.locator("#style")).to_contain_text("once a draft uses it")


def test_a_used_song_deleted_while_it_is_offered_is_dropped(
    page, address, trip, tmp_path, monkeypatch
):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    (tmp_path / "Before").mkdir()
    used_id = save_a_used_song(open_folder(tmp_path / "Before"))
    open_folder(trip.root)
    visit(page, address, "scenes")
    page.route("**/api/songs/used", lambda route: route.abort())
    open_add(page)
    retry = button(
        sheet(page), "A song you’ve used They couldn’t be loaded. Press to try again."
    )
    expect(retry).to_be_visible()
    page.unroute("**/api/songs/used")
    retry.click()
    offered = button(sheet(page), "A song you’ve used From videos you’ve made")
    expect(offered).to_be_focused()
    expect(page.locator("#message")).to_be_empty()
    offered.click()
    expect(button(sheet(page), "Play clicks")).to_be_focused()
    button(sheet(page), "Play clicks").click()
    button(sheet(page), "Pause clicks").click()
    expect(button(sheet(page), "Play clicks")).to_be_visible()
    assert not page.locator("#sheet audio").evaluate("audio => audio.ended")
    used_songs.remove_used(used_id)

    button(sheet(page), "Use this: clicks").click()

    expect(page.locator("#sheet")).to_contain_text("“clicks” was deleted.")
    expect(sheet(page)).not_to_contain_text(used_id)
    expect(button(sheet(page), "Use this: clicks")).to_have_count(0)


def test_a_kept_bit_of_this_trip_can_be_let_go(page, address, trip):
    draft = watch(page, address)
    note_box(page).click()
    button(page, "Keep this bit").click()
    expect(page.locator("#watch li").filter(has_text="Keep this bit")).to_contain_text(
        "Keeping"
    )
    expect(draft).to_be_visible()
    visit(page, address, "style")
    page.get_by_text("Kept for this trip").click()
    button(page, "Stop keeping").click()
    expect(page.locator("#style")).to_contain_text("Nothing is kept")
    assert comments(trip)[0].sort.keep is False


def test_an_idea_is_sent_back_and_another_picked(page, address, trip):
    keep_pitches(trip, 1, 2)
    visit(page, address, "ideas")
    page.get_by_role("button", name=re.compile("^Pitch 1")).click()
    why = sheet(page).get_by_role("textbox")
    why.fill("Too slow")
    button(sheet(page), "Send it back").click()
    expect(sheet(page)).to_be_hidden()
    expect(page.get_by_text("Sent back (1)")).to_be_visible()
    [one, two] = pitches(trip)
    assert (one.state, one.answer, two.state) == ("sent_back", "Too slow", "open")

    page.get_by_role("button", name=re.compile("^Pitch 2")).click()
    button(sheet(page), "Make this one").click()

    expect(message_box(page)).to_have_value("Make a first draft of the idea “Pitch 2”.")
    assert [each.state for each in pitches(trip)] == ["sent_back", "chosen"]


def with_a_job(step):
    job = {"step": step, "state": "running", "reason": "", "stopped": False}
    return lambda found: found | {"project": found["project"] | {"jobs": [job]}}


def with_drafts(**more):
    def change(found):
        drafted = {"latest": "draft", "draft_number": 2, "drafts": 2, "working": False}
        rows = [row | drafted | more for row in found["workflows"]]
        return found | {"workflows": rows}

    return change


def with_rows(**changed):
    empty = {"latest": None, "draft_number": None, "drafts": 0, "working": False}

    def change(found):
        rows = [
            row | empty | changed.get(row["id"].replace("-", "_"), {})
            for row in found["workflows"]
        ]
        return found | {"workflows": rows}

    return change


def test_home_names_shows_and_opens_every_video(page, address, trip):
    visit(page, address)
    home = page.locator("#home")
    button(home, "Rename: Your video").click()
    name = sheet(page).get_by_role("textbox")
    expect(name).to_have_value("")
    name.fill("By the sea")
    button(sheet(page), "Save").click()
    expect(sheet(page)).to_be_hidden()
    expect(home.get_by_role("region", name="By the sea")).to_be_visible()

    size = page.viewport_size
    page.set_viewport_size({"width": 390, "height": 800})
    button(home, "Rename: By the sea").click()
    name.fill("Sea sea sea sea sea sea sea sea sea sea")
    button(sheet(page), "Save").click()
    title = home.get_by_role("heading", name=re.compile("^Sea sea"))
    lines, beside = title.evaluate(
        """title => {
            const words = document.createRange();
            words.selectNodeContents(title);
            const lines = [...words.getClientRects()];
            const right = Math.max(...lines.map((line) => line.right));
            const pencil = title.nextElementSibling.getBoundingClientRect();
            return [lines.length, pencil.left - right];
        }"""
    )
    assert lines == 2
    assert beside < 44
    home.get_by_role("button", name=re.compile("^Rename: Sea sea")).click()
    name.fill("By the sea")
    button(sheet(page), "Save").click()
    expect(sheet(page)).to_be_hidden()
    page.set_viewport_size(size)

    page.goto("about:blank")
    for other in ("Quiet one", "Done one", "New one"):
        workflows.new_workflow(trip.root, other, copy=False, chat_running=False)
    workflows.switch_workflow(trip.root, "first", chat_running=False)
    quiet = {
        "latest": "draft",
        "draft_number": 2,
        "drafts": 2,
        "about": "Slow and quiet",
    }
    done = {"latest": "final", "draft_number": 1, "drafts": 1}
    answer_with(
        page,
        "**/api/workflows",
        with_rows(quiet_one={"working": True}, done_one=done | {"changes": 2}),
    )
    visit(page, address)
    other = home.get_by_role("region", name="Quiet one")
    expect(other).to_contain_text("Claude is working")
    expect(other.locator(".go")).to_have_count(0)
    expect(home.get_by_role("region", name="New one")).to_contain_text("No draft yet")
    changed = home.get_by_role("region", name="Done one")
    expect(changed).to_contain_text("2 changes are waiting.")
    expect(changed.locator(".go")).to_have_text("See your draft")
    expect(home.get_by_role("link", name="Effects")).to_be_visible()
    expect(home.get_by_role("link", name="My style")).to_be_visible()

    answer_with(page, "**/api/workflows", with_rows(quiet_one=quiet, done_one=done))
    expect(other.locator(".go")).to_have_text("Watch the draft")
    expect(other).to_contain_text("Slow and quiet")
    expect(home.locator(".idea-road .go")).to_have_count(2)

    button(home, "Rename: By the sea").click()
    name.fill("Quiet one")
    button(sheet(page), "Save").click()
    expect(sheet(page)).to_contain_text(TAKEN)
    expect(name).to_have_value("Quiet one")
    page.keyboard.press("Escape")

    step = other.get_by_role("button", name=re.compile("^Draft of Quiet one"))
    page.route(
        "**/api/workflows/switch",
        lambda route: route.fulfill(status=400, json={"error": "It is busy."}),
    )
    step.click()
    expect(other.get_by_role("alert")).to_have_text("It is busy.")
    expect(step).to_be_focused()
    expect(page).to_have_url(re.compile("#home$"))
    page.unroute("**/api/workflows/switch")
    step.click()
    expect(page).to_have_url(re.compile("#watch$"))
    expect(page.get_by_role("banner")).to_contain_text("Quiet one")

    visit(page, address)
    button(home, "Get your video: Done one").click()
    expect(page).to_have_url(re.compile("#finished$"))
    expect(page.get_by_role("banner")).to_contain_text("Done one")


def test_home_asks_for_a_folder(page, address, trip, monkeypatch, tmp_path):
    (tmp_path / "home/.pocketmagpie/config.json").unlink()
    monkeypatch.setattr(server, "choose_folder", lambda: trip.root)
    recent = {"recent": ["/trips/Sunny Coast", "/trips/Tokyo"]}
    answer_with(
        page,
        "**/api/folder",
        lambda found: found if found["folder"] else found | recent,
    )
    visit(page, address)
    expect(page.locator("#home")).to_contain_text("make a video of your trip")
    expect(button(page, "Sunny Coast")).to_be_visible()
    button(page, "Choose a folder").click()
    expect(page.locator("#home")).to_contain_text("Draft 2 is ready")


def test_another_trip_opens_from_home(page, address, trip, tmp_path):
    (tmp_path / "Other").mkdir()
    open_folder(tmp_path / "Other")
    open_folder(trip.root)
    visit(page, address)
    button(page, "Your trips").click()
    sheet(page).get_by_text("Open another trip").click()
    button(sheet(page), "Other").click()
    expect(page.get_by_role("banner")).to_contain_text("Other")


def test_graded_clips_show_before_and_after(page, address, trip):
    place = trip.artifacts / "sheets"
    place.mkdir(parents=True, exist_ok=True)
    for name in ("files-ab-1.jpg", "top.jpg"):
        ffmpeg("-f", "lavfi", "-i", "color=red:s=64x36", "-frames:v", "1", place / name)
    visit(page, address)
    button(page, "Your trips").click()
    sheet(page).get_by_text("Colours, before and after").click()
    pictures = sheet(page).get_by_alt_text("Your clips before and after")
    expect(pictures).to_have_count(1)
    expect(pictures).to_have_js_property("naturalWidth", 64)


def test_home_says_the_clips_are_being_prepared(page, address, tmp_path, monkeypatch):
    (tmp_path / "New").mkdir()
    folder = open_folder(tmp_path / "New")
    shutil.copy(SYNTHETIC / "landscape.mp4", folder.root)

    def make(*_):
        assert tools.stop.get().wait(10)
        raise KeyboardInterrupt

    monkeypatch.setattr("pocketmagpie.proxies._make", make)
    visit(page, address)
    home = page.locator("#home")
    expect(home).to_contain_text("Getting your clips ready")
    expect(home).to_contain_text("0 of 1 ready")
    button(home, "Stop").click()
    expect(home).to_contain_text("Some clips aren’t ready")
    button(home, "Get the rest ready").press("Enter")
    expect(home.locator(".clips-note")).to_be_focused()
    expect(home).to_contain_text("Getting your clips ready")
    button(home, "Stop").click()
    home.get_by_role("link", name=re.compile("^Clips ")).click()
    expect(
        page.get_by_role("button", name=re.compile("^Play landscape.mp4, "))
    ).to_be_visible()


def test_home_says_the_next_step_for_a_draft_claude_and_ideas(page, address, trip):
    visit(page, address)
    home = page.locator("#home")
    card = home.get_by_role("region", name="Your video")
    at = card.locator("[aria-current=step]")
    expect(home).to_contain_text("Draft 2 is ready")
    expect(at).to_contain_text("Draft")
    expect(card.locator(".go")).to_have_text("Watch the draft")
    expect(card.get_by_role("link", name=re.compile("^Export"))).to_have_count(1)
    with chat.chat_lock():
        page.wait_for_timeout(300)
        expect(home).to_contain_text("Draft 2 is ready")
    answer_with(page, "**/api/talk", lambda found: found | {"working": True})
    expect(card).to_contain_text("Claude is working")
    expect(at.locator(".is-circling")).to_have_count(1)
    expect(card.locator(".go")).to_have_count(0)
    page.unroute_all(behavior="wait")
    for step, title, stop in (
        ("draft", "draft is", "Draft"),
        ("final", "video is", "Export"),
    ):
        answer_with(page, "**/api/status", with_a_job(step))
        expect(card).to_contain_text(f"Your {title} being made")
        expect(at.locator(".is-circling")).to_have_count(1)
        expect(at).to_contain_text(stop)
        expect(at).to_contain_text("Making it")
        page.unroute_all(behavior="wait")
    scenes_step = card.get_by_role("link", name=re.compile("^Scenes"))
    answer_with(page, "**/api/scenes", lambda found: found | {"waiting": 1})
    with page.expect_response("**/api/scenes"):
        pass
    with page.expect_response("**/api/scenes"):
        pass
    expect(scenes_step).to_contain_text("Chosen")
    expect(card).to_contain_text("Have a look, then tell Claude what to change.")
    page.unroute_all(behavior="wait")
    add_comment(trip, "Shorter", 0.5, revision=2, alternative="a")
    expect(card).to_contain_text("You added 1 note after this draft.")
    more = {"added": 1, "taken_out": 2, "new_song": True}
    answer_with(page, "**/api/scenes", lambda found: found | more)
    expect(card).to_contain_text(
        "You added 1 scene and 1 note, took out 2 scenes and picked a new song"
        " after this draft."
    )
    page.unroute_all(behavior="wait")

    def saved_last(found):
        videos = [video | {"final": True} for video in found["project"]["videos"][:1]]
        videos += found["project"]["videos"][1:]
        return found | {"project": found["project"] | {"videos": videos}}

    answer_with(page, "**/api/status", saved_last)
    expect(card).to_contain_text("You have changes waiting")
    expect(card).to_contain_text("after this draft. Make a new draft when you’re")
    expect(at).to_contain_text("Changed")
    expect(card.get_by_role("link", name=re.compile("^Export"))).to_contain_text(
        "Saved"
    )
    expect(card.locator(".go")).to_have_text("See your draft")

    def only_saved(found):
        videos = [video | {"final": True} for video in found["project"]["videos"]]
        return found | {"project": found["project"] | {"videos": videos}}

    page.unroute_all(behavior="wait")
    answer_with(page, "**/api/status", only_saved)
    expect(card.locator(".go")).to_have_text("Make a draft")
    expect(card).to_contain_text("You added 1 note. Make a new draft when")
    page.unroute_all(behavior="wait")
    keep_pitches(trip, 1)
    shutil.rmtree(trip.output)
    expect(home).to_contain_text("Claude has 1 idea for you")
    expect(card.get_by_role("link", name=re.compile("^Export"))).to_have_count(0)
    expect(at.get_by_role("link")).to_have_attribute("href", "#ideas")
    expect(card.locator(".go")).to_have_count(1)
    answer_with(page, "**/api/scenes", lambda found: found | {"waiting": 1})
    expect(scenes_step).to_contain_text("Changed")
    page.unroute_all(behavior="wait")
    button(home, "See the ideas").click()
    expect(page.get_by_role("button", name=re.compile("^Pitch 1"))).to_be_visible()

    def one_chosen(found):
        open_one = found["pitches"][0]
        return found | {"pitches": [open_one | {"state": "chosen"}, open_one]}

    answer_with(page, "**/api/pitches", one_chosen)
    visit(page, address)
    expect(card).to_contain_text("Your first draft can be made")
    expect(card).not_to_contain_text("idea for you")
    expect(card.get_by_role("link", name=re.compile("^Idea"))).to_have_attribute(
        "href", "#wishes"
    )
    button(card, "More for Your video").click()
    expect(button(card, "Ideas from Claude: Your video")).to_be_visible()

    def without_a_cut(found):
        return found | {"project": found["project"] | {"cut": None}}

    answer_with(page, "**/api/status", without_a_cut)
    expect(card).to_contain_text("Your first draft can be made")
    expect(card).to_contain_text("You picked an idea.")
    expect(at).to_contain_text("Make it")
    expect(at.get_by_role("link")).to_have_attribute("href", "#watch")
    expect(card.locator(".go")).to_have_text("Make the first draft")
    page.unroute_all(behavior="wait")

    set_brief(trip, {"director": Director.movie})
    road = {"label": "Road", "detail": "They lose it."}
    add_question_of(trip, {"story": True, "options": [road]})
    visit(page, address)
    with chat.chat_lock():
        expect(home).to_contain_text("Claude has a story for you")
    line = page.locator("#asked")
    expect(line).to_be_hidden()
    size = page.viewport_size
    page.set_viewport_size({"width": 1280, "height": 1100})
    button(home, "See your story").click()
    expect(page.locator("#wishes .story")).to_contain_text("They lose it.")
    wait_for_in(page, lambda: page.locator("#story-title").bounding_box()["y"] < 400)
    page.set_viewport_size(size)
    expect(line).to_be_hidden()
    visit(page, address, "clips")
    expect(line).to_have_text("See your story")

    for name in ("scenes", "watch"):
        visit(page, address, name)
        place = page.locator(f"#{name}")
        expect(place.locator(".changes a")).to_be_visible(visible=name == "scenes")
        expect(button(place, "Make draft 3")).to_have_count(0)
        expect(line).to_be_hidden()
    empty = page.locator("#watch").get_by_role("link", name="Agree on your story first")
    expect(empty).to_have_count(1)
    expect(button(page, "Make the first draft")).to_have_count(0)
    add_question_of(trip, {"ask": "Which colours?"})
    expect(line.get_by_role("link", name="Claude has a question")).to_be_visible()
    withdraw_question(trip, 2)
    visit(page, address, "finished")
    line.get_by_role("link", name="See your story").click()
    expect(page).to_have_url(re.compile("#wishes$"))
    expect(page.locator("#story-title")).to_be_focused()

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PMAG_ACTOR", "you-ui")
        questions.answer_question(trip, 1, [], "more sea")
    visit(page, address, "scenes")
    bar = page.locator("#scenes .changes")
    expect(bar).to_contain_text("Your story needs you")
    expect(bar.get_by_role("link", name="See your story")).to_be_visible()
    expect(button(page, "Make draft 3")).to_have_count(0)
    visit(page, address, "watch")
    empty = page.locator("#watch .empty")
    expect(empty).to_contain_text("Your story needs you.")
    empty.get_by_role("link", name="See your story").click()
    expect(page.locator("#story-title")).to_be_focused()

    visit(page, address)
    expect(home).to_contain_text("Claude hasn’t read your words yet")
    expect(home).to_contain_text("Tell Claude again, or use Claude’s story.")
    with changed_questions(trip) as kept:
        kept[0].read = True
    expect(home).to_contain_text("Claude answered in the chat")
    answer_with(page, "**/api/talk", lambda found: found | {"terminal_listens": True})
    expect(home).to_contain_text("Claude writes your version")
    button(home, "See your story").click()
    expect(page.locator("#story-title")).to_be_focused()
    visit(page, address, "scenes")
    expect(bar).to_contain_text("Your story isn’t ready yet")
    add_question_of(trip, {"ask": "Which colours?"})
    visit(page, address)
    answer = button(card, "Answer it")
    expect(answer).to_be_visible()
    expect(line).to_be_hidden()
    answer.click()
    expect(page).to_have_url(re.compile("#ask$"))
    page.route(
        "**/api/status", lambda route: route.fulfill(status=400, json={"error": BROKEN})
    )
    page.goto(f"http://{address}/#home")
    expect(home).to_contain_text(BROKEN)
    expect(line).to_be_visible()
    page.wait_for_timeout(300)
    expect(page.get_by_text(BROKEN)).to_have_count(1)
    page.goto(f"http://{address}/#style")
    expect(page.locator("#message")).to_have_text(BROKEN)


def long_words(trip):
    word = "a" * 120
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PMAG_ACTOR", "you-ui")
        set_note(trip, "c002", word)
    add_moment(trip, "c002", 0, 1, "b" * 30, "", word)
    add_comment(trip, word, 0.5, revision=2, alternative="a")
    add_taste("like", word, "pacing")
    keep_pitches(trip, 1)
    saved_final(trip, "trip-reels_vertical-r2-2222bbbb.mp4", "90x160", 5)


def taken_on(folder, taken):
    held = library(folder)
    for file in held.files:
        file.taken = taken.get(file.path)
    held.save(folder.analysis / "library.json")


def test_clips_shows_the_folder_by_day_under_the_files_own_names(
    new_page, address, trip
):
    page = new_page(timezone_id="America/Los_Angeles")
    taken = {"c.mp4": "2020-10-12T23:30:00+09:00", "a.mp4": "2020-10-13T00:30:00+14:00"}
    taken_on(trip, {name: datetime.fromisoformat(at) for name, at in taken.items()})

    visit(page, address, "clips")

    clips = page.locator("#clips")
    expect(clips.get_by_role("heading", level=3)).to_have_text(
        ["Day 1, 12 October 2020", "Day 2, 13 October 2020", "No date"]
    )
    expect(clips.locator("li")).to_have_text(["c.mp40:03", "a.mp40:03", "b.mp40:03"])
    tile = button(clips, "Play b.mp4, 0:03")
    tile.focus()
    taken["b.mp4"] = "2020-10-14T12:00:00+09:00"
    taken_on(trip, {name: datetime.fromisoformat(at) for name, at in taken.items()})
    expect(clips.get_by_role("heading", level=3)).to_have_count(3)
    expect(clips).not_to_contain_text("No date")
    expect(tile).to_be_focused()
    expect(clips).to_contain_text("3 videos. Choose what goes in your video in Scenes.")
    expect(clips.get_by_role("checkbox")).to_have_count(0)


def test_a_clip_opened_from_clips_plays_without_choosing(page, address, trip):
    visit(page, address)
    page.locator("#home").get_by_role("link", name=re.compile("^Clips ")).click()
    tile = button(page, "Play a.mp4, 0:03")
    button(page, "Play b.mp4, 0:03").dblclick(delay=150)
    wait_for_in(
        page, lambda: page.evaluate("!document.querySelector('#sheet video').paused")
    )
    page.keyboard.press("Escape")

    tile.dblclick(position={"x": 5, "y": 5})

    expect(sheet(page).get_by_role("heading")).to_have_text("a.mp4")
    assert page.evaluate("getSelection().toString()") == ""
    expect(sheet(page)).to_contain_text("0:03")
    wait_for_in(
        page, lambda: page.evaluate("!document.querySelector('#sheet video').paused")
    )
    expect(sheet(page).get_by_role("checkbox")).to_have_count(0)
    expect(sheet(page).get_by_role("slider")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(sheet(page)).to_be_hidden()
    expect(tile).to_be_focused()

    page.get_by_role("link", name="Next: pick the ones for your video").click()
    quiet_start = page.get_by_role("button", name=re.compile("^Look at A quiet start"))
    quiet_start.click()
    expect(sheet(page).get_by_role("slider")).to_have_count(2)
    part_start = sheet(page).get_by_role("slider", name="Where the part starts")
    handle = part_start.bounding_box()
    page.keyboard.press("Escape")
    sent = []
    page.on("request", lambda each: each.method == "POST" and sent.append(each))
    quiet_start.click()
    expect(part_start).to_be_visible()
    page.mouse.click(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    checkbox(sheet(page), "In the video").click()
    wait_for_in(page, lambda: not ticked(trip, "c001"))
    assert len(sent) == 1


def test_clips_says_how_many_are_ready_and_gets_the_rest(page, address, trip):
    bring_back = take_copy_away(trip, "c001")
    working = stub_preparing(page)
    visit(page, address, "clips")
    clips = page.locator("#clips")
    clips.get_by_role("button", name=re.compile("getting ready$")).click()
    scene = sheet(page)
    expect(scene.get_by_text(GETTING_READY)).to_be_visible()
    expect(scene.get_by_text("2 of 3 clips are ready.")).to_be_visible()
    working["working"] = False
    expect(scene.get_by_text(NOT_READY)).to_be_visible()
    button(scene, "Get it ready").click()
    expect(scene.get_by_text(COULD_NOT)).to_be_visible()
    before = scene.bounding_box()["y"]
    bring_back()
    expect(scene.locator("video")).to_have_js_property("paused", False)
    expect(scene.get_by_text(COULD_NOT)).to_be_hidden()
    assert scene.bounding_box()["y"] == pytest.approx(before, abs=1)
    button(scene, "Close").click()
    take_copy_away(trip, "c001")
    working["working"] = True
    expect(clips).to_contain_text("2 of 3 ready. It carries on if you look around.")
    expect(
        clips.get_by_role("button", name=re.compile("getting ready$"))
    ).to_have_count(1)
    video(trip.root / "d.mp4", "160x90", 1, hue=40)
    expect(clips).to_contain_text("Look for new clips once these are ready.")
    expect(button(clips, "Look for new clips")).to_have_count(0)
    working["working"] = False
    expect(clips).to_contain_text("Something changed in your folder.")
    expect(button(clips, "Look for new clips")).to_be_visible()
    expect(button(clips, "Get the rest ready")).to_have_count(0)
    get_the_rest_shows_after_the_press = """() => {
        document.querySelector("#look").click();
        return Boolean(document.querySelector("#get-rest"));
    }"""
    assert not page.evaluate(get_the_rest_shows_after_the_press)
    (trip.root / "d.mp4").unlink()
    expect(clips).to_contain_text("1 clip isn’t ready.")
    expect(button(clips, "Get the rest ready")).to_be_visible()
    expect(clips.locator("li").filter(has_text="not ready yet")).to_have_count(1)
    preparing = Held(page, "**/api/prepare", answered=False)
    preparing.holding = True
    button(clips, "Get the rest ready").press("Enter")
    expect(clips).to_contain_text("2 of 3 ready.")
    expect(clips.get_by_role("heading", name="Your clips")).to_be_focused()
    wait_for_in(page, lambda: preparing.routes)


def test_new_clips_are_added_from_clips(page, address, trip, monkeypatch):
    opened = []
    monkeypatch.setattr("pocketmagpie.server.open_in_finder", opened.append)
    busy = {}
    answer_with(
        page,
        "**/api/status",
        lambda found: found | {"project": found["project"] | busy},
    )
    preparing = Held(page, "**/api/prepare", answered=False)
    visit(page, address, "clips")
    clips = page.locator("#clips")
    button(clips, "Add clips").click()
    expect(clips).to_contain_text("Put your clips in the folder that opened")
    assert opened == [trip.root]
    video(trip.root / "d.mp4", "160x90", 1, hue=40)
    ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=64x36", "-frames:v", "1", trip.root / "e.jpg"
    )
    (trip.root / "broken.mp4").write_bytes(b"not a video")

    preparing.holding = True
    button(clips, "Look for new clips").click()
    wait_for_in(page, lambda: preparing.routes)
    route, _ = preparing.routes.pop()
    route.fulfill(status=400, json={"error": "The disk is full."})
    expect(page.get_by_text("The disk is full.")).to_be_visible()
    expect(clips).to_contain_text("Put your clips in the folder that opened")
    button(clips, "Look for new clips").press("Enter")
    expect(clips.get_by_role("heading", name="Your clips")).to_be_focused()
    page.goto(f"http://{address}/#scenes")
    page.goto(f"http://{address}/#clips")
    expect(clips).to_contain_text("Looking. This can take a few minutes.")
    expect(button(clips, "Look for new clips")).to_have_count(0)
    wait_for_in(page, lambda: preparing.routes)
    preparing.holding = False
    preparing.release()

    expect(clips.get_by_text("Found 2 new clips.")).to_be_visible(timeout=20_000)
    expect(page.locator("#message")).to_be_empty()
    expect(button(clips, "Play d.mp4, 0:01")).to_be_visible()
    expect(button(clips, "Look at e.jpg, Photo")).to_be_visible()
    expect(clips).to_contain_text("4 videos and 1 photo.")
    expect(clips).not_to_contain_text("Put your clips in the folder")
    clips.get_by_text("1 file can’t be used").click()
    expect(clips.get_by_text("broken.mp4")).to_be_visible()
    button(clips, "Add clips").click()
    preparing.holding = True
    button(clips, "Look for new clips").click()
    wait_for_in(page, lambda: preparing.routes)
    page.goto(f"http://{address}/#scenes")
    preparing.holding = False
    preparing.release()
    expect(page.locator("#message")).to_have_text("No new clips in the folder.")
    add = open_add(page)
    add.get_by_role("button", name=re.compile("^More clips")).click()
    video(trip.root / "i.mp4", "160x90", 1, hue=200)
    button(add, "Look for new clips").click()
    expect(add).to_contain_text("Found 1 new clip. It’s in Clips.")
    button(add, "Close").click()
    page.goto(f"http://{address}/#clips")
    expect(button(clips, "Play i.mp4, 0:01")).to_be_visible()
    expect(clips.get_by_text("No new clips in the folder.")).to_have_count(0)
    button(clips, "Add clips").click()
    expect(clips).to_contain_text("Put your clips in the folder that opened")
    video(trip.root / "g.mp4", "160x90", 1, hue=120)
    scan(trip)
    expect(clips.get_by_text("Found 1 new clip.")).to_be_visible()
    for _ in range(2):
        with page.expect_response("**/api/scenes"):
            pass
    expect(clips.get_by_text("Found 1 new clip.")).to_be_visible()
    expect(button(clips, "Look for new clips")).to_have_count(0)
    (trip.root / "g.mp4").unlink()
    expect(clips).to_contain_text("Something changed in your folder.")
    scan(trip)
    expect(button(clips, "Look for new clips")).to_have_count(0)
    expect(clips.get_by_text("Found 1 new clip.")).to_have_count(0)
    expect(button(clips, "Play g.mp4, 0:01")).to_have_count(0)
    looks = Held(page, "**/api/scenes")
    looks.holding = True
    wait_for_in(page, lambda: looks.routes)
    video(trip.root / "g.mp4", "160x90", 1, hue=120)
    scan(trip)
    looks.holding = False
    button(clips, "Add clips").click()
    expect(clips).to_contain_text("Put your clips in the folder that opened")
    looks.release()
    expect(button(clips, "Play g.mp4, 0:01")).to_be_visible()
    expect(clips).to_contain_text("Put your clips in the folder that opened")
    video(trip.root / "h.mp4", "160x90", 1, hue=160)
    preparing.holding = True
    button(clips, "Look for new clips").click()
    wait_for_in(page, lambda: preparing.routes)
    route, _ = preparing.routes.pop()
    route.fetch()
    route.fulfill(status=400, json={"error": "One file couldn’t be converted."})
    expect(clips.get_by_text("Found 1 new clip.")).to_be_visible()
    expect(clips).not_to_contain_text("Put your clips in the folder")
    preparing.holding = False
    busy["ours"] = True
    video(trip.root / "f.mp4", "160x90", 1, hue=80)
    expect(clips).to_contain_text("PocketMagpie is still busy.")
    expect(button(clips, "Look for new clips")).to_have_count(0)
    page.goto(f"http://{address}/#scenes")
    names = page.locator("#scenes").get_by_role("heading", level=3)
    expect(names.last).to_have_text("The rest")
    button(page, "Find or sort").click()
    for words in ("a.mp4", "c001"):
        page.get_by_label("Find a scene").fill(words)
        expect(page.locator("#scenes li")).to_have_count(1)


def wish_words(page):
    return page.get_by_role("textbox", name="What should it feel like?")


def director(page, name):
    return page.get_by_role("radio", name=re.compile(f"^{name} director"))


def test_your_words_give_way_to_an_idea_and_come_back(page, address, trip):
    visit(page, address, "wishes")
    box = wish_words(page)
    box.fill("Lots of sea")
    box.blur()
    wait_for_in(page, lambda: brief(trip).mood == "Lots of sea")

    chip = button(page, "Cinematic")
    chip.click()
    expect(box).to_have_value(re.compile("^Like a film"))
    expect(chip).to_have_attribute("aria-pressed", "true")
    wait_for_in(page, lambda: brief(trip).mood.startswith("Like a film"))
    chip.click()
    expect(box).to_have_value("Lots of sea")
    chip.click()
    wait_for_in(page, lambda: brief(trip).mood.startswith("Like a film"))
    page.reload()
    button(page, "Bring my words back").click()
    expect(box).to_have_value("Lots of sea")
    wait_for_in(page, lambda: brief(trip).mood == "Lots of sea")

    page.reload()
    button(page, "Show starting points").click()
    expect(button(page, "Cinematic")).to_be_focused()


def test_what_is_chosen_outlasts_polls_and_words_being_typed_do_too(
    page, address, trip
):
    visit(page, address, "wishes")
    expect(director(page, "Highlights")).to_be_checked()
    stale = Held(page, "**/api/wishes")
    stale.holding = True
    wait_for_in(page, lambda: stale.routes)
    stale.holding = False
    director(page, "Movie").check()
    wait_for_in(page, lambda: brief(trip).director == "movie")
    stale.holding = True
    wait_for_in(page, lambda: len(stale.routes) > 1)
    stale.release()
    page.wait_for_timeout(200)
    assert director(page, "Movie").is_checked()
    stale.holding = False
    while stale.routes:
        stale.release()
    page.get_by_label("Length").select_option("30 seconds")
    wait_for_in(page, lambda: brief(trip).length == "30 seconds")
    expect(director(page, "Movie")).to_be_checked()

    box = wish_words(page)
    box.fill("Half a thou")
    set_brief(trip, {"mood": "Said in the chat", "length": "45 s"})
    expect(page.get_by_label("Length")).to_have_value("45 s")
    expect(box).to_have_value("Half a thou")
    page.reload()
    expect(box).to_have_value("Half a thou")
    wait_for_in(page, lambda: brief(trip).mood == "Half a thou")
    box.fill("")
    page.reload()
    expect(page.get_by_label("Length")).to_have_value("45 s")
    wait_for_in(page, lambda: brief(trip).mood == "")
    expect(box).to_have_value("")


def test_a_choice_that_the_server_refuses_is_put_back(page, address, trip):
    page.set_viewport_size({"width": 360, "height": 740})
    visit(page, address, "wishes", key=False)
    director(page, "Cinematic").click()
    reason = page.get_by_role("alert").filter(has_text="can only look")
    expect(reason).to_be_in_viewport(ratio=1)
    assert reason.bounding_box()["y"] < director(page, "Highlights").bounding_box()["y"]
    director(page, "Movie").click()
    expect(page.locator("#wishes .directors")).to_have_accessible_description(
        re.compile("can only look")
    )
    expect(director(page, "Highlights")).to_be_checked()
    box = wish_words(page)
    box.fill("Lots of sea")
    with page.expect_response("**/api/wishes"):
        box.blur()
    expect(box).to_have_value("Lots of sea")

    rows = [
        colour_choices.ChoiceRow(choice, 30, library(trip).files[:3])
        for choice in (ColourChoice.warm_and_cool, ColourChoice.soft_and_pale)
    ]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(colour_choices, "colour_choices", lambda _: rows)
        page.locator("#wish-colours summary").click()
        warm = page.locator("#colour-warm_and_cool")
        warm.click()
        under = warm.locator("+ [role=alert]")
        expect(under).to_contain_text("can only look")
        expect(under).to_be_in_viewport(ratio=1)

    page.route("**/api/wishes", lambda route: route.abort())
    director(page, "Movie").click()
    stopped = page.locator("#wishes .warning:visible").filter(has_text="isn’t running")
    expect(stopped).to_have_count(1)
    page.unroute("**/api/wishes")
    expect(stopped).to_have_count(0)


def test_a_read_from_before_a_failed_choice_keeps_the_reason(page, address, trip):
    visit(page, address, "wishes")
    expect(director(page, "Movie")).to_be_visible()
    stale = Held(page, "**/api/wishes")
    stale.holding = True
    wait_for_in(page, lambda: stale.routes)
    page.route("**/api/wishes", lambda route: route.abort())
    director(page, "Movie").click()
    stopped = page.locator("#wishes .warning:visible").filter(has_text="isn’t running")
    expect(stopped).to_have_count(1)
    with page.expect_response("**/api/wishes"):
        stale.release()
    page.wait_for_timeout(200)
    expect(stopped).to_have_count(1)


def test_a_change_after_a_draft_is_marked_and_sent_to_claude(
    page, address, trip, claude, monkeypatch
):
    monkeypatch.setattr(talk, "NEXT_DRAFT_MESSAGE", "slow")
    (trip.artifacts / "audio").mkdir(exist_ok=True)
    (trip.artifacts / "audio/song.flac").touch()
    Brief(length="45 s").save(trip.artifacts / "brief.json")
    visit(page, address)
    button(page, "Your trips").click()
    link = sheet(page).get_by_role("link", name="Change your idea")
    assert link.bounding_box()["height"] >= 44
    link.click()
    expect(sheet(page)).to_be_hidden()
    page.goto(f"http://{address}/#home")
    page.locator("#home").get_by_role("link", name=re.compile("^Idea ")).click()
    expect(page.get_by_role("link", name="Watch your draft")).to_be_visible()
    expect(page.locator("#wish-make")).to_be_hidden()
    expect(page.get_by_role("link", name="Or see a few ideas first")).to_be_hidden()
    expect(page.locator("#wishes")).to_contain_text("Song: Your song. Inspo: ref.")
    light = checkbox(page, "Light that guides the eye")
    expect(light).not_to_be_checked()
    make = page.locator("#wish-make")
    wish_words(page).fill("Slow")
    expect(make).to_be_visible()
    wish_words(page).fill("")
    expect(make).to_be_hidden()
    note = add_comment(trip, "Too fast", 0.5, revision=2, alternative="a")
    expect(make).to_be_visible()
    remove_comment(trip, note.id)
    expect(make).to_be_hidden()

    polls = []
    page.route(
        "**/api/wishes",
        lambda route: (
            polls.append(route) if route.request.method == "GET" else route.continue_()
        ),
    )
    wait_for_in(page, lambda: polls)
    held = len(polls)
    with page.expect_response(lambda answer: answer.request.method == "POST"):
        director(page, "Cinematic").check()
    wait_for_in(page, lambda: len(polls) > held)
    assert make.is_visible()
    page.unroute("**/api/wishes")
    light.check()
    said = page.locator("#wish-announce")
    expect(said).to_have_attribute("aria-live", "polite")
    expect(said).to_contain_text("Light that guides the eye: Not in your draft yet.")
    mark_changed_on_page(trip, "inspo", None, "ref")
    expect(said).to_have_text("Song and inspo: Not in your draft yet.")

    expect(page.locator("#wishes .not-yet:visible")).to_have_text(
        [
            "Not in your draft yet. Press Make draft 3 to bring it in.",
            "Not in your draft yet.",
            "Not in your draft yet.",
        ]
    )
    expect(light).to_have_accessible_description(
        re.compile("dims the rest.*Not in your draft yet")
    )
    page.get_by_label("Length").select_option("30 seconds")
    kept = page.locator("#wish-length").get_by_role("option", name="45 s", exact=True)
    expect(kept).to_have_count(1)
    page.goto(f"http://{address}/#scenes")
    expect(page.locator("#scenes .changes")).to_contain_text("Your idea changed")
    page.goto(f"http://{address}/#wishes")
    button(page, "Make draft 3").click()
    expect(panel(page)).to_contain_text("Claude is working")
    expect(button(page, "Make draft 3")).to_be_disabled()
    expect(page.locator("#wishes")).to_contain_text("Claude is working. You can still")
    expect(page.locator("#wishes .not-yet:visible").first).to_contain_text(
        "at its next step"
    )
    [call] = claude()
    assert call["text"] == "slow"
    claude.go()
    expect(button(page, "Make draft 3")).to_be_enabled()


def test_a_first_video_is_described_and_made_with_the_words_still_in_the_box(
    page, address, trip, monkeypatch
):
    sent = []
    monkeypatch.setattr(server._talk, "send", lambda folder, text: sent.append(text))
    shutil.rmtree(trip.output)
    shutil.rmtree(trip.artifacts / "edits")
    visit(page, address)
    expect(button(page, "Describe your video")).to_be_visible()
    expect(
        page.locator("#home").get_by_role("link", name=re.compile("^(Draft|Export)"))
    ).to_have_count(0)
    button(page, "Describe your video").click()
    expect(checkbox(page, "Light that guides the eye")).to_be_checked()
    expect(page.get_by_role("link", name="Or see a few ideas first")).to_be_visible()
    page.set_viewport_size({"width": 360, "height": 740})
    wish_words(page).fill("Lots\u200bof sea")
    button(page, "Make my video").evaluate("part => part.scrollIntoView(false)")
    button(page, "Make my video").click()
    pointer = page.get_by_role("status").filter(has_text="What should it feel like?")
    expect(pointer).to_be_in_viewport(ratio=1)
    expect(pointer).not_to_contain_text("hidden character")
    expect(page.get_by_role("alert").filter(has_text="hidden character")).to_have_count(
        1
    )
    expect(button(page, "Make my video")).to_be_enabled()
    with page.expect_response(
        lambda answer: answer.request.method == "POST" and not answer.ok
    ):
        button(page, "Make my video").click()
    expect(button(page, "Make my video")).to_be_enabled()
    assert sent == []
    wish_words(page).fill("Lots of sea")

    button(page, "Make my video").click()

    wait_for_in(page, lambda: sent == [talk.NEXT_DRAFT_MESSAGE])
    saved = brief(trip)
    assert (saved.mood, saved.one_pass, saved.guiding_light) == (
        "Lots of sea",
        True,
        True,
    )
    expect(page.locator("#wishes .warning:visible")).to_have_count(0)
    page.get_by_label("Length").select_option("30 seconds")
    expect(page.locator("#wishes .not-yet:visible")).to_have_text(
        "Claude doesn’t have this yet. Press Make my video to bring it in."
    )

    def one_still_coming(found):
        clips = found["project"]["clips"]
        clips = clips | {"total": clips["ready"] + 1}
        return found | {"project": found["project"] | {"clips": clips}}

    answer_with(page, "**/api/status", one_still_coming)
    visit(page, address)
    expect(page.locator("#home")).to_contain_text("You can start now.")


def test_a_story_is_picked_wished_for_and_changed_on_your_idea(
    page, address, trip, monkeypatch
):
    heard = []

    def refuse(folder, text):
        raise UserError("Claude is busy.")

    def hear():
        monkeypatch.setattr(
            server._talk, "send", lambda folder, text: heard.append(text)
        )

    hear()
    shutil.rmtree(trip.output)
    shutil.rmtree(trip.artifacts / "edits")
    set_brief(trip, {"one_pass": True})
    road = {"label": "Road", "detail": "They lose it."}
    sea = {"label": "Sea", "detail": "They find it."}

    def offer(*options):
        why = "I would make the first."
        add_question_of(trip, {"story": True, "detail": why, "options": list(options)})

    talk_state = {"working": False, "terminal_listens": True}
    answer_with(page, "**/api/talk", lambda found: found | talk_state)
    visit(page, address, "wishes")
    page.get_by_role("radio", name=re.compile("^Movie director")).check()
    story = page.locator("#wishes .story")
    title = story.get_by_role("heading")
    box = page.get_by_label("Want something different?")
    make = page.locator("#wish-make")
    send = page.locator("#story-send")
    expect(story).to_contain_text(
        "Press Make my video, and Claude suggests a few stories"
    )
    talk_state.update(working=True, terminal_listens=False)
    expect(story).to_contain_text("When Claude is done, press Make my video.")
    of_director = page.locator("#wish-note-director")
    expect(of_director).to_have_text("Claude doesn’t have this yet.")
    talk._add(trip, talk._line("you", talk.NEXT_DRAFT_MESSAGE))
    expect(title).to_have_text("Claude is looking for stories in your clips")
    expect(of_director).to_be_hidden()
    talk_state["working"] = False
    expect(of_director).to_be_visible()

    offer(road, sea)
    expect(title).to_have_text("Pick your story")
    expect(story.get_by_text("Claude: I would make the first.")).to_be_visible()
    expect(story).to_contain_text("Your video is only made once you agree.")
    expect(send).to_be_disabled()
    expect(send).to_have_accessible_description(
        "Pick one, or write what you would like."
    )
    expect(make).to_be_disabled()
    expect(page.locator("#wishes .make")).to_contain_text("Pick a story first")
    expect(page.get_by_role("link", name="Or see a few ideas first")).to_have_count(0)
    not_yet = page.locator("#wishes .not-yet:visible")
    expect(not_yet).to_have_count(0)
    page.get_by_label("Length").select_option("30 seconds")
    expect(not_yet).to_have_text("Claude doesn’t have this yet.")

    box.fill("about the food")
    page.reload()
    expect(box).to_have_value("about the food")
    offer(road)
    expect(title).to_have_text("Is this your story?")
    expect(story).to_contain_text("Claude changed your story.")
    expect(page.locator("#wishes .make")).to_contain_text("Agree on your story first")
    expect(box).to_have_value("about the food")
    with monkeypatch.context() as patched:
        patched.setattr(server, "_is_telling", lambda folder: True)
        talk_state["terminal_listens"] = True
        button(page, "Send to Claude").click()
        expect(title).to_have_text("Claude writes your version")
        expect(story.get_by_role("figure")).to_contain_text("about the food")
        expect(story.locator(".story-told")).to_be_hidden()
        talk_state["terminal_listens"] = False
    words = page.locator("#story-words")
    expect(title).to_have_text("Claude hasn’t read your words yet")
    expect(page.locator("#wishes .make")).to_contain_text("Tell Claude again first")
    expect(story).to_contain_text("Claude stopped before reading them.")
    expect(page.get_by_label("You wrote")).to_have_value("about the food")
    words.fill("more sea")
    expect(send).to_have_text("Send to Claude")
    expect(story.get_by_role("figure")).to_contain_text("about the food")
    words.fill("")
    button(page, "Tell Claude again").click()
    wait_for_in(page, lambda: heard == [server.ANSWERED_MESSAGE.format(2)] * 2)
    expect(words).to_have_value("about the food")
    expect(button(page, "Tell Claude again")).to_be_enabled()
    button(page, "Use Claude’s story instead").click()
    expect(title).to_have_text("Is this your story?")
    expect(page.locator("#wishes .make")).to_contain_text("Agree on your story first")
    expect(page.get_by_role("radio", name="Road")).to_be_checked()
    expect(box).to_have_value("")
    button(page, "Leave it with Claude").click()
    expect(words).to_have_value("about the food")
    page.reload()
    expect(words).to_have_value("about the food")
    talk_state["working"] = True
    with changed_questions(trip) as kept:
        kept[-1].read = True
    expect(story.get_by_role("figure")).to_contain_text("about the food")
    expect(title).to_have_text("Claude writes your version")
    talk_state.update(working=False, terminal_listens=True)
    expect(story).to_contain_text("Claude has your words and is writing.")
    talk_state["terminal_listens"] = False
    expect(title).to_have_text("Claude answered in the chat")
    expect(page.locator("#wishes .make")).to_contain_text(
        "Answer Claude in the chat first"
    )
    button(page, "Open the chat").click()
    expect(panel(page)).to_be_visible()
    button(page, "Close").click()

    offer(road, sea)
    expect(story).to_contain_text("Claude wrote these for your clips.")
    page.get_by_role("radio", name="Sea").check()
    offer(sea, road)
    expect(story.get_by_role("radio", checked=True)).to_have_count(0)
    page.get_by_role("radio", name="Sea").check()
    monkeypatch.setattr(server._talk, "send", refuse)
    button(page, "Use this story").press("Enter")
    expect(title).to_have_text("Your story")
    expect(title).to_be_focused()
    expect(story.locator(".story-agreed")).to_contain_text("SeaThey find it.")
    expect(story).to_contain_text("Your answer is saved. Claude is busy.")
    expect(make).to_be_enabled()
    assert brief(trip).story == "Sea. They find it."
    page.reload()
    expect(story).to_contain_text("Press Make my video to carry on.")
    expect(title).not_to_be_focused()

    hear()
    save_cut(trip, 1)
    keep = button(page, "Keep the story I have")
    button(page, "Change it").click()
    expect(story.locator(".story-agreed")).to_be_hidden()
    page.get_by_role("radio", name="Road").check()
    keep.click()
    expect(box).to_be_hidden()
    button(page, "Change it").click()
    expect(page.get_by_role("radio", name="Your story now Sea")).to_be_checked()
    page.get_by_role("radio", name="Road").check()
    button(page, "Use this story").click()
    expect(story).to_contain_text("Not in your draft yet.")
    expect(keep).to_be_hidden()
    expect(story.locator(".story-told")).to_be_hidden()
    assert len(heard) == 2
    button(page, "Change it").click()
    expect(story).not_to_contain_text("Not in your draft yet.")
    expect(make).to_be_enabled()
    expect(send).to_be_disabled()
    box.fill("more sea")
    expect(make).to_be_disabled()
    box.fill("")
    expect(make).to_be_enabled()
    page.get_by_role("radio", name="Sea").check()
    expect(make).to_be_disabled()
    expect(page.locator("#wishes .make")).to_contain_text(
        "Use this story or keep yours first"
    )
    keep.click()
    expect(make).to_be_enabled()

    set_brief(trip, {"director": Director.ad})
    expect(story).to_be_hidden()
    set_brief(trip, {"director": Director.movie})
    pmag("brief", "set", "--story", "From the chat. All of it.", "--asked")
    expect(story).to_contain_text("From the chat. All of it.")
    expect(story.locator("input[type=radio]")).to_have_count(0)
    shutil.rmtree(trip.artifacts / "edits")
    ideas = page.get_by_role("link", name="Or see a few ideas first")
    expect(ideas).to_be_visible()
    button(page, "Change it").click()
    expect(ideas).to_be_hidden()
    box.fill("the sea")
    monkeypatch.setattr(server._talk, "send", refuse)
    button(page, "Send to Claude").click()
    expect(story.get_by_role("alert")).to_have_text("Claude is busy.")
    for _ in range(2):
        with page.expect_response("**/api/wishes"):
            pass
    expect(story.get_by_role("alert")).to_have_text("Claude is busy.")
    expect(box).to_have_value("the sea")
    hear()
    box.press("Control+Enter")
    expect(title).to_have_text("You asked for another story")
    expect(of_director).to_be_hidden()
    wait_for_in(page, lambda: brief(trip).story == "")
    assert heard[-1] == server.ANOTHER_STORY_MESSAGE.format("the sea")


def test_words_for_claude_never_hold_or_come_back_on_your_idea(
    page, address, trip, monkeypatch
):
    heard = []
    monkeypatch.setattr(server._talk, "send", lambda folder, text: heard.append(text))
    shutil.rmtree(trip.output)
    shutil.rmtree(trip.artifacts / "edits")
    set_brief(trip, {"director": Director.movie, "story": "From the chat."})
    road = {"label": "Road", "detail": "They lose it."}
    sea = {"label": "Sea", "detail": "They find it."}
    talk_state = {"working": False, "terminal_listens": False}
    answer_with(page, "**/api/talk", lambda found: found | talk_state)
    visit(page, address, "wishes")
    story = page.locator("#wishes .story")
    title = story.get_by_role("heading")
    words = page.locator("#story-words")
    send = page.locator("#story-send")
    make = page.locator("#wish-make")
    theirs = story.get_by_role("figure")
    read_there = story.get_by_text("See in the chat what Claude said.")

    def send_another(text):
        button(page, "Change it").click()
        words.fill(text)
        send.click()
        expect(title).to_have_text("You asked for another story")
        for _ in range(2):
            with page.expect_response("**/api/wishes"):
                pass

    def chat_agrees(text):
        pmag("brief", "set", "--story", text, "--asked")
        expect(story.locator(".story-agreed")).to_contain_text(text)

    def forgotten():
        set_brief(trip, {"story": ""})
        expect(story).to_contain_text("Claude suggests a few stories")
        expect(theirs).to_be_hidden()
        expect(words).to_be_hidden()

    button(page, "Change it").click()
    expect(words).to_have_attribute("placeholder", re.compile("^Such as: more about"))
    words.fill("the sea")
    page.route("**/api/**", lambda route: route.abort())
    with page.expect_event(
        "requestfailed", lambda request: request.url.endswith("/api/folder")
    ):
        pass
    send.click()
    expect(story.get_by_role("alert")).to_contain_text("isn’t running")
    expect(send).to_be_focused()
    page.unroute("**/api/**")
    expect(story.get_by_role("alert")).to_be_hidden()
    stale = got(address, "/api/wishes")
    asked_before = []
    page.route("**/api/wishes", lambda route: asked_before.append(route))
    wait_for_in(page, lambda: asked_before)
    send.click()
    expect(title).to_have_text("You asked for another story")
    page.route("**/api/wishes", lambda route: route.fulfill(json=stale))
    for route in asked_before:
        route.fulfill(json=stale)
    expect(button(page, "Change it")).to_be_visible()
    page.unroute("**/api/wishes")

    expect(title).to_have_text("You asked for another story")
    expect(theirs).to_contain_text("the sea")
    expect(read_there).to_be_visible()
    expect(button(page, "Open the chat")).to_have_class("plain")
    expect(make).to_be_enabled()
    offered = "Or press Make my video, and Claude suggests a few stories first."
    expect(story).to_contain_text(offered)
    expect(send).to_be_disabled()
    words.fill("the hills")
    send.click()
    expect(theirs).to_contain_text("the hills")
    assert heard[-1] == server.ANOTHER_STORY_MESSAGE.format("the hills")
    talk_state.update(working=True)
    expect(title).to_have_text("Claude writes your version")
    expect(story.locator(".story-told")).to_be_hidden()
    expect(read_there).to_be_hidden()
    expect(words).to_be_hidden()
    expect(make).to_be_disabled()
    talk_state.update(working=False, terminal_listens=True)
    expect(title).to_have_text("You asked for another story")
    expect(words).to_be_visible()
    expect(make).to_be_enabled()
    talk_state["terminal_listens"] = False
    page.route("**/api/draft/make", lambda route: route.abort())
    make.click()
    expect(panel(page)).to_contain_text("isn’t running")
    button(page, "Close").click()
    expect(title).to_have_text("You asked for another story")
    page.unroute("**/api/draft/make")
    make.click()
    expect(title).to_have_text("Your story")
    wait_for_in(page, lambda: heard[-1] == talk.NEXT_DRAFT_MESSAGE)

    chat_agrees("The same again.")
    expect(story.locator(".story-told")).to_be_hidden()
    send_another("the lake")
    chat_agrees("The same again.")
    forgotten()
    chat_agrees("Another from the chat.")
    send_another("the river")
    set_brief(trip, {"director": Director.ad})
    expect(story).to_be_hidden()
    set_brief(trip, {"director": Director.movie})
    forgotten()
    chat_agrees("The last from the chat.")
    send_another("the moon")
    page.reload()
    expect(story).to_contain_text("Claude suggests a few stories")
    expect(theirs).to_be_hidden()

    add_question_of(trip, {"story": True, "options": [road, sea]})
    expect(title).to_have_text("Pick your story")
    expect(story.get_by_role("figure")).to_be_hidden()
    heard.clear()
    talk_state["terminal_listens"] = False
    page.get_by_role("radio", name="Sea").check()
    words.fill("about food")
    send.click()
    expect(title).to_have_text("Claude hasn’t read your words yet")
    page.reload()
    held = []
    page.route("**/api/question/answer", lambda route: held.append(route))
    button(page, "Tell Claude again").click()
    button(page, "Pick one of the stories instead").click()
    wait_for_in(page, lambda: held)
    held[0].continue_()
    expect(send).to_have_text("Use this story")
    assert len(heard) == 2
    assert questions.question(trip, 1).answer.picked == [2]

    page.get_by_role("radio", name="Road").focus()
    add_question_of(trip, {"story": True, "options": [sea, road]})
    expect(title).to_be_focused()
    expect(story.get_by_role("figure")).to_contain_text("about food")


def test_your_idea_says_when_no_clip_is_ready_and_opens_add(page, address, tmp_path):
    (tmp_path / "Empty").mkdir()
    open_folder(tmp_path / "Empty")
    visit(page, address, "wishes")
    expect(button(page, "Make my video")).to_be_disabled()
    expect(page.locator("#wishes")).to_contain_text("still getting ready")
    expect(page.locator("#wishes")).to_contain_text(
        "Song: none yet. Claude will suggest some. Inspo: none yet."
    )
    expect(page.locator("#wish-colours")).to_be_hidden()
    wish_words(page).fill("Calm")
    wish_words(page).blur()
    button(page, "Add or change").click()
    expect(sheet(page).get_by_role("heading")).to_have_text("Song and inspo")
    expect(sheet(page)).to_contain_text("A song")
    expect(sheet(page)).not_to_contain_text("More clips")


def test_a_colour_choice_is_picked_from_tinted_pictures_and_undone(page, address, trip):
    rows = [
        colour_choices.ChoiceRow(choice, 30, library(trip).files[:3])
        for choice in (ColourChoice.warm_and_cool, ColourChoice.soft_and_pale)
    ]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(colour_choices, "colour_choices", lambda _: [])
        visit(page, address, "wishes")

        def fail(_):
            raise UserError("No picture.")

        patch.setattr(colour_choices, "colour_choices", fail)
        fold = page.locator("#wish-colours")
        fold.locator("summary").click()
        expect(fold).to_contain_text("couldn’t look at your clips")
        patch.setattr(colour_choices, "colour_choices", lambda _: [])
        button(fold, "Try again").click()
        expect(fold.locator("summary")).to_be_focused()
        expect(fold).to_contain_text("Claude picks what suits these clips.")
        expect(button(fold, "Try again")).to_be_hidden()
        patch.setattr(colour_choices, "colour_choices", lambda _: rows)
        fold.locator("summary").click()
        fold.locator("summary").click()
        warm = page.locator("#colour-warm_and_cool")
        expect(warm.locator("img")).to_have_count(3)
        expect(warm.locator("img").first).to_have_js_property("naturalWidth", 216)
        warm.press("Enter")
        expect(warm).to_have_attribute("aria-pressed", "true")
        expect(warm).to_be_focused()
        wait_for_in(page, lambda: brief(trip).colours == "warm_and_cool")
        expect(page.locator("#wish-colours")).to_contain_text("Tap again to undo")
        warm.click()
        wait_for_in(page, lambda: brief(trip).colours == "claude_picks")


PAGES = [
    "home",
    "clips",
    "scenes",
    "watch",
    "wishes",
    "ideas",
    "finished",
    "effects",
    "style",
]
SHOWN_BY_EACH = {
    "home": "#home .road-note .go",
    "clips": "#clips li",
    "scenes": "#scenes li",
    "watch": "#watch li",
    "wishes": "#wishes .director",
    "ideas": "#ideas button",
    "finished": "#finished .featured, #finished li",
    "effects": "#effects .grid li",
    "style": "#style li",
}
OFF_THE_SIDE = """() => {
    const scrolls = (part) => part && part !== document.body &&
        (getComputedStyle(part).overflowX !== 'visible' || scrolls(part.parentElement));
    return [...document.querySelectorAll('body *')]
        .filter((part) => part.checkVisibility() && !(part instanceof SVGElement))
        .filter((part) => !scrolls(part.parentElement))
        .filter((part) => {
            const { left, right } = part.getBoundingClientRect();
            return right > innerWidth + 0.5 || left < -0.5;
        })
        .map((part) => part.outerHTML.slice(0, 80));
}"""


TOO_SMALL_TO_PRESS = """() => [...document.querySelectorAll('dialog button, dialog input')]
    .filter((part) => part.checkVisibility())
    .filter((part) => {
        const { width, height } = part.getBoundingClientRect();
        return width < 44 || height < 44;
    })
    .map((part) => part.outerHTML.slice(0, 80))"""


LENGTH_WITH_DOUBLED_TEXT = """() => {
    const select = document.querySelector('#wish-length');
    const room = select.parentElement.clientWidth;
    const doubled = [select, select.parentElement];
    const sizes = doubled.map((part) => parseFloat(getComputedStyle(part).fontSize));
    doubled.forEach((part, n) => (part.style.fontSize = `${2 * sizes[n]}px`));
    select.style.cssText += 'width: max-content; max-width: none';
    const over = select.offsetWidth - room;
    doubled.forEach((part) => part.removeAttribute('style'));
    return over;
}"""


CRAMPED_IN_A_CARD = """() => {
    const cramped = [];
    for (const card of document.querySelectorAll('#home .idea-road')) {
        const edge = card.getBoundingClientRect();
        if (edge.left < 8 || innerWidth - edge.right < 8) cramped.push(card.className);
        const words = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
        while (words.nextNode()) {
            const part = words.currentNode.parentElement;
            if (!part.checkVisibility() || part.closest('.unseen, [popover]')) continue;
            const range = document.createRange();
            range.selectNodeContents(words.currentNode);
            const clipped = part.closest('h2, .idea-road-about')?.getBoundingClientRect();
            const stop = part.closest('.stop')?.getBoundingClientRect();
            for (let box of range.getClientRects()) {
                if (clipped && box.bottom > clipped.bottom + 1) continue;
                const left = clipped ? Math.max(box.left, clipped.left) : box.left;
                const right = clipped ? Math.min(box.right, clipped.right) : box.right;
                const near = left - edge.left < 8 || edge.right - right < 8;
                const wide = stop && (left < stop.left - 0.5 || right > stop.right + 0.5);
                if (near || wide) cramped.push(words.currentNode.textContent);
            }
        }
    }
    return cramped;
}"""


STEPS_THAT_BREAK = """() => {
    const broken = [];
    for (const road of document.querySelectorAll('#home .idea-road .road')) {
        const stops = [...road.querySelectorAll('.stop')];
        const tops = new Set(stops.map((stop) => Math.round(stop.getBoundingClientRect().top)));
        if (tops.size > 1) broken.push('two rows');
        for (const status of ['Your turn', 'Making it', 'Changed', 'Finding', 'Working']) {
            const label = stops[3].querySelector('small');
            const before = [label.className, label.textContent];
            label.className = 'is-turn';
            label.textContent = status;
            const box = label.getBoundingClientRect();
            const edge = stops[3].getBoundingClientRect();
            if (box.height > 2 * parseFloat(getComputedStyle(label).fontSize)) broken.push(`${status} wraps`);
            const free = Math.min(box.left - edge.left, edge.right - box.right);
            if (free - stops[3].clientLeft < 3) broken.push(`${status} at the edge`);
            [label.className, label.textContent] = before;
        }
    }
    return broken;
}"""


def keep_off_the_internet(page):
    page.route("**/effect-example/**", lambda route: route.fulfill(status=502))


def test_nothing_runs_off_a_narrow_window(new_page, address, trip):
    long_words(trip)
    workflows.new_workflow(trip.root, "W" * 40, copy=True, chat_running=False)
    workflows.switch_workflow(trip.root, "first", chat_running=False)
    workflows.rename_workflow(trip.root, "first", "M" * 40)
    page = new_page(viewport={"width": 360, "height": 740})
    keep_off_the_internet(page)
    visit(page, address)
    for name in PAGES:
        page.goto(f"http://{address}/#{name}")
        expect(page.locator(SHOWN_BY_EACH[name]).first).to_be_visible()
        assert page.evaluate(OFF_THE_SIDE) == [], name
    page.goto(f"http://{address}/#watch")
    page.keyboard.press("f")
    expect(page.get_by_role("region", name="Frame by frame")).to_be_visible()
    assert page.evaluate(OFF_THE_SIDE) == []
    page.goto(f"http://{address}/#scenes")
    button(page, "Ask Claude").click()
    assert page.evaluate(OFF_THE_SIDE) == []
    button(panel(page), "Close").click()
    page.get_by_role("button", name=re.compile("^Look at a{20}")).click()
    expect(sheet(page)).to_be_visible()
    assert page.evaluate(OFF_THE_SIDE) == []
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 320, "height": 740})
    page.goto(f"http://{address}/#wishes")
    set_brief(trip, {"length": "About 15 seconds"})
    expect(page.get_by_label("Length")).to_have_value("About 15 seconds")
    assert page.evaluate(LENGTH_WITH_DOUBLED_TEXT) <= 0
    long_song = {"song": {"kept": "s" * 90}, "references": []}
    answer_with(page, "**/api/project", lambda found: found | long_song)
    button(page, "Add or change").click()
    expect(sheet(page)).to_contain_text("s" * 90)
    assert page.evaluate(OFF_THE_SIDE) == []
    assert sheet(page).evaluate("part => part.scrollWidth <= part.clientWidth")
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 240, "height": 740})
    assert page.evaluate(OFF_THE_SIDE) == []
    page.goto(f"http://{address}/#home")
    answer_with(page, "**/api/workflows", with_drafts(about="w" * 90))
    page.reload()
    for width in (320, 390, 820, 1280):
        page.set_viewport_size({"width": width, "height": 740})
        expect(page.locator("#home .idea-road .road")).to_have_count(2)
        assert page.evaluate(OFF_THE_SIDE) == [], width
        assert page.evaluate(CRAMPED_IN_A_CARD) == [], width
    for width in (352, 360, 390, 760, 820, 1280):
        page.set_viewport_size({"width": width, "height": 740})
        assert page.evaluate(STEPS_THAT_BREAK) == [], width


CONTROLS = "a[href], button, input, textarea, select, summary, [role=slider]"
REACHABLE = f"""() => [...document.querySelectorAll('{CONTROLS}')]
    .filter((part) => part.checkVisibility({{ visibilityProperty: true }}))
    .filter((part) => !part.disabled && !part.closest('[inert]'))
    .filter((part) => part.type !== 'radio' || part.checked)
    .map((part, n) => (part.dataset.reach = part.id || n))"""


def test_every_control_is_reached_with_the_keyboard(page, address, trip):
    long_words(trip)
    keep_off_the_internet(page)
    visit(page, address)
    for name in PAGES:
        page.goto(f"http://{address}/#{name}")
        expect(page.locator(SHOWN_BY_EACH[name]).first).to_be_visible()
        page.wait_for_timeout(300)
        wanted = {str(n) for n in page.evaluate(REACHABLE)}
        page.evaluate("document.activeElement?.blur()")
        reached = set()
        for _ in range(3 * len(wanted)):
            if wanted <= reached:
                break
            page.keyboard.press("Tab")
            reached.add(
                page.evaluate(
                    "document.activeElement.id || document.activeElement.dataset.reach"
                )
            )
        assert wanted - reached == set(), name


def test_scenes_are_opened_and_ticked_with_the_keyboard(page, address, trip):
    visit(page, address, "scenes")
    checkbox(page, WAVES).press("Space")
    expect(checkbox(page, WAVES)).not_to_be_checked()
    page.get_by_role("button", name=re.compile("^Look at Waves")).press("Enter")
    expect(checkbox(sheet(page), "In the video")).not_to_be_checked()
    page.keyboard.press("Escape")
    expect(sheet(page)).to_be_hidden()


def answer_with(page, pattern, change):
    def answer(route):
        response = route.fetch()
        if not response.ok:
            return route.fulfill(response=response)
        route.fulfill(response=response, json=change(response.json()))

    page.route(pattern, answer)


def test_a_press_on_the_part_bar_that_chooses_nothing_is_harmless(page, address, trip):
    visit(page, address, "scenes")
    scene = open_start(page)
    bar = scene.get_by_role("slider", name="Where the part starts").locator("xpath=..")
    hint = scene.get_by_text("Slide along the bar to pick the part to use.")
    bar.click(position={"x": 100, "y": 20})
    expect(hint).to_be_visible()
    bar.dispatch_event("pointerdown", {"button": 0, "pointerId": 1})
    bar.dispatch_event("pointercancel", {"pointerId": 1})
    expect(hint).to_be_visible()


@pytest.mark.parametrize("shot", [1, 2])
def test_taking_a_shot_out_names_only_that_shot(page, address, trip, shot):
    save_a_cut_with_a_look(trip, 2, lengths=(37 / 30, 1))
    draft = watch(page, address)
    if shot == 2:
        page.keyboard.press("]")
    note_box(page).click()
    button(page, "Take this out").click()
    wait_for_in(page, lambda: comments(trip))
    [said] = comments(trip)
    assert [each["slot"] for each in describe(trip, said)["clips"]] == [shot]

    expect(comment_section(page)).to_contain_text("Noted.")
    note_box(page).press("Escape")
    row(page, "Look").click()
    note_box(page).click()
    expect(button(page, "Take this out")).to_be_hidden()
    note_box(page).fill("Darker")
    note_box(page).press("Escape")
    page.keyboard.press("x")
    wait_for_in(page, lambda: len(comments(trip)) == 2)
    again = comments(trip)[1]
    assert (again.start, again.end, again.part) == (said.start, said.end, None)
    expect(row(page, "Look")).to_have_attribute("aria-pressed", "true")
    expect(note_box(page)).to_have_value("Darker")

    button(page, "Cancel this note").click()
    for quick in ("Take this out", "Keep this bit"):
        draft.click()
        button(page, quick).click()
        expect(comment_section(page)).to_contain_text(re.compile("Noted|Saved"))
        spot = comments(trip)[-1]
        assert (spot.text, spot.x, spot.end) == (
            quick,
            pytest.approx(0.5, abs=0.02),
            None,
        )


def render_a_third_draft(trip):
    save_cut(trip, 3)
    renders = trip.output
    shutil.copy(renders / DRAFT.format(2), renders / DRAFT.format(3))


def test_a_newer_draft_waits_while_a_note_is_written(page, address, trip):
    draft = watch(page, address)
    note_box(page).fill("Too long here")
    render_a_third_draft(trip)
    offer = page.get_by_text("Draft 3 is ready")
    expect(offer).to_be_visible()
    assert "-r2-" in draft.get_attribute("src")
    row(page, "Clip").click()
    button(page, "Open it").click()
    expect(draft).to_have_attribute("src", re.compile("-r3-draft-"))
    expect(offer).to_be_hidden()
    note_box(page).press("Enter")
    expect(note_box(page)).to_have_value("")
    assert [(each.text, each.revision, each.part) for each in comments(trip)] == [
        ("Too long here", 2, "clips/1")
    ]


def test_a_newer_draft_waits_while_the_video_plays(page, address, trip):
    draft = watch(page, address)
    page.keyboard.press("Space")
    expect(draft).to_have_js_property("paused", False)
    render_a_third_draft(trip)
    expect(page.get_by_text("Draft 3 is ready")).to_be_visible()
    assert "-r2-" in draft.get_attribute("src")


def test_a_newer_draft_is_shown_at_once_when_nothing_is_going_on(page, address, trip):
    draft = watch(page, address)
    row(page, "Clip").click()
    render_a_third_draft(trip)
    expect(page.get_by_text("Draft 3 is ready")).to_be_visible()
    assert "-r2-" in draft.get_attribute("src")
    page.keyboard.press("Escape")
    expect(draft).to_have_attribute("src", re.compile("-r3-draft-"))


BROKEN = "comments.json can’t be read."


def test_a_broken_file_is_said_and_the_rest_still_works(page, address, trip):
    answer_with(page, "**/api/scenes", lambda found: found | {"error": BROKEN})
    visit(page, address)
    home = page.locator("#home")
    expect(home).to_contain_text("Something needs fixing")
    expect(home).to_contain_text(BROKEN)
    button(home, "Ask Claude").click()
    expect(message_box(page)).to_have_value(re.compile("comments.json"))
    page.goto(f"http://{address}/#scenes")
    expect(page.locator("#scenes")).to_contain_text(BROKEN)
    expect(checkbox(page, WAVES)).to_be_visible()
    page.goto(f"http://{address}/#clips")
    expect(page.locator("#clips").get_by_text(BROKEN)).to_be_visible()


def test_watch_goes_on_without_scenes(page, address, trip):
    page.route(
        "**/api/scenes",
        lambda route: route.fulfill(status=400, json={"error": BROKEN}),
    )
    watch(page, address)
    expect(strip(page)).to_be_visible()


def test_words_for_claude_are_added_after_what_is_typed(page, address, trip):
    visit(page, address, "ideas")
    button(page, "Ask Claude").click()
    message_box(page).fill("Also this.")
    button(page, "Ask Claude for ideas").click()
    expect(message_box(page)).to_have_value(
        "Also this.\nGive me a few ideas for a video from these clips."
    )


def test_words_that_claude_did_not_get_go_back_in_the_box(page, address, trip):
    page.route(
        "**/api/talk/stop", lambda route: route.fulfill(json={"dropped": ["And this"]})
    )
    answer_with(page, "**/api/talk", lambda found: found | {"working": True})
    visit(page, address, "scenes")
    button(page, "Claude is working…").click()
    button(panel(page), "Stop").click()
    expect(message_box(page)).to_have_value("And this")


def test_typed_words_are_kept_when_a_sheet_is_closed(page, address, trip):
    visit(page, address, "scenes")
    open_start(page).get_by_label("What is this?").fill("Half a description")
    page.keyboard.press("Escape")
    expect(open_start(page).get_by_label("What is this?")).to_have_value(
        "Half a description"
    )
    page.keyboard.press("Escape")

    add_taste("like", "Calm music", "sound")
    page.goto(f"http://{address}/#style")
    note = page.get_by_role("button", name=re.compile("^Calm music"))
    note.click()
    sheet(page).get_by_label("In your words").fill("Calm piano")
    page.keyboard.press("Escape")
    note.click()
    expect(sheet(page).get_by_label("In your words")).to_have_value("Calm piano")


def test_words_typed_while_a_description_is_saved_are_kept(page, address, trip):
    visit(page, address, "scenes")
    words = open_start(page).get_by_label("What is this?")
    saving = Held(page, "**/api/describe", answered=False)
    saving.holding = True
    words.fill("A boat.")
    button(sheet(page), "Save").click()
    wait_for_in(page, lambda: saving.routes)
    words.fill("A red boat.")
    with page.expect_response("**/api/describe"):
        saving.release()
    with page.expect_response("**/api/scenes"):
        pass
    with page.expect_response("**/api/scenes"):
        pass
    expect(words).to_have_value("A red boat.")


def test_clips_that_cannot_be_copied_are_tried_once_and_hide_nothing(
    page, address, trip, monkeypatch
):
    def fail(*_):
        raise UserError("It is broken.")

    monkeypatch.setattr("pocketmagpie.proxies._make", fail)
    next((trip.analysis / "proxies").glob("*.mp4")).unlink()
    asked = []
    page.on("request", lambda each: "/api/prepare" in each.url and asked.append(each))
    visit(page, address)
    home = page.locator("#home")
    expect(home).to_contain_text("Draft 2 is ready")
    expect(home).to_contain_text("1 clip isn’t ready.")
    wait_for_in(page, lambda: page.evaluate("sessionStorage.length"))
    page.reload()
    expect(home).to_contain_text("1 clip isn’t ready.")
    page.wait_for_timeout(300)
    assert len(asked) == 1


def open_add(page):
    button(page, "Ask Claude").click()
    button(panel(page), "Add a song, a video or more clips").click()
    return sheet(page)


def test_a_closed_file_window_says_nothing(page, address, trip):
    page.route("**/api/song/add", lambda route: route.fulfill(json={"added": False}))
    visit(page, address, "scenes")
    add = open_add(page)
    with page.expect_response("**/api/song/add"):
        add.get_by_role("button", name=re.compile("^A song")).click()
    page.wait_for_timeout(200)
    expect(page.get_by_text("Done.")).to_have_count(0)
    expect(page.get_by_text("Choose it in the window")).to_have_count(0)


def test_a_file_dropped_on_the_page_opens_the_add_sheet(page, address, trip):
    visit(page, address, "scenes")
    expect(checkbox(page, WAVES)).to_be_visible()
    kept = page.evaluate(
        """() => ['dragover', 'drop'].map((type) => {
            const data = new DataTransfer();
            data.items.add(new File(['x'], 'a.mp3'));
            const event = new DragEvent(type, { dataTransfer: data, bubbles: true, cancelable: true });
            document.body.dispatchEvent(event);
            return event.defaultPrevented;
        })"""
    )
    assert kept == [True, True]
    expect(sheet(page)).to_contain_text("Choose it here")


def test_finished_does_not_wait_for_posters(page, address, trip):
    saved_final(trip, "trip-reels_vertical-r2-2222bbbb.mp4", "90x160", 5)
    held = Held(page, "**/poster/**", answered=False)
    held.holding = True
    visit(page, address, "finished")
    expect(page.locator("#finished .featured")).to_contain_text("Upright")
    for route, _ in held.routes:
        route.abort()


def with_job(found, **job):
    found["project"]["jobs"] = [{"step": "final", "state": "failed", **job}]
    return found


def test_a_failed_video_is_said_until_it_is_closed_and_a_stopped_one_never(
    page, address, trip
):
    job = {"reason": "Stopped.", "stopped": True}
    answer_with(page, "**/api/status", lambda found: with_job(found, **job))
    with page.expect_response("**/api/status"):
        visit(page, address, "finished")
    expect(page.get_by_text("save it here")).to_be_visible()
    with page.expect_response("**/api/status"):
        pass
    with page.expect_response("**/api/status"):
        pass
    expect(page.get_by_text("Stopped.")).to_have_count(0)
    job.update(reason="UserError: The disk is full.", stopped=False)
    said = page.get_by_text("The disk is full.")
    expect(said).to_have_count(1)
    button(page, "Close this notice").click()
    expect(said).to_have_count(0)
    page.reload()
    expect(page.get_by_text("save it here")).to_be_visible()
    expect(said).to_have_count(0)


def test_a_side_request_that_failed_clears_its_message_once_it_works(
    page, address, trip
):
    broken = [True]

    def fail(route):
        if broken:
            route.fulfill(status=500, json={"error": "Talk broke."})
        else:
            route.continue_()

    page.route("**/api/talk", fail)
    visit(page, address, "scenes")
    expect(page.get_by_text("Talk broke.")).to_be_visible()
    broken.clear()
    expect(page.get_by_text("Talk broke.")).to_have_count(0)


def test_a_failed_request_clears_its_message_when_a_newer_refresh_overtakes_it(
    page, address, trip
):
    broken = [True]

    def fail(route):
        if broken:
            route.fulfill(status=500, json={"error": "Talk broke."})
        else:
            route.continue_()

    page.route("**/api/talk", fail)
    status = Held(page, "**/api/status", answered=False)
    status.holding = True
    visit(page, address, "scenes")
    expect(page.get_by_text("Talk broke.")).to_be_visible()
    wait_for_in(page, lambda: status.routes)
    broken.clear()
    status.holding = False
    page.evaluate("window.dispatchEvent(new Event('pmag:changed'))")
    while status.routes:
        status.release()
    expect(page.get_by_text("Talk broke.")).to_have_count(0)


def test_a_stopped_app_is_said_once(page, address, trip):
    visit(page, address, "scenes")
    expect(checkbox(page, WAVES)).to_be_visible()
    page.route("**/api/**", lambda route: route.abort())
    expect(page.get_by_text("isn’t running")).to_be_visible()
    page.evaluate(
        """() => {
            window.rewrites = 0;
            new MutationObserver(() => window.rewrites++)
                .observe(document.getElementById('message'), { childList: true });
        }"""
    )
    page.wait_for_timeout(400)
    assert page.evaluate("window.rewrites") == 0


def expect_paused(video, paused):
    expect(video).to_have_js_property("paused", paused)


def test_space_plays_unless_tab_chose_a_control_and_sheets_pause(page, address, trip):
    draft = watch(page, address)
    frames = page.get_by_role("region", name="Frame by frame")
    link = page.get_by_role("button", name=re.compile("^Frame by frame"))
    button(page, "Keyboard shortcuts ?").click()
    page.keyboard.press("Escape")
    link.click()
    button(page, "Done").click()
    page.keyboard.press("Space")
    expect_paused(draft, False)
    page.keyboard.press("?")
    expect_paused(draft, True)
    page.keyboard.press("Escape")

    note_box(page).focus()
    note_box(page).blur()
    link.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    expect(link).to_be_focused()
    page.keyboard.press("Space")
    expect(frames).to_be_visible()
    expect_paused(draft, True)

    button(page, "Normal speed").click()
    expect(button(page, "Half speed")).to_be_focused()
    page.keyboard.press("Space")
    expect_paused(draft, False)
    page.keyboard.press("Space")
    expect_paused(draft, True)
    expect(button(page, "Half speed")).to_be_visible()

    button(page, "Ask Claude").click()
    message_box(page).press("Escape")
    expect(panel(page)).to_be_hidden()
    expect(frames).to_be_visible()
    page.keyboard.press("Escape")
    expect(frames).to_be_hidden()


def test_the_first_tap_places_a_spot_while_the_video_wakes(new_page, address, trip):
    page = new_page(viewport=PHONE, has_touch=True, is_mobile=True)
    page.add_init_script(
        "HTMLMediaElement.prototype.play = () => new Promise(() => {});"
    )
    draft = watch(page, address)
    draft.tap()
    expect(note_box(page)).to_be_focused()


def test_notes_say_the_total_their_shape_and_can_be_kept_again(page, address, trip):
    add_comment(
        trip,
        "Lovely",
        1,
        revision=2,
        alternative="a",
        liked=True,
        spot=(0.5, 0.5, "landscape_1080"),
    )
    keep_comment(trip, 1, False)
    watch(page, address)
    expect(page.locator("#watch")).to_contain_text("0:00 of 0:04")
    note = page.locator("#watch li").filter(has_text="Lovely")
    expect(note).to_contain_text("On the Wide draft")
    button(note, "Keep again").click()
    expect(note).to_contain_text("Keeping")
    assert comments(trip)[0].sort.keep is True


def test_watch_asks_for_clips_when_there_are_none(page, address, tmp_path):
    (tmp_path / "Empty").mkdir()
    open_folder(tmp_path / "Empty")
    visit(page, address, "watch")
    watch_page = page.locator("#watch")
    expect(watch_page).to_contain_text("No clips yet")
    preparing = Held(page, "**/api/prepare", answered=False)
    preparing.holding = True
    look = button(watch_page, "Look for new clips")
    look.click()
    expect(look).to_be_disabled()
    expect(page.locator("#message")).to_have_text(
        "Looking. This can take a few minutes."
    )
    look.click(force=True)
    wait_for_in(page, lambda: preparing.routes)
    assert len(preparing.routes) == 1
    expect(button(watch_page, "Make the first draft")).to_have_count(0)
    page.goto(f"http://{address}/#clips")
    expect(page.locator("#clips")).to_contain_text("No clips yet")


def test_warnings_from_getting_clips_ready_are_shown(page, address, trip):
    clips = proxies.clips(trip)
    flat = colour.Tone(light=0.5, black=0.4, white=0.6)
    found = colour.warnings(trip, clips, {clips[0].id: [flat]})
    warned = {"made": 0, "ready": 3, "warnings": found}
    preparing = Held(page, "**/api/prepare", answered=False)
    preparing.holding = True
    answer_with(
        page,
        "**/api/status",
        lambda found: found | {"project": found["project"] | {"clips": NONE_READY}},
    )
    visit(page, address, "scenes")
    wait_for_in(page, lambda: preparing.routes)
    preparing.routes.pop()[0].fulfill(json=warned)
    expect(
        page.get_by_text(
            "3 clips don’t say how their colours were recorded. "
            "They’re treated as normal. "
            "1 clip: there is so little contrast that it may be log."
        )
    ).to_be_visible()
    expect(page.get_by_text("pmag")).to_have_count(0)

    wait_for_in(page, lambda: page.evaluate("sessionStorage.length"))
    page.evaluate("sessionStorage.clear()")
    page.reload()
    scene = open_start(page)
    wait_for_in(page, lambda: preparing.routes)
    with page.expect_response("**/api/prepare"):
        preparing.routes.pop()[0].fulfill(status=400, json={"error": "No room."})
    page.wait_for_timeout(200)
    expect(page.get_by_text("No room.")).to_have_count(0)

    button(scene, "Close").click()
    visit(page, address)
    button(page.locator("#home"), "Get the rest ready").click()
    wait_for_in(page, lambda: preparing.routes)
    preparing.routes.pop()[0].fulfill(status=400, json={"error": "No room."})
    expect(page.get_by_text("No room.")).to_be_visible()


NONE_READY = {"ready": 0, "total": 3, "working": False}


def make_another_workflow(trip):
    workflows.new_workflow(trip.root, "Grand", copy=True, chat_running=False)
    return Folder(trip.root, "grand")


def test_a_note_typed_on_one_workflow_is_never_saved_in_another(page, address, trip):
    watch(page, address)
    words = note_box(page)
    words.fill("Only for the first")
    looking = Held(page, "**/api/folder", answered=False)
    looking.holding = True
    wait_for_in(page, lambda: looking.routes)
    looking.holding = False
    grand = make_another_workflow(trip)

    words.press("Enter")

    expect(page.get_by_text("Another video was opened")).to_be_visible()
    assert (comments(trip), comments(grand)) == ([], [])
    with page.expect_navigation():
        looking.release()
    expect(page.locator("#watch")).to_contain_text("No draft yet")
    expect(words).to_be_hidden()
    with page.expect_navigation():
        workflows.switch_workflow(trip.root, "first", chat_running=False)
    expect(words).to_have_value("Only for the first")
    assert (comments(trip), comments(grand)) == ([], [])


def test_a_tick_sent_as_the_workflow_changes_is_saved_in_neither(page, address, trip):
    visit(page, address, "scenes")
    saving = Held(page, "**/api/picks", answered=False)
    saving.holding = True
    checkbox(page, WAVES).click()
    wait_for_in(page, lambda: saving.routes)
    looking = Held(page, "**/api/folder", answered=False)
    looking.holding = True
    wait_for_in(page, lambda: looking.routes)
    looking.holding = False
    grand = make_another_workflow(trip)

    with page.expect_response("**/api/picks") as answer:
        saving.release()

    assert answer.value.status == 400
    assert (ticked(trip, "c002"), ticked(grand, "c002")) == (True, True)
    with page.expect_navigation():
        looking.release()
    expect(checkbox(page, WAVES)).to_be_checked()


def test_a_note_sent_on_another_draft_keeps_the_last_moment_of_its_own(
    page, address, trip
):
    draft = watch(page, address)
    words = note_box(page)
    page.keyboard.press("ArrowRight")
    on_frame(draft, FPS // 2)
    words.fill("Too long")
    box = strip(page).bounding_box()
    page.mouse.click(box["x"] + box["width"] * 0.625, box["y"] + 20)
    wait_for_in(page, lambda: time_of(draft) > 2)
    shown_last = time_of(draft)

    page.get_by_role("button", name=re.compile("^Draft 2")).click()
    sheet(page).get_by_role("button", name=re.compile("Draft 1")).click()
    expect(draft).to_have_attribute("src", re.compile("-r1-draft-"))
    words.press("Escape")
    page.keyboard.press("ArrowLeft")
    words.press("Enter")

    expect(words).to_have_value("")
    [said] = comments(trip)
    assert (said.revision, said.start) == (2, pytest.approx(shown_last, abs=0.001))


def test_a_note_is_gone_to_on_its_own_frame(page, address, trip):
    add_comment(trip, "Here", 37 / 30, revision=2, alternative="a")
    draft = watch(page, address)
    button(page.locator("#watch li"), "0:01").click()
    on_frame(draft, 37)


def test_a_draft_that_cannot_be_read_can_still_be_left(
    page, address, trip, monkeypatch
):
    timeline = server._timeline

    def broken(folder, video):
        if video.revision == 2:
            raise UserError("That draft can’t be read.")
        return timeline(folder, video)

    monkeypatch.setattr(server, "_timeline", broken)
    visit(page, address, "watch")
    expect(page.get_by_text("That draft can’t be read.")).to_be_visible()
    draft, _ = videos(page)
    expect(draft).to_be_hidden()
    expect(note_box(page)).to_be_hidden()

    page.get_by_role("button", name=re.compile("^Draft 2")).click()
    sheet(page).get_by_role("button", name=re.compile("Draft 1")).click()

    expect(draft).to_have_attribute("src", re.compile("-r1-draft-"))
    expect(draft).to_be_visible()


TWO_COLOURS = {
    "ask": "Which colours?",
    "options": [{"label": "Warm"}, {"label": "Cool"}],
}


def test_the_page_sends_a_pick_and_words_alone_and_keeps_what_is_typed(
    page, address, trip, monkeypatch
):
    send = server.talk.Talk.send

    def slow_to_tell(*args):
        time.sleep(0.5)
        send(*args)

    monkeypatch.setattr(server.talk.Talk, "send", slow_to_tell)
    add_question_of(trip, TWO_COLOURS)
    visit(page, address, "ask")
    box = page.get_by_placeholder("Type your own answer")
    box.fill("green")
    expect(box).to_have_value("green")
    box.fill("")
    page.get_by_text("Cool").click()
    page.route("**/api/**", lambda route: route.abort())
    page.get_by_role("button", name="Send answer").click()
    expect(page.locator(".ask-problem")).to_contain_text("isn’t running")
    button(page, "Ask Claude").click()
    message_box(page).fill("hello")
    message_box(page).press("Enter")
    expect(page.locator(".talk-problem")).to_contain_text("isn’t running")
    page.wait_for_timeout(1500)
    expect(page.locator("#message")).to_be_empty()
    page.unroute("**/api/**")
    page.get_by_role("button", name="Send answer").click()
    page.locator(".ask-next").wait_for()
    assert questions.question(trip, 1).answer.picked == [2]

    add_question_of(trip, TWO_COLOURS)
    page.get_by_placeholder("Type your own answer").fill("Something greener")
    page.get_by_role("button", name="Send answer").click()
    page.locator(".ask-next").wait_for()
    assert questions.question(trip, 2).answer.words == "Something greener"


def test_a_waiting_question_comes_first_and_a_newer_one_takes_its_place(
    new_page, address, trip, monkeypatch
):
    monkeypatch.setattr(server.talk.Talk, "send", lambda *args: None)
    page = new_page(viewport=PHONE)
    add_question_of(trip, TWO_COLOURS | {"several": True})
    visit(page, address)
    button(page, "Ask Claude").click()
    send, suggestions = button(page, "Send"), page.locator(".talk-ideas")
    answer_it = button(page, "Answer Claude’s question")
    expect(answer_it).to_have_class(re.compile(r"\bgo\b"))
    expect(suggestions.locator("button")).not_to_have_count(0)
    expect(suggestions).to_be_hidden()
    background_of = "button => getComputedStyle(button).backgroundColor"
    quiet = send.evaluate(background_of)
    assert quiet != answer_it.evaluate(background_of)
    message_box(page).fill("More sea")
    assert send.evaluate(background_of) != quiet
    message_box(page).fill("")
    answer_it.click()
    expect(page.locator(".ask-title")).to_be_focused()

    title, hint = box_of(page.locator(".ask-title")), box_of(page.locator(".ask-hint"))
    assert hint["y"] - title["y"] - title["height"] >= 15
    warm = page.get_by_role("checkbox", name="Warm")
    warm.press("Enter")
    page.wait_for_timeout(200)
    assert questions.question(trip, 1).state == "open"
    warm.check()
    page.reload()
    expect(warm).to_be_checked()
    expect(button(page, "Send answer")).to_be_enabled()
    warm.uncheck()

    button(page, "None of these").click()
    page.locator(".ask-next").wait_for()
    assert questions.question(trip, 1).answer.words == "None of these"
    see = button(page, "See what Claude says")
    expect(see).to_be_hidden()
    with changed_questions(trip) as kept:
        kept[0].read = True
    see.click()
    expect(panel(page)).to_be_visible()
    expect(see).to_be_hidden()
    button(panel(page), "Close").click()
    add_question_of(trip, TWO_COLOURS | {"ask": "Which sounds?"})
    expect(page.locator(".ask-question")).to_have_count(1)
    expect(page.locator(".ask-question")).to_contain_text("Which sounds?")
    expect(button(page, "None of these")).to_be_hidden()
    page.get_by_text("Your last answers").click()
    expect(page.locator(".ask-past")).to_contain_text("None of these")


def test_the_page_says_what_became_of_each_answer_and_keeps_a_closed_one(
    page, address, trip, monkeypatch
):
    refusals = [None, None, UserError(talk.NOT_SIGNED_IN)]

    def send(*args):
        if refusal := refusals.pop(0):
            raise refusal

    monkeypatch.setattr(server.talk.Talk, "send", send)
    for several in (False, False, False, True):
        add_question_of(trip, TWO_COLOURS | {"several": several})
    visit(page, address, "ask")
    cards = page.locator(".ask-question")

    def pick_on(card):
        card.get_by_text("Cool").click()
        card.get_by_role("button", name="Send answer").click()

    telling = [True]
    monkeypatch.setattr(server, "_is_telling", lambda folder: telling[0])
    pick_on(cards.nth(0))
    expect(cards.nth(0)).to_contain_text("Saved. Telling Claude…")
    with questions.changed_questions(trip) as kept:
        kept[0].read = True
    expect(cards.nth(0)).to_contain_text("Claude has your answer.")

    pick_on(cards.nth(1))
    expect(cards.nth(1)).to_contain_text("Telling Claude")
    talk._add(trip, talk._line("you", server.ANSWERED_MESSAGE.format(2)))
    talk._add(trip, talk._line("pmag", talk.ENDED_EARLY))
    telling[0] = False
    expect(cards.nth(1)).to_contain_text(
        f"Your answer is saved, but Claude didn’t get it: {talk.ENDED_EARLY}"
    )
    telling[0] = True
    expect(cards.nth(1)).to_contain_text("Telling Claude")
    with questions.changed_questions(trip) as kept:
        kept[1].read = True
    expect(cards.nth(1)).to_contain_text("Claude has your answer.")

    pick_on(cards.nth(2))
    expect(cards.nth(2)).to_contain_text(f"Your answer is saved. {talk.NOT_SIGNED_IN}")

    words = cards.nth(3).get_by_placeholder("Type your own answer")
    words.fill("greener")
    cards.nth(3).get_by_role("checkbox", name="Cool").check()
    workflows.new_workflow(trip.root, "Reel", copy=False, chat_running=False)
    expect(cards).to_have_count(0)
    workflows.switch_workflow(trip.root, "First workflow", chat_running=False)
    words = cards.get_by_placeholder("Type your own answer")
    expect(words).to_have_value("greener")
    expect(cards.get_by_role("checkbox", name="Cool")).to_be_checked()
    expect(button(cards, "Send answer")).to_be_enabled()
    questions.withdraw_question(trip, 4)
    expect(cards).to_contain_text("Claude closed this question.")
    expect(button(cards, "Send answer")).to_be_disabled()
    expect(cards.locator(".ask-none-of-these")).to_be_disabled()
    words.press("End")
    expect(words).to_have_value("greener")


TAKEN = "Another video has that name already. Choose another name."


def workflows_button(page, name):
    return button(page.get_by_role("banner"), f"Video: {name}")


def test_a_second_video_is_started_and_workflows_are_switched(page, address, trip):
    visit(page, address)
    button(page, "Make another video").click()
    name = sheet(page).get_by_label("Name of the new video")
    expect(name).to_have_value("Video 2")
    expect(name).to_be_focused()
    page.keyboard.type("Video 1")
    button(sheet(page), "Start").click()
    expect(sheet(page)).to_contain_text(TAKEN)
    assert len(workflows.listing(trip.root)["workflows"]) == 1
    page.keyboard.press("Escape")
    expect(page.locator("#message")).to_be_empty()
    button(page, "Make another video").click()
    name.fill("Grand & scenic")
    with page.expect_navigation():
        page.keyboard.press("Enter")
    expect(workflows_button(page, "Grand & scenic")).to_be_visible()
    expect(page.locator("#home")).to_contain_text("Your clips are ready")
    expect(button(page, "Make another video")).to_be_visible()
    button(page, "Rename: Grand & scenic").click()
    sheet(page).get_by_role("textbox").fill("your video ")
    button(sheet(page), "Save").click()
    expect(sheet(page)).to_contain_text(TAKEN)
    page.keyboard.press("Escape")
    expect(page.locator("#message")).to_be_empty()
    page.goto(f"http://{address}/#watch")
    workflows_button(page, "Grand & scenic").click()
    expect(sheet(page).locator("[aria-current]")).to_contain_text("Grand & scenic")
    with page.expect_navigation():
        sheet(page).get_by_role("button", name=re.compile("Video 1.*2 drafts")).click()
    expect(workflows_button(page, "Video 1")).to_be_visible()
    expect(page.locator("#watch")).to_contain_text("Draft 2")
    assert workflows.listing(trip.root)["workflows"][0]["current"]


def test_a_taken_name_is_said_and_a_copy_begins_under_another(page, address, trip):
    visit(page, address)
    button(page, "More for Your video").click()
    another = button(page, "Make another like this: Your video")
    with page.expect_response("**/api/scenes"):
        pass
    with page.expect_response("**/api/scenes"):
        pass
    another.click()
    expect(sheet(page).get_by_role("heading")).to_have_text("Another like your video")
    expect(sheet(page).locator("li, input[type=checkbox]")).to_have_count(0)
    name = sheet(page).get_by_label("Name of the new video")
    expect(name).to_be_focused()
    expect(name).to_have_value("Video 2")
    name.fill("first workflow")
    button(sheet(page), "Start").click()
    expect(sheet(page)).to_contain_text(TAKEN)
    assert len(workflows.listing(trip.root)["workflows"]) == 1
    name.fill("Slower")
    with page.expect_navigation():
        button(sheet(page), "Start").click()
    expect(workflows_button(page, "Slower")).to_be_visible()
    assert load_revision(Folder(trip.root, "slower")).clips == load_revision(trip).clips
    copied = page.locator("#home").get_by_role("region", name="Slower")
    expect(copied).to_contain_text("Your first draft can be made")
    expect(copied.locator("[aria-current=step]")).to_contain_text("Make it")
    button(copied, "Make the first draft").click()
    expect(button(page.locator("#watch"), "Make the first draft")).to_be_visible()


def test_a_switch_leaves_the_old_draft_and_says_where_claude_carries_on(
    page, address, trip, monkeypatch
):
    make_another_workflow(trip)
    monkeypatch.setattr(chat, "is_running_in_a_terminal", lambda: True)
    visit(page, address, f"watch/{DRAFT.format(1)}")
    workflows_button(page, "Grand").click()
    with page.expect_navigation():
        sheet(page).get_by_role("button", name=re.compile("Video 1")).click()
    expect(page.locator("#message")).to_have_text("Claude carries on in Grand.")
    assert page.url.endswith("#watch")


def test_starting_a_workflow_ends_at_home_even_when_its_answer_is_late(
    page, address, trip
):
    visit(page, address, "watch")
    make_another_workflow(trip)
    workflows.rename_workflow(trip.root, "grand", "Video 3")
    workflows_button(page, "Video 3").click()
    name = sheet(page).get_by_label("Name of the new video")
    expect(name).to_have_value("Video 4")
    name.fill("Third")
    starting = Held(page, "**/api/workflows/new")
    starting.holding = True
    page.keyboard.press("Enter")
    wait_for_in(page, lambda: starting.routes)
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    assert len(starting.routes) == 1
    with page.expect_navigation(url="**/#home"):
        starting.release()
    expect(workflows_button(page, "Third")).to_be_visible()


def test_the_menu_shows_new_names_after_a_switch_fails(page, address, trip):
    make_another_workflow(trip)
    visit(page, address)
    workflows_button(page, "Grand").click()
    old = sheet(page).get_by_role("button", name=re.compile("Video 1"))
    expect(old).to_be_visible()
    workflows.rename_workflow(trip.root, "first", "Couple")
    old.click()
    expect(sheet(page)).to_contain_text("There is no such video")
    expect(sheet(page)).to_contain_text("Couple")


def test_a_failed_switch_does_not_open_a_closed_menu_again(page, address, trip):
    make_another_workflow(trip)
    visit(page, address)
    workflows_button(page, "Grand").click()
    switching = Held(page, "**/api/workflows/switch", answered=False)
    switching.holding = True
    sheet(page).get_by_role("button", name=re.compile("Video 1")).click()
    wait_for_in(page, lambda: switching.routes)
    page.keyboard.press("Escape")
    workflows.rename_workflow(trip.root, "first", "Couple")
    switching.release()
    expect(page.get_by_role("status")).to_contain_text("There is no such video")
    expect(sheet(page)).to_be_hidden()


def test_make_draft_brings_claude_from_the_terminal_first(
    page, address, trip, monkeypatch
):
    done = []
    monkeypatch.setattr(server._talk, "send", lambda folder, text: done.append(text))
    add_comment(trip, "Shorter", 0.5, revision=2, alternative="a")
    with chat.chat_lock():
        visit(page, address, "scenes")
        monkeypatch.setattr(
            server._talk, "bring_from_terminal", lambda folder: done.append("brought")
        )
        page.locator("#make-draft").click()
        expect(panel(page)).to_contain_text("Claude is open in Terminal")
        assert done == []
        button(panel(page), "Bring Claude here").click()
        wait_for(lambda: done == ["brought", talk.NEXT_DRAFT_MESSAGE])


def test_make_draft_goes_to_a_terminal_that_listens(page, address, trip, monkeypatch):
    monkeypatch.setattr(chat, "require_claude", lambda: None)
    monkeypatch.setattr(inbox, "terminal_listens", lambda: True)
    add_comment(trip, "Shorter", 0.5, revision=2, alternative="a")
    with chat.chat_lock():
        visit(page, address, "scenes")
        page.locator("#make-draft").click()
        expect(panel(page).locator(".said")).to_contain_text(
            "On its way to Claude in Terminal"
        )
        expect(panel(page)).to_contain_text("Claude answers there")
        expect(button(panel(page), "Bring Claude here")).to_be_visible()
        [message] = inbox.unread()
        assert message.text == talk.NEXT_DRAFT_MESSAGE


def test_make_draft_shows_why_it_failed_in_claudes_panel(
    page, address, trip, monkeypatch
):
    def refuse(folder, text):
        raise UserError("Claude Code isn't installed.")

    monkeypatch.setattr(server._talk, "send", refuse)
    add_comment(trip, "Shorter", 0.5, revision=2, alternative="a")
    visit(page, address, "scenes")
    page.locator("#make-draft").click()
    expect(panel(page).get_by_role("alert")).to_contain_text("isn't installed")


def test_a_message_waiting_for_the_terminal_is_sent_once_as_last_typed(
    page, address, trip, monkeypatch
):
    sent = []
    monkeypatch.setattr(server._talk, "send", lambda folder, text: sent.append(text))
    monkeypatch.setattr(server._talk, "bring_from_terminal", lambda folder: None)
    bring = button(panel(page), "Bring Claude here")
    visit(page, address, "scenes")
    button(page, "Ask Claude").click()
    box = message_box(page)
    with chat.chat_lock():
        expect(bring).to_be_visible()
        box.fill("Shorter")
        box.press("Enter")
        box.fill("Shorter, but keep the dog")
        bring.click()
        wait_for(lambda: sent == ["Shorter, but keep the dog"])
        expect(box).to_have_value("")

        expect(bring).to_be_visible()
        box.fill("More animals")
        box.press("Enter")
    expect(bring).to_be_hidden()
    box.press("Enter")
    wait_for(lambda: len(sent) == 2)
    with chat.chat_lock():
        bring.click()
        expect(bring).to_be_enabled()
    assert sent[1:] == ["More animals"]
