import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from contracts import checks
from helpers import (
    build_two_shots,
    ffmpeg,
    frames_in,
    pmag,
    save_fake_cutouts,
)

from pocketmagpie import cutouts, effects, keys, maps, render
from pocketmagpie.cutouts import Of
from pocketmagpie.health import ShortOfMemory
from pocketmagpie.proxies import clips, make_proxies, ready_proxy
from pocketmagpie.scan import read_video, scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import ToolError, _again_if_aborted, _run, find_tool

FPS = 30
LONG_EDGE = 128
CUTS = (0.5, 1.1, 1.7)
SHORTER = 0.1
WHOLE_REEL_LOOKS = ("tone", "vignette", "zoom_blur")


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        for name, colour in (("a", "red"), ("b", "blue"), ("c", "green")):
            look = f"testsrc2=s=320x240:r={FPS}:d=3,hue=H={len(colour)}"
            ffmpeg(
                "-f", "lavfi", "-i", look, "-pix_fmt", "yuv420p", made / f"{name}.mp4"
            )
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": LONG_EDGE}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            build_two_shots(folder, patch)

    return shared_template("reuse", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def segments(folder):
    return set((folder.state / "cache/segments").glob("*.mp4"))


def reel(shorter_first_shot=0.0, *, then=None, effects_=(), collages=()):
    first, second, third = (round(cut - shorter_first_shot, 6) for cut in CUTS)
    middle = {"clip": "c002", "in": 0.5, "until": second}
    if then:
        middle["then"] = then
    return {
        "clips": [
            {"clip": "c001", "in": 1, "until": first},
            middle,
            {"clip": "c003", "in": 0.5, "until": third},
        ],
        "effects": list(effects_),
        "collages": list(collages),
    }


def effect(name, start, end, **settings):
    return {"effect": name, "from": start, "to": end, "settings": settings}


def drawn_again(folder, before, after):
    pmag("build", json.dumps(before))
    pmag("render", "--draft")
    kept = segments(folder)
    pmag("build", json.dumps(after))
    pmag("render", "--draft")
    return sorted(frames_in(video) for video in segments(folder) - kept)


def whole_reel_looks(end):
    return [effect(name, 0, end) for name in WHOLE_REEL_LOOKS]


def test_shortening_the_first_shot_under_a_look_draws_only_that_shot(folder):
    again = drawn_again(
        folder,
        reel(effects_=whole_reel_looks(1.7)),
        reel(SHORTER, effects_=whole_reel_looks(1.6)),
    )
    assert again == [12]


def test_an_effect_added_first_on_one_shot_leaves_the_other_pieces(folder):
    later = [effect("flat", 0.7, 0.9, opacity=0.5), effect("vignette", 1.2, 1.5)]
    added = effect("pixelate", 0.1, 0.3)
    again = drawn_again(folder, reel(effects_=later), reel(effects_=[added, *later]))
    assert again == [15]


def cell(lands, until):
    box = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.25}
    return {"clip": "c002", "in": 0, "lands": lands, "until": until, "box": box}


def windows(start, end, *cells):
    return {"from": start, "to": end, "cells": list(cells)}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            [windows(0, 1.7, cell(1.2, 1.6))],
            [windows(0, 1.7, cell(0, 0.4), cell(1.2, 1.6))],
        ),
        (
            [windows(1.1, 1.7, cell(1.2, 1.6))],
            [
                {**windows(0, 1.7, cell(0, 0.4)), "background": None},
                windows(1.1, 1.7, cell(1.2, 1.6)),
            ],
        ),
    ],
)
def test_an_earlier_window_does_not_redraw_the_shot_with_a_later_one(
    folder, before, after
):
    again = drawn_again(folder, reel(collages=before), reel(collages=after))
    assert again == [15]


def fading_flat(start, end):
    opacity = [{"at": start, "value": 0}, {"at": end, "value": 1}]
    return effect("flat", start, end, opacity=opacity)


def test_a_keyed_effect_moves_with_its_shot_and_the_shot_is_reused(folder):
    again = drawn_again(
        folder,
        reel(effects_=[fading_flat(1.2, 1.5)]),
        reel(SHORTER, effects_=[fading_flat(1.1, 1.4)]),
    )
    assert again == [12]


def test_a_transition_window_after_the_changed_shot_is_reused(folder):
    mix = {"transition": "mix", "length": 0.2}
    again = drawn_again(
        folder,
        reel(then=mix, effects_=whole_reel_looks(1.7)),
        reel(SHORTER, then=mix, effects_=whole_reel_looks(1.6)),
    )
    assert again == [12]


def in_the_third_shot(kind, moved_by):
    start, end = round(1.2 - moved_by, 6), round(1.5 - moved_by, 6)
    if kind == "collage":
        cells = [{"clip": "c001", "in": 0}, {"clip": "c002", "in": 0}]
        collage = {"from": start, "to": end, "columns": 2, "rows": 1}
        collage |= {"spacing": 0.05, "cells": cells}
        return {"collages": [collage]}
    return {"effects_": [effect(kind, start, end)]}


@pytest.mark.parametrize("kind", ["glitch", "rain", "collage"])
def test_a_shot_that_needs_the_reels_frames_is_drawn_again_when_it_moves(folder, kind):
    again = drawn_again(
        folder,
        reel(**in_the_third_shot(kind, 0)),
        reel(SHORTER, **in_the_third_shot(kind, SHORTER)),
    )
    assert again == [12, 18]


DRAWN_FRAMES = 8
EDGE = 64
FIRST_FRAME = 1000
SPANS_AROUND_THE_FIRST_FRAME = {
    "starts before and runs past": (-30, 60),
    "starts before and ends in it": (-30, 5),
    "starts in it": (2, 62),
}
MOVABLE = {
    name: tool
    for name, tool in effects.EFFECTS.items()
    if not tool.extra.keys() & {"needs_reel_time", "by_reel_frame"}
}


@pytest.fixture(autouse=True)
def land_without_a_download():
    with maps.made_up_land():
        yield


def seconds(frame):
    return round(frame / FPS, 6)


def use_of(name, settings, span):
    start, end = (seconds(FIRST_FRAME + frame) for frame in span)
    there = keys.moved_in_time(settings, lambda time: round(time + start, 6))
    given = {"effect": name, "from": start, "to": end, "settings": there}
    return effects.Use.model_validate(given)


def chain_of(use, begins_at, cache):
    canvas = effects.Canvas(
        EDGE,
        EDGE,
        FPS,
        use.from_,
        use.to,
        cache,
        begins_at,
        DRAWN_FRAMES,
        "effect0",
    )
    chain = render.timed(begins_at, [effects.filters(use, canvas)])
    return f"fps={FPS},format=gbrp,{chain}"


def drawn_by_one_ffmpeg(chains):
    """Starting ffmpeg costs more than drawing the few frames of a case."""

    def draw():
        with tempfile.TemporaryDirectory() as work:
            command = [find_tool("ffmpeg"), "-v", "error", *checks.SINGLE_THREAD]
            command += ["-f", "lavfi", "-i", f"testsrc2=s={EDGE}x{EDGE}:r={FPS}"]
            files = [Path(work) / f"{number}.raw" for number in range(len(chains))]
            for chain, file in zip(chains, files, strict=True):
                command += ["-vf", chain, "-frames:v", str(DRAWN_FRAMES)]
                command += ["-fps_mode", "passthrough", "-pix_fmt", "rgb24"]
                command += ["-f", "rawvideo", file]
            _run("ffmpeg", command, timeout=60)
            return [
                np.frombuffer(file.read_bytes(), np.uint8)
                .reshape(-1, EDGE, EDGE, 3)
                .astype(int)
                for file in files
            ]

    return _again_if_aborted(draw)


def levels_apart_when_moved(uses, cache):
    chains = []
    for use in uses.values():
        begins_at = render.piece_begins_at(FIRST_FRAME, FPS, [use])
        assert begins_at == render.PIECES_BEGIN_SECONDS * FPS
        moved = render.moved_to_piece(use, FIRST_FRAME, begins_at, FPS)
        chains += [
            chain_of(use, FIRST_FRAME, cache),
            chain_of(moved, begins_at, cache),
        ]
    drawn = drawn_by_one_ffmpeg(chains)
    assert all(len(each) == DRAWN_FRAMES for each in drawn)
    pairs = zip(uses, drawn[::2], drawn[1::2], strict=True)
    return {case: np.abs(there - moved).max() for case, there, moved in pairs}


LEVELS_FROM_A_KEY_ROUNDED_TO_SIX_DIGITS = 2


def keyed_across_the_drawn_frames(name: str) -> dict[str, Any]:
    tool = effects.EFFECTS[name]
    moving = {}
    for setting, (low, high) in checks.keyed_numbers(tool).items():
        if (name, setting) in checks.SKIPPED_SETTINGS:
            continue
        values = (low + (high - low) * share for share in (0.25, 0.6))
        moving[setting] = [
            {"at": seconds(frame), "value": value, "ease": "cubic-in-out"}
            for frame, value in zip((31, 37), values, strict=True)
        ]
    return tool.examples[0] | moving


@pytest.mark.parametrize("name", MOVABLE)
def test_an_effect_looks_the_same_when_its_piece_is_moved(name, library):
    tool = effects.EFFECTS[name]
    uses = {
        f"example {number}, {span}": use_of(name, example, frames)
        for number, example in enumerate(tool.examples)
        for span, frames in SPANS_AROUND_THE_FIRST_FRAME.items()
    }
    allowed = dict.fromkeys(uses, 0)
    if checks.keyed_numbers(tool):
        uses["keyed"] = use_of(name, keyed_across_the_drawn_frames(name), (-30, 60))
        allowed["keyed"] = LEVELS_FROM_A_KEY_ROUNDED_TO_SIX_DIGITS

    apart = levels_apart_when_moved(uses, library)

    assert not {case: found for case, found in apart.items() if found > allowed[case]}


@pytest.mark.parametrize(
    "joined",
    [
        {"mask": {"matte": "wipe"}},
        {"blend": "difference"},
        {"object": {"at": [0.5, 0.5]}},
        {"mask": {"matte": "wipe"}, "object": {"at": [0.5, 0.5]}, "blend": "screen"},
    ],
    ids=["mask", "blend", "object", "all"],
)
def test_a_masked_or_blended_effect_looks_the_same_when_moved(joined, library):
    use = use_of("flat", {"opacity": 0.7} | joined, (-30, 60))
    assert levels_apart_when_moved({"moved": use}, library) == {"moved": 0}


@pytest.mark.parametrize("fps", [30, 60, 30000 / 1001])
def test_a_piece_begins_an_hour_in_unless_it_needs_the_reels_frames(fps):
    hour = round(3600 * fps)
    flat = use_of("flat", {}, (0, 30))
    rain = use_of("rain", {}, (0, 30))
    assert render.piece_begins_at(90, fps, [flat]) == hour
    assert render.piece_begins_at(90, fps, [flat, rain]) == 90
    assert render.piece_begins_at(hour + 1, fps, [flat]) == hour + 1


@pytest.mark.parametrize("fps", [30, 60, 30000 / 1001, 24000 / 1001])
def test_moved_times_cover_the_same_frames_and_do_not_depend_on_the_place(fps):
    hour = round(3600 * fps)
    made = set()
    for first in (0, 1, 91, 1000, 5003):
        start, end = (round((first + frame) / fps, 6) for frame in (0, 25))
        use = effects.Use.model_validate(
            {"effect": "flat", "from": start, "to": end, "settings": {}}
        )
        moved = render.moved_to_piece(use, first, hour, fps)
        covered = effects.frames_between(moved.from_, moved.to, fps)
        assert covered == range(hour, hour + 25)
        made.add((moved.from_, moved.to))
    assert len(made) == 1


def test_a_time_between_two_frames_stays_between_them():
    use = use_of("flat", {"opacity": [{"at": 0.25 / FPS, "value": 1}]}, (0, 25))
    moved = render.moved_to_piece(use, FIRST_FRAME, 3600 * FPS, FPS)
    [key] = moved.settings["opacity"]
    assert key["at"] == pytest.approx(3600 + 0.25 / FPS, abs=1e-5)


def stills(count):
    return pmag("frames", "--edit", "--count", count)


def test_stills_of_a_drafted_edit_come_from_its_shots(folder, monkeypatch):
    monkeypatch.setattr(render, "FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL", 0)
    drawn_layer = effect("rain", 0.1, 1.5)
    pmag("build", json.dumps(reel(effects_=[drawn_layer, *whole_reel_looks(1.7)])))
    pmag("render", "--draft")
    kept = segments(folder)
    stills(3)
    assert segments(folder) == kept


def test_a_draft_uses_the_shots_drawn_for_a_close_look(folder):
    pmag("build", json.dumps(reel(effects_=whole_reel_looks(1.7))))
    stills(6)
    kept = segments(folder)
    assert sorted(map(frames_in, kept)) == [15, 18, 18]
    pmag("render", "--draft")
    assert segments(folder) == kept


def test_a_still_of_a_long_shot_does_not_draw_all_of_it(folder, monkeypatch):
    monkeypatch.setattr(render, "FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL", 5)
    pmag("build", json.dumps(reel(effects_=[effect("rain", 0.1, 1.5)])))
    stills(3)
    assert max(map(frames_in, segments(folder))) < 15


def traced_late_in_the_first_shot(folder, good):
    file = next(each for each in clips(folder) if each.clip == "c001")
    proxy = read_video(ready_proxy(folder, file))
    shape = proxy.height, proxy.width
    everything = np.ones(shape, bool)
    saved = save_fake_cutouts(
        *(folder, "c001", 1, 1.5, Of.things, (0.5, 0.5), shape),
        lambda _: everything,
        good=good,
    )
    trace = effect("trace", 0.3, 0.45, around={"at": [0.5, 0.5]})
    pmag("build", json.dumps(reel(effects_=[trace])))
    return saved


def first_still():
    return pmag("frames", "--edit", "--start", 0, "--end", 0, "--count", 1)


@pytest.mark.parametrize("frames_a_still", [0, 45])
def test_a_bad_cut_out_later_in_the_shot_does_not_refuse_a_still(
    folder, monkeypatch, frames_a_still
):
    monkeypatch.setattr(render, "FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL", frames_a_still)
    traced_late_in_the_first_shot(folder, good=False)
    first_still()
    with pytest.raises(AssertionError, match="judged bad"):
        pmag("frames", "--edit", "--start", 0.4, "--end", 0.4, "--count", 1)


@pytest.mark.parametrize("frames_a_still", [0, 45])
def test_a_missing_cut_out_later_in_the_shot_is_not_made_for_a_still(
    folder, monkeypatch, frames_a_still
):
    monkeypatch.setattr(render, "FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL", frames_a_still)
    traced_late_in_the_first_shot(folder, good=True).unlink()
    made = []
    monkeypatch.setattr(cutouts, "clip_cutouts", lambda *_: made.append(1))
    first_still()
    assert not made


def test_asking_if_a_shot_is_drawn_makes_nothing(folder, monkeypatch):
    monkeypatch.setattr(render, "FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL", 0)
    plan = reel()
    square = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]
    shape = {"points": square, "at": 1.0}
    plan["clips"][0]["zones"] = [{"shape": shape, "grade": {"exposure": 0.5}}]
    pmag("build", json.dumps(plan))
    first_still()
    masks = (folder.state / "cache/effects/zones").glob("*.mkv")
    assert max(map(frames_in, masks)) < 15


def test_a_shot_that_fails_as_a_whole_still_gives_single_stills(folder, monkeypatch):
    play = render._play_into

    def fails_for_whole_shots(folder, output, sources, options, timeout):
        if options[options.index("-frames:v") + 1] == "15":
            raise ToolError("ffmpeg failed")
        return play(folder, output, sources, options, timeout)

    monkeypatch.setattr(render, "_play_into", fails_for_whole_shots)
    pmag("build", json.dumps(reel()))
    first_still()
    assert max(map(frames_in, segments(folder))) < 15


def test_stills_are_not_tried_again_after_a_long_wait(folder, monkeypatch):
    tried = []

    def waits_in_vain(*_, **__):
        tried.append(1)
        raise ShortOfMemory("too little memory")

    monkeypatch.setattr(render, "reel_frames", waits_in_vain)
    pmag("build", json.dumps(reel()))
    with pytest.raises(AssertionError, match="too little memory"):
        first_still()
    assert len(tried) == 1
