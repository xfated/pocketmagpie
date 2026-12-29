import json
from functools import cache
from pathlib import Path
from threading import Event

import map_data
import numpy as np
import pytest
import test_transitions
from helpers import build_two_shots, ffmpeg, pmag, save_fake_cutouts

from pocketmagpie import effects, render
from pocketmagpie.assemble import load_revision
from pocketmagpie.cutouts import Of
from pocketmagpie.proxies import clips, make_proxies, ready_proxy
from pocketmagpie.render import reel_frames
from pocketmagpie.scan import read_video, scan
from pocketmagpie.sheets import changed_box
from pocketmagpie.tools import NotMadeYet, _run, only_what_is_made, run_tool

trip = test_transitions.trip
folder = test_transitions.folder

WIDTH, HEIGHT = 180, 320
IN_THE_WINDOW_AND_THE_SECOND_SHOT = [13, 16, 21, 26, 30]
FPS, FRAMES_OF_A_SHOT = 30, 15
FRAMES_CHECKED_IN_A_SHOT = [6, 11]


def box_crossing_the_reel():
    crossing = [{"at": 0, "value": 0.1}, {"at": 1.1, "value": 0.9}]
    box = {"colour": "white", "x": crossing, "y": 0.5, "width": 0.3, "height": 0.2}
    return {"effect": "flat", "from": 0, "to": 1.1, "settings": box}


def build(folder, monkeypatch, shots=({}, {}), effects=(), **more):
    build_two_shots(folder, monkeypatch)
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5, "then": {"transition": "mix"}},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
    plan[0]["then"]["length"] = 0.2
    plan = [shot | change for shot, change in zip(plan, shots, strict=True)]
    moving = [box_crossing_the_reel(), *effects]
    pmag("build", json.dumps({"clips": plan, "effects": moving} | more))


@cache
def pictures(video: Path):
    raw = run_tool("ffmpeg", "-i", video, "-pix_fmt", "bgr24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3)


def frames_that_differ_from_the_draft(folder, frames):
    [video] = pmag("render", "--draft")["files"]
    cut = load_revision(folder)

    stills = reel_frames(folder, cut, "reels_vertical", frames)

    drafted = pictures(Path(video))
    return [
        frame
        for frame in frames
        if changed_box(
            drafted[frame], pictures(stills[frame].video)[stills[frame].frame]
        )
        is not None
    ]


def assert_drawn_as_in_the_draft(folder, frames):
    assert not frames_that_differ_from_the_draft(folder, frames)


def save_cut_out_moving_across(folder, settings):
    file = next(each for each in clips(folder) if each.clip == "c002")
    proxy = read_video(ready_proxy(folder, file))
    shape = proxy.height, proxy.width

    def moving_across(frame):
        found = np.zeros(shape, bool)
        width = shape[1] // 6
        left = frame * width // 3 % (shape[1] - width)
        found[shape[0] // 3 : -shape[0] // 3, left : left + width] = True
        return found

    of = Of(settings.get("object", settings.get("around")).get("of", "things"))
    save_fake_cutouts(folder, "c002", 0.5, 1.0, of, (0.5, 0.5), shape, moving_across)


def box_crossing(start, end):
    crossing = [{"at": start, "value": 0.1}, {"at": end, "value": 0.9}]
    box = {"colour": "white", "x": crossing, "y": 0.5, "width": 0.3, "height": 0.2}
    return {"effect": "flat", "from": start, "to": end, "settings": box}


@pytest.mark.parametrize("half", [0, 1], ids=["first half", "second half"])
def test_a_frame_drawn_alone_with_any_effect_is_the_drafts(
    folder, monkeypatch, library, half
):
    map_data.install(monkeypatch)
    pmag("maps", "fetch")
    build_two_shots(folder, monkeypatch)
    plan, uses, wanted = [], [], {}
    for n, name in enumerate(sorted(effects.EFFECTS)[half::2]):
        first = n * FRAMES_OF_A_SHOT
        start, stop = first / FPS, (first + FRAMES_OF_A_SHOT) / FPS
        plan.append({"clip": "c002", "in": 0.5, "until": round(stop, 6)})
        settings = effects.find(name).examples[0]
        if name == "map":
            settings = {"show": ["Japan"]}
        stays_in_its_shot = name in ("erase", "trace")
        if stays_in_its_shot:
            save_cut_out_moving_across(folder, settings)
        begins = start if stays_in_its_shot or not n else start - 0.2
        uses.append(box_crossing(round(start, 6), round(stop, 6)))
        times = {"from": round(begins, 6), "to": round(stop - 0.1, 6)}
        uses.append({"effect": name, "settings": settings} | times)
        wanted[name] = [first + each for each in FRAMES_CHECKED_IN_A_SHOT]
    pmag("build", json.dumps({"clips": plan, "effects": uses}))

    every = [frame for frames in wanted.values() for frame in frames]
    differ = frames_that_differ_from_the_draft(folder, every)

    assert not {
        name: found
        for name, frames in wanted.items()
        if (found := [f for f in frames if f in differ])
    }


def held_cells():
    wipe = {"matte": "wipe", "settings": {"angle": 0.0}}
    cells = {"columns": 6, "rows": 10, "share": 0.5, "hold": 0.2}
    return wipe | {"cells": cells}


def test_a_look_that_may_only_use_what_is_made_makes_no_layer(
    folder, monkeypatch, drawn
):
    look = {"words": "one", "font": "Anton", "size": 0.09, "colour": "white"}
    title = {"effect": "text", "from": 0, "to": 0.4, "settings": look}
    window = {"clip": "c002", "in": 0, "lands": 0, "soft": 0.05}
    window["box"] = {"x": 0.5, "y": 0.5, "width": 0.4, "height": 0.3}
    collage = {"from": 0, "to": 0.4, "cells": [window]}
    build(folder, monkeypatch, effects=[title], collages=[collage])
    plan = render._reel_plan(
        folder, load_revision(folder), "reels_vertical", final=False
    )
    before = set(folder.state.rglob("cache/**/*.*"))

    with pytest.raises(NotMadeYet), only_what_is_made():
        plan.piece(0, plan.pieces_of_shot(0)[0])

    assert set(folder.state.rglob("cache/**/*.*")) == before
    assert drawn == []


def test_frames_of_an_inset_and_an_effect_with_held_cells_are_the_drafts(
    folder, monkeypatch
):
    inset = {
        "clip": "c001",
        "in": 0.2,
        "from": 0.3,
        "to": 1.0,
        "box": {"x": 0.5, "y": 0.5, "width": 0.6, "height": 0.6},
        "matte": held_cells(),
    }
    flat = {"colour": "white", "mask": held_cells()}
    use = {"effect": "flat", "from": 0.3, "to": 1.0, "settings": flat}
    build(folder, monkeypatch, insets=[inset], effects=[use])

    assert_drawn_as_in_the_draft(folder, IN_THE_WINDOW_AND_THE_SECOND_SHOT)


def test_frames_of_reversed_slowed_and_moved_shots_are_the_drafts(folder, monkeypatch):
    shake = {"move": "shake", "settings": {}}
    build(
        folder,
        monkeypatch,
        shots=({"reverse": True}, {"speed": 0.5, "moves": [shake]}),
        effects=[{"effect": "echo", "from": 0.0, "to": 1.0, "settings": {}}],
    )

    assert_drawn_as_in_the_draft(folder, [0, 7, 13, 20, 27])


def test_frames_of_a_wall_of_earlier_shots_are_the_drafts(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    plan = [
        {"clip": "c001", "in": 1, "until": 0.3},
        {"clip": "c002", "in": 0.5, "until": 0.6},
        {"clip": "c001", "in": 2, "until": 0.9},
        {"clip": "c002", "in": 1, "until": 1.4},
        {"clip": "c001", "in": 1, "until": 1.7},
    ]
    plan[3]["then"] = {"transition": "wall", "length": 0.4}
    pmag("build", json.dumps({"clips": plan}))
    window_starts = 36

    assert_drawn_as_in_the_draft(folder, [window_starts + 1, window_starts + 7])


def test_frames_of_footage_between_the_reels_frames_are_the_drafts(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    moving = folder.root / "moving.mp4"
    of_each = "r=24000/1001:d=2"
    crossing = (
        f"color=black:s=180x320:{of_each}[back];color=white:s=60x60:{of_each}[box];"
        "[back][box]overlay=x=mod(150*t\\,120):y=130"
    )
    ffmpeg("-f", "lavfi", "-i", crossing, "-pix_fmt", "yuv420p", moving)
    scan(folder)
    make_proxies(folder)
    pmag("analyse")
    [clip] = [each.clip for each in clips(folder) if each.path == moving.name]
    pmag("build", json.dumps({"clips": [{"clip": clip, "in": 0.1, "until": 1.0}]}))

    assert_drawn_as_in_the_draft(folder, [7, 11, 16, 22, 29])


def test_an_interrupted_draft_does_not_render_its_stopped_shots_again(
    folder, monkeypatch
):
    started = Event()
    starts = []

    def killed_with_the_draft(folder, make, *given):
        def one_ffmpeg(*command, **options):
            starts.append(command)
            started.set()
            return _run("sh", ["sh", "-c", "sleep 1; exit 1"], timeout=5)

        play(folder, one_ffmpeg, *given)

    play = render._play
    monkeypatch.setattr(render, "_play", killed_with_the_draft)
    source = folder.root / "any.mp4"

    with pytest.raises(KeyboardInterrupt), render._segments_in_parallel(folder) as make:
        make(lambda: None, folder, "shot", [(source, "0", 1.0)], [], 60)
        started.wait()
        raise KeyboardInterrupt

    assert len(starts) == 1
