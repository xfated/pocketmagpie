import json

import map_data
import numpy as np
import pytest
import test_transitions
from contracts.checks import keyed_colours, keyed_numbers
from helpers import (
    build_two_shots,
    ffmpeg,
    frames_in,
    pmag,
    save_fake_cutouts,
)
from test_reel_frames import assert_drawn_as_in_the_draft, held_cells

from pocketmagpie import effects, render
from pocketmagpie.assemble import load_revision
from pocketmagpie.cutouts import Of
from pocketmagpie.framing import TrackPoint
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips, make_proxies, ready_proxy
from pocketmagpie.scan import read_video, scan
from pocketmagpie.tools import run_tool

trip = test_transitions.trip
folder = test_transitions.folder

FRAMES_OF_A_PART = 20
WHOLE = 10**6
ENCODE = render.Shoot._encode
AS_BUILT = render._frames_of_a_part
LOSSLESS = [
    "-c:v",
    "libx264",
    "-preset",
    "ultrafast",
    "-qp",
    "0",
    "-bf",
    "0",
    "-g",
    "60",
]
SHOT = {"clip": "c001", "in": 0.4, "until": 1.8}
FROM, TO = 0.2, 1.6


@pytest.fixture(autouse=True)
def lossless_parts(monkeypatch):
    monkeypatch.setattr(
        render.Shoot, "_encode", lambda self, times_the_frame=1: LOSSLESS
    )
    cut_into(monkeypatch, FRAMES_OF_A_PART)


def cut_into(monkeypatch, frames):
    monkeypatch.setattr(render, "_frames_of_a_part", lambda fps: frames)


def moving_square(until):
    crossing = [{"at": 0, "value": 0.1}, {"at": until, "value": 0.9}]
    box = {"colour": "white", "x": crossing, "y": 0.5, "width": 0.3, "height": 0.2}
    return {"effect": "flat", "from": 0, "to": until, "settings": box}


def keyed_before(settings, seconds):
    if isinstance(settings, dict):
        early = "value" in settings and settings.get("at", seconds) < seconds
        return early or keyed_before(list(settings.values()), seconds)
    if isinstance(settings, list):
        return any(keyed_before(each, seconds) for each in settings)
    return False


def use(effect, start=FROM, stop=TO, **settings):
    if keyed_before(settings, start):
        start = 0
    return {"effect": effect, "from": start, "to": stop, "settings": settings}


def build(folder, monkeypatch, shot=None, uses=(), shots=None, square=True, **more):
    build_two_shots(folder, monkeypatch)
    plan = shots or [SHOT | (shot or {})]
    moving = [moving_square(plan[-1]["until"])] if square else []
    edit = {"clips": plan, "effects": [*moving, *uses], "insets": [], "collages": []}
    pmag("build", json.dumps(edit | more))


def reel_plan(folder, final=False):
    cut = load_revision(folder)
    return render._reel_plan(folder, cut, "reels_vertical", final=final)


def drawn_segments(folder):
    plan = reel_plan(folder)
    with render._segments_in_parallel(folder) as make:
        return render._segments_of_the_reel(plan, make)


def pictures(segments):
    raw = b"".join(
        run_tool("ffmpeg", "-i", path, "-pix_fmt", "yuv420p", "-f", "rawvideo")
        for path in segments
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, 320 * 3 // 2, 180)


def parts_of(folder, number=0):
    return reel_plan(folder).pieces_of_shot(number)


def assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch, number=0):
    cut_up = pictures(drawn_segments(folder))
    assert len(parts_of(folder, number)) > 1
    cut_into(monkeypatch, WHOLE)
    whole = pictures(drawn_segments(folder))
    cut_into(monkeypatch, FRAMES_OF_A_PART)
    assert whole.shape == cut_up.shape
    off = np.abs(whole.astype(int) - cut_up).reshape(len(whole), -1).max(axis=1)
    assert off.max() == 0, f"worst {off.max()}, frames {np.flatnonzero(off).tolist()}"


def cut_out_the_first_shot(folder, at, of=Of.things, end=2.2):
    file = next(each for each in clips(folder) if each.clip == "c001")
    proxy = read_video(ready_proxy(folder, file))
    shape = proxy.height, proxy.width

    def moving_across(frame):
        found = np.zeros(shape, bool)
        width = shape[1] // 4
        left = frame * 2 % (shape[1] - width)
        found[shape[0] // 3 : -shape[0] // 3, left : left + width] = True
        return found

    save_fake_cutouts(folder, "c001", 0.4, end, of, at, shape, moving_across)


def cut_out_what_is_asked_for(folder, settings):
    thing = settings.get("object") or settings.get("around")
    if thing and "at" in thing:
        cut_out_the_first_shot(
            folder, tuple(thing["at"]), Of(thing.get("of", "things"))
        )


def keyed_across_the_parts(name):
    tool = effects.EFFECTS[name]
    found = dict(tool.examples[0])
    for setting, (low, high) in keyed_numbers(tool).items():
        if setting not in ("number", "rate"):
            small, large = low + 0.25 * (high - low), low + 0.6 * (high - low)
            found[setting] = [{"at": FROM, "value": small}, {"at": TO, "value": large}]
    for setting in keyed_colours(tool):
        found[setting] = [
            {"at": FROM, "value": "#ff0000"},
            {"at": TO, "value": "#0000ff"},
        ]
    return found


EXAMPLES = [
    (name, number)
    for name in sorted(effects.EFFECTS)
    for number in range(len(effects.find(name).examples))
]
KEYED = [
    (name, "keyed")
    for name in sorted(effects.EFFECTS)
    if keyed_numbers(effects.EFFECTS[name]) or keyed_colours(effects.EFFECTS[name])
]


@pytest.mark.parametrize(("name", "example"), EXAMPLES + KEYED)
def test_an_effect_is_drawn_in_parts_as_in_the_whole_shot(
    folder, monkeypatch, library, name, example
):
    map_data.install(monkeypatch)
    pmag("maps", "fetch")
    if example == "keyed":
        settings = keyed_across_the_parts(name)
    else:
        settings = effects.find(name).examples[example]
    if name == "map":
        keyed = {k: v for k, v in settings.items() if k == "opacity"}
        settings = {"show": ["Japan"]} | keyed
    build(folder, monkeypatch, uses=[use(name, **settings)])
    cut_out_what_is_asked_for(folder, settings)
    [_, added] = load_revision(folder).effects

    if effects.run_up_of(added, 30) is None:
        assert len(parts_of(folder)) == 1
    else:
        assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


def test_an_effect_that_does_not_say_how_far_it_looks_back_is_found(
    folder, monkeypatch
):
    build(folder, monkeypatch, uses=[use("echo")])
    monkeypatch.setattr(effects, "run_up_of", lambda use, fps: 0)

    with pytest.raises(AssertionError, match="worst"):
        assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


ECHO = use("echo", gap=0.1, count=4)


def smooth_step(first, stop):
    return use("step", first / 30, stop / 30, rate=12, smear=1, smooth=True)


JOINED_EFFECTS = {
    **{
        f"a smooth step on frames {first} to {stop}": [smooth_step(first, stop)]
        for first, stop in ((4, 20), (20, 38))
    },
    "two echoes, the first drawn listed last": [
        use("echo", 0.2, 1.6, gap=0.1, count=4),
        use("echo", 0, 19 / 30, gap=0.1, count=4, under_insets=True),
    ],
    "an echo just after a step": [use("step", 0.2, 0.62, rate=3), use("echo", 0.6)],
    "a step drawn over an echo": [ECHO, use("step", 0.2, 0.62, rate=6)],
    "an echo under the insets": [ECHO | {"settings": {"under_insets": True}}],
    "a masked and cut echo": [use("echo", mask=held_cells(), blend="normal")],
}


@pytest.mark.parametrize("name", JOINED_EFFECTS)
def test_effects_that_look_back_on_each_other_are_drawn_as_in_the_whole_shot(
    folder, monkeypatch, name
):
    build(folder, monkeypatch, uses=JOINED_EFFECTS[name])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


@pytest.mark.parametrize("setting", ["opacity", "width"])
def test_a_part_counts_time_as_the_whole_shot_does(folder, monkeypatch, setting):
    keys = [{"at": FROM, "value": 0.2}, {"at": TO, "value": 0.9}]
    moving = use("flat", colour="#ff0000", **{setting: keys})
    late_grain = use("grain", 1.5, 1.6, amount=0.5)
    build(folder, monkeypatch, uses=[moving, late_grain])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


SHAKE = {"move": "shake", "settings": {}}
GREYED = {"grade": {"saturation": -1}, "key": {"light": [0.2, 0.8]}}
PLAYED = {
    "plain": {},
    "slow": {"speed": 0.8},
    "fast": {"speed": 1.5, "in": 0.1},
    "keyed speed": {
        "speed": [{"at": 0, "value": 0.8}, {"at": 1.8, "value": 1.6}],
        "in": 0.1,
    },
    "frozen": {"freeze": True},
    "slow motion": {"speed": 0.3},
    "soft": {"soft": [{"at": 0, "value": 0.05}, {"at": 1.8, "value": 0}]},
    "moved": {"moves": [SHAKE]},
    "zoned": {"zones": [GREYED]},
    "evened": {"remove_flicker": 0.1},
}


@pytest.mark.parametrize("name", PLAYED)
def test_a_way_to_play_a_clip_is_drawn_in_parts_as_in_the_whole_shot(
    folder, monkeypatch, name
):
    grain = use("grain", amount=0.5)
    build(folder, monkeypatch, PLAYED[name], [use("echo"), grain])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


def test_a_photo_and_a_followed_crop_are_drawn_in_parts_as_in_the_whole_shot(
    folder, monkeypatch
):
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=180x320",
        "-frames:v",
        "1",
        folder.root / "p.jpg",
    )
    scan(folder)
    make_proxies(folder)
    pmag("analyse")
    [photo] = [each.clip for each in clips(folder) if each.kind == "photo"]
    build(folder, monkeypatch, {"clip": photo, "in": 0}, [use("echo")])
    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)

    build(
        folder,
        monkeypatch,
        {"clip": "c002", "in": 0.1, "until": 1.4},
        [use("echo", stop=1.2)],
    )
    head = load_revision(folder)
    saved = folder.artifacts / f"edits/{head.alternative}/r{head.revision:04}.json"
    found = json.loads(saved.read_text())
    found["clips"][0]["track"] = [
        TrackPoint(at=n / 10, box=(0.6 - 0.02 * n, 0.3, 0.1, 0.3)).model_dump()
        for n in range(19)
    ]
    saved.write_text(json.dumps(found))
    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


INSET = {
    "clip": "c002",
    "in": 0.1,
    "from": 0.3,
    "to": 1.3,
    "box": {"x": 0.5, "y": 0.5, "width": 0.6, "height": 0.6},
    "matte": held_cells(),
}
STEADIED = {"steady": {"smoothing": 0.5, "edges": "zoom"}}
INSETS = {
    "plain": {},
    "slow": {"speed": 0.8},
    "fast": {"speed": 1.5},
    "keyed speed": {"speed": [{"at": 0.3, "value": 0.8}, {"at": 1.3, "value": 1.6}]},
    "frozen": {"freeze": True},
    "slow motion": {"speed": 0.3},
    "steadied": STEADIED,
    "painted": {"clip": "c001", "freeze": True, "matte": None, "paint": {}},
    "in the shot": {"in_shot": True},
}


BOX = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.4}
KEYED_BOX_VALUES = {
    "x": (0.3, 0.7, "cubic-out"),
    "scale": (0.6, 1.4, "linear"),
    "rotation": (0, 20, "linear"),
    "opacity": (0.2, 1, "linear"),
}
KEYED_BOX = BOX | {
    setting: [{"at": 0, "value": low}, {"at": 10, "value": high, "ease": ease}]
    for setting, (low, high, ease) in KEYED_BOX_VALUES.items()
}


def add_a_long_clip(folder, source="testsrc2=s=180x320", seconds=12):
    ffmpeg(
        *("-f", "lavfi", "-i", f"{source}:r=30", "-t", str(seconds)),
        *("-pix_fmt", "yuv420p", folder.root / "long.mp4"),
    )
    scan(folder)
    make_proxies(folder)
    pmag("analyse")
    [long] = [each.clip for each in clips(folder) if each.path.endswith("long.mp4")]
    return long


def test_joins_are_on_keyframes_and_only_later_parts_hold_back_their_start(
    folder, monkeypatch
):
    monkeypatch.setattr(render.Shoot, "_encode", ENCODE)
    monkeypatch.setattr(render, "_frames_of_a_part", AS_BUILT)
    long = add_a_long_clip(folder)
    build(folder, monkeypatch, {"clip": long, "until": 11.4}, square=False)

    first, *later = [path.read_bytes() for path in drawn_segments(folder)]

    assert [each.first for each in parts_of(folder)] == [0, 120, 240]
    assert b"vbv_maxrate" not in first
    kbits = round(reel_plan(folder).shoot.bitrate * 1000)
    limits = f"vbv_maxrate={kbits} vbv_bufsize={kbits} ".encode()
    assert [limits in each for each in later] == [True, True]


LONG_INSETS = {
    "plain": {},
    "painted": {"freeze": True, "paint": {}},
    "much larger at the end": {
        "box": BOX
        | {
            "width": 1,
            "height": 0.8,
            "scale": [{"at": 0, "value": 0.6}, {"at": 10, "value": 6}],
        }
    },
}


@pytest.mark.parametrize("name", LONG_INSETS)
def test_a_keyed_inset_late_in_a_long_shot_is_drawn_in_parts_as_in_the_whole_shot(
    folder, monkeypatch, name
):
    long = add_a_long_clip(folder)
    cut_into(monkeypatch, 100)
    inset = {"clip": long, "in": 0.1, "from": 0, "to": 10.9, "box": KEYED_BOX}
    inset |= LONG_INSETS[name] | {"shadow": {"opacity": 0.9}}
    shot = {"clip": long, "until": 11.0}
    build(folder, monkeypatch, shot, square=False, insets=[inset])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


def at_the_film_rate(folder):
    path = folder.state / "folder.json"
    saved = json.loads(path.read_text())
    reels = presets(folder).formats["reels_vertical"].model_dump(exclude_none=True)
    saved["presets"]["formats"] = {"reels_vertical": reels | {"fps": 30000 / 1001}}
    path.write_text(json.dumps(saved))


def test_a_moving_shadow_stays_in_step_at_a_film_rate(folder, monkeypatch):
    long = add_a_long_clip(folder)
    cut_into(monkeypatch, 120)
    inset = {"clip": long, "in": 0.1, "from": 0, "to": 10.5, "box": BOX}
    inset |= {"matte": {"matte": "tones", "settings": {"light": [0.45, 1]}}}
    inset |= {"shadow": {"opacity": 0.9}}
    at_the_film_rate(folder)
    shot = {"clip": long, "until": 11.0}
    build(folder, monkeypatch, shot, square=False, insets=[inset])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


@pytest.mark.parametrize("name", INSETS)
def test_an_inset_is_drawn_in_parts_as_in_the_whole_shot(folder, monkeypatch, name):
    inset = {k: v for k, v in (INSET | INSETS[name]).items() if v is not None}
    flat = use("flat", 0.3, 1.5, colour="white", mask=held_cells())
    under = use("echo", under_insets=True)
    build(folder, monkeypatch, uses=[flat, under], insets=[inset])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


def cell(clip, column, lands):
    return {"clip": clip, "in": 0, "lands": lands, "column": column, "row": 1}


@pytest.mark.parametrize("behind", [False, True])
def test_a_collage_across_two_parts_is_drawn_as_in_the_whole_shot(
    folder, monkeypatch, behind
):
    collage = {
        "from": 0.4,
        "to": 1.6,
        "columns": 4,
        "rows": 4,
        "cells": [cell("c002", 1, 0.4), cell("c001", 2, 0.9) | {"freeze": True}],
    }
    if behind:
        collage["behind"] = {"at": [0.5, 0.5]}
    build(folder, monkeypatch, collages=[collage])
    cut_out_the_first_shot(folder, (0.5, 0.5))

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


def between_transitions(length=0.2):
    first = {"transition": "mix", "length": 0.2}
    second = {"transition": "mix", "length": length}
    return [
        {"clip": "c002", "in": 0.1, "until": 0.3, "then": first},
        {"clip": "c001", "in": 0.4, "until": 2.1, "then": second},
        {"clip": "c002", "in": 0.5, "until": 2.6},
    ]


def test_a_long_shot_between_two_transitions_is_drawn_as_in_the_whole_shot(
    folder, monkeypatch
):
    echo = use("echo", 0.3, 2.0)
    build(folder, monkeypatch, shots=between_transitions(), uses=[echo])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch, number=1)


def test_a_shot_that_parts_could_change_is_drawn_whole(folder, monkeypatch):
    not_cut = {
        "steadied": {"shot": STEADIED},
        "inside a step": {"uses": [use("step", 0, 1.8)]},
        "inside an erase": {"uses": [use("erase", 0, 1.8, object={"at": [0.5, 0.5]})]},
        "under a steadied slowed inset": {
            "insets": [INSET | STEADIED | {"speed": 0.3}]
        },
        "reversed": {"shot": {"reverse": True}},
    }
    for name, edit in not_cut.items():
        build(folder, monkeypatch, **edit)
        assert len(parts_of(folder)) == 1, name

    build(folder, monkeypatch)
    assert len(parts_of(folder)) == 3
    assert len(reel_plan(folder, final=True).pieces_of_shot(0)) == 1
    wall = {"transition": "wall", "length": 0.4}
    ends = [
        {"clip": "c002", "in": 0.5, "until": 2.1},
        {"clip": "c001", "in": 2, "until": 2.4},
        {"clip": "c002", "in": 1, "until": 2.9, "then": wall},
        {"clip": "c001", "in": 1, "until": 3.2},
    ]
    build(folder, monkeypatch, shots=[SHOT, *ends])
    assert len(parts_of(folder)) == 1


def test_a_part_may_begin_where_a_step_begins_but_not_inside_it(folder, monkeypatch):
    step = use("step", 0.2, 0.62, rate=6)
    echo_drawn_first = use("echo", 0.6, under_insets=True)
    build(folder, monkeypatch, uses=[step, echo_drawn_first])
    assert [each.first for each in parts_of(folder)] == [0, 40]
    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)

    build(folder, monkeypatch, uses=[use("step", 20 / 30, 1.0, rate=6)])
    assert [each.run_up for each in parts_of(folder)] == [0, 1, 1]
    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


def erase(first, stop):
    return use("erase", first / 30, stop / 30, object={"at": [0.5, 0.5]})


ERASES_BESIDE_A_CUT = {
    "that ends at a cut of a slowed clip": ({"speed": 0.8}, [erase(0, 20)]),
    "reached by the run-up of an echo listed before it": ({}, [ECHO, erase(0, 10)]),
    "over a cut that an echo listed after it starts before": (
        {},
        [erase(15, 24), ECHO],
    ),
}


@pytest.mark.parametrize("name", ERASES_BESIDE_A_CUT)
def test_no_part_begins_or_ends_inside_an_erase(folder, monkeypatch, name):
    shot, uses = ERASES_BESIDE_A_CUT[name]
    build(folder, monkeypatch, shot, uses)
    played = 1.8 * shot.get("speed", 1)
    cut_out_the_first_shot(folder, (0.5, 0.5), end=round(0.4 + played, 2))
    [erased] = [e for e in load_revision(folder).effects if e.effect == "erase"]
    inside = effects.frames_between(erased.from_, erased.to, 30)[1:]

    for part in parts_of(folder)[1:]:
        assert not {part.first, part.first - part.run_up} & set(inside), part
    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


ON_ONE_PART = {
    "nothing": {},
    "a title": {"uses": [use("flat", 1.4, 1.6, colour="#ff0000")]},
    "an inset": {"insets": [INSET | {"from": 1.4, "to": 1.6}]},
    "a collage": {
        "collages": [
            {
                "from": 1.4,
                "to": 1.6,
                "columns": 1,
                "rows": 1,
                "cells": [cell("c002", 1, 1.4)],
                "background": None,
            }
        ]
    },
}


@pytest.mark.parametrize("name", ON_ONE_PART)
def test_a_part_with_nothing_on_it_is_drawn_as_in_the_whole_shot(
    folder, monkeypatch, name
):
    detailed = add_a_long_clip(folder, "mandelbrot=s=720x1280", seconds=3)
    build(folder, monkeypatch, {"clip": detailed}, square=False, **ON_ONE_PART[name])

    assert_parts_draw_what_the_whole_shot_draws(folder, monkeypatch)


def test_a_shot_under_one_and_a_half_parts_is_one_file(folder, monkeypatch):
    build(folder, monkeypatch)
    cut_into(monkeypatch, 36)
    assert [each.frames for each in parts_of(folder)] == [36, 18]
    cut_into(monkeypatch, 37)

    assert parts_of(folder) == [render._Piece(0, 54, 0)]

    build(folder, monkeypatch, {"until": 1.5})
    cut_into(monkeypatch, 20)
    assert [each.frames for each in parts_of(folder)] == [20, 25]


def test_a_change_leaves_the_parts_before_it_as_they_are(folder, monkeypatch):
    grain = use("grain", 1.7, 1.8, amount=0.5)

    def parts(uses=(), **edit):
        build(folder, monkeypatch, square=False, uses=[*uses, grain], **edit)
        return [path.name for path in drawn_segments(folder)]

    first = parts()
    assert parts(shot={"until": 2.2})[:2] == first[:2]
    stepped = parts(uses=[use("step", 1.2, 1.6)])
    assert len(stepped) == 2
    assert stepped[0] == first[0]
    title = parts(uses=[use("flat", 1.4, 1.6, colour="#ff0000")])
    assert title[:2] == first[:2]
    assert title[2] != first[2]


def test_the_first_effect_that_needs_the_videos_time_redraws_the_parts_once(
    folder, monkeypatch
):
    def parts(*uses):
        build(folder, monkeypatch, uses=uses)
        return [path.name for path in drawn_segments(folder)]

    title = use("flat", 1.4, 1.6, colour="#ff0000")
    grain = use("grain", 1.5, 1.6, amount=0.5)
    plain = parts()
    assert parts(title)[:2] == plain[:2]
    grained = parts(grain)
    assert not set(grained) & set(plain)
    assert parts(grain, title)[:2] == grained[:2]


def test_a_new_length_of_the_next_transition_changes_only_the_last_part(
    folder, monkeypatch
):
    def parts(length):
        build(folder, monkeypatch, shots=between_transitions(length), square=False)
        plan = reel_plan(folder)
        return [plan.piece(1, each).video for each in plan.pieces_of_shot(1)]

    before, after = parts(0.2), parts(0.3)

    assert before[:-1] == after[:-1]
    assert before[-1] != after[-1]


def test_a_look_at_the_start_draws_only_the_parts_it_shows(folder, monkeypatch):
    build(folder, monkeypatch, uses=[use("echo")])
    cache = folder.state / "cache/segments"

    cut = load_revision(folder)
    render.reel_frames(
        folder, cut, "reels_vertical", range(0, 18, 3), shared_with_drafts=True
    )

    [first] = cache.glob("*.mp4")
    pmag("render", "--draft")
    assert first in set(cache.glob("*.mp4"))
    assert len(list(cache.glob("*.mp4"))) == 3


LATE = 38
OVER_ECHOES = {
    "two": [use("echo"), use("echo", gap=0.05, count=2)],
    "after a step": [use("step", 0.2, 1.0, rate=6), use("echo", 1.0, 1.6)],
}


def draw_every_still_on_its_own(monkeypatch):
    monkeypatch.setattr(render, "FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL", 0)


def still_of(folder, frame):
    cut = load_revision(folder)
    return render.reel_frames(folder, cut, "reels_vertical", [frame])[frame]


@pytest.mark.parametrize("name", OVER_ECHOES)
def test_stills_of_a_shot_in_parts_are_the_drafts(folder, monkeypatch, name):
    grain = use("grain", amount=0.5)
    build(folder, monkeypatch, uses=[*OVER_ECHOES[name], grain])

    assert_drawn_as_in_the_draft(folder, [20, 25, LATE, 47])
    draw_every_still_on_its_own(monkeypatch)
    assert_drawn_as_in_the_draft(folder, [25, 28, 34, LATE, 47])
    for frame in (28, LATE):
        assert_drawn_as_in_the_draft(folder, [frame])


def test_a_picture_under_an_echo_draws_only_a_short_run_up(folder, monkeypatch):
    build(folder, monkeypatch, uses=[use("echo", gap=0.1, count=4)])
    both = render.reel_frames(
        folder, load_revision(folder), "reels_vertical", [25, LATE]
    )
    assert both[25].video == both[LATE].video
    draw_every_still_on_its_own(monkeypatch)

    still = still_of(folder, LATE)

    assert frames_in(still.video) == still.frame + 1 < 16


def pixels_of_still(folder, frame):
    still = still_of(folder, frame)
    return pictures([still.video]).reshape(frames_in(still.video), -1)[still.frame]


@pytest.mark.parametrize(
    "part_frames", [WHOLE, FRAMES_OF_A_PART], ids=["short shot", "shot in parts"]
)
def test_a_grainy_picture_under_an_echo_is_exactly_the_shots(
    folder, monkeypatch, part_frames
):
    cut_into(monkeypatch, part_frames)
    build(folder, monkeypatch, uses=[use("echo"), use("grain", amount=0.5)])
    drawn_from_the_start = pixels_of_still(folder, LATE)

    draw_every_still_on_its_own(monkeypatch)

    assert np.array_equal(pixels_of_still(folder, LATE), drawn_from_the_start)


def test_a_collage_that_draws_nothing_in_a_shot_leaves_its_file_as_it_was(
    folder, monkeypatch
):
    def second_shot(collages):
        shots = [{"clip": "c001", "in": 0.4, "until": 0.5}]
        shots += [{"clip": "c002", "in": 0.5, "until": 1.1}]
        flat = use("flat", 0.6, 1.0, colour="#ff0000")
        build(
            folder,
            monkeypatch,
            shots=shots,
            uses=[flat],
            square=False,
            collages=collages,
        )
        return drawn_segments(folder)[1].name

    over = {"from": 0, "to": 0.8, "columns": 2, "rows": 2, "background": None}
    over["cells"] = [cell("c002", 1, 0) | {"until": 0.4}]

    assert second_shot([over]) == second_shot([])
    assert second_shot([over | {"background": "#00ff00"}]) != second_shot([])
