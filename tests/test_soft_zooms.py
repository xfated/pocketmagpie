import json
from pathlib import Path

import numpy as np
import test_transitions
from helpers import build_two_shots, ffmpeg, pmag, song_and_lengths

from pocketmagpie.proxies import make_proxies, proxy_path
from pocketmagpie.scan import library, scan
from pocketmagpie.state import open_folder
from pocketmagpie.tools import run_tool

trip = test_transitions.trip
folder = test_transitions.folder


def zoom(to, start=0.0):
    keys = [{"at": start, "value": 1}, {"at": start + 0.3, "value": to}]
    return [{"move": "frame", "settings": {"zoom": keys}}]


def plan(first=None, second=None, **more):
    clips = [
        {"clip": "c001", "in": 1, "until": 0.5, "moves": first or []},
        {"clip": "c002", "in": 0.5, "until": 1.1, "moves": second or []},
    ]
    return json.dumps({"clips": clips} | more)


def soft(warnings):
    return [each for each in warnings if "look soft" in each]


def test_a_zoom_past_the_footage_warns_in_build_render_and_to_fix(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    assert soft(pmag("build", plan(first=zoom(1.5)))["warnings"]) == []

    [warning] = soft(
        pmag("build", plan(first=zoom(2.5), second=zoom(1.2, 0.5)))["warnings"]
    )

    assert warning.startswith("Zoomed in too far")
    assert "Shot 1: enlarged 2.13x, sharp up to zoom 1.7." in warning
    assert warning.endswith("Shot 2: enlarged 1.8x, sharp up to zoom 1.0.")
    assert soft(pmag("render")["warnings"]) == [warning]
    [entry] = [
        each for each in pmag("review-pack")["to_fix"] if each["what"] == "warning"
    ]
    assert entry["shots"] == [1, 2]
    assert entry["detail"].startswith(warning[:100])


def test_insets_and_collage_cells_count_and_each_is_listed_once(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    box = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
    inset = {"clip": "c002", "in": 0.5, "from": 0, "to": 0.4, "box": box}
    cell = {"clip": "c002", "in": 0.5, "column": 1, "row": 1, "lands": 0.1}
    collage = {"from": 0.1, "to": 0.4, "columns": 1, "rows": 1, "cells": [cell]}
    cell["crops"] = {"reels_vertical": {"zoom": 2}}
    pmag("set", "formats=reels_vertical,feed_portrait")

    made = pmag("build", plan(insets=[inset | {"moves": zoom(2)}], collages=[collage]))

    listed = " ".join(soft(made["warnings"]))
    assert listed.count("Inset 1: enlarged") == 1
    assert listed.count("Collage 1 cell 1: enlarged") == 1
    assert listed.count(" in reels_vertical") + listed.count(" in feed_portrait") == 2


def test_a_shot_too_small_for_its_format_says_no_zoom_would_help(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("set-folder", "presets.formats.reels_vertical.size=1080x1920")

    [small] = soft(pmag("build", plan(second=zoom(1.2, 0.5)))["warnings"])

    assert "with no zoom move" in small
    assert "Shot 2: enlarged" in small
    assert "sharp up to" not in small


def test_shots_that_are_alike_are_named_together(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    both = plan(first=zoom(2.5), second=zoom(2.5, 0.5)).replace("c002", "c001")

    [warning] = soft(pmag("build", both)["warnings"])

    assert warning.endswith("Shots 1 and 2: enlarged 3.75x, sharp up to zoom 1.0.")


def test_a_shot_made_smaller_in_its_frame_can_zoom_further(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("set", "framing.default_mode=fit")
    box = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}
    inset = {"clip": "c002", "in": 0.5, "from": 0, "to": 0.4, "box": box}
    window = inset | {"window": True, "moves": zoom(2.5)}
    zoomed = plan(first=zoom(2.5), insets=[window])
    whole = " ".join(soft(pmag("build", zoomed)["warnings"]))
    assert "Shot 1: enlarged" in whole and "Inset 1: enlarged" in whole

    pmag("set", "framing.fit_scale=0.3")

    assert soft(pmag("build", zoomed)["warnings"]) == []


def middle_row(video, width, height):
    raw = run_tool(
        "ffmpeg", "-i", video, "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo"
    )
    return np.frombuffer(raw, np.uint8).reshape(height, width)[height // 2]


def test_a_final_zoomed_two_times_reads_the_original_at_full_size(
    tmp_path, monkeypatch
):
    made = tmp_path / "Trip"
    made.mkdir()
    fine_stripes = (
        "color=s=2160x3840:r=30:d=1.5,format=gray,geq=lum='255*lt(mod(X,4),2)'"
    )
    ffmpeg(
        *("-f", "lavfi", "-i", fine_stripes, "-pix_fmt", "yuv420p"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", made / "a.mp4"),
    )
    folder = open_folder(made)
    scan(folder)
    make_proxies(folder)
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    song_and_lengths(folder)
    held = [{"move": "frame", "settings": {"zoom": 2}}]
    shot = {"clip": "c001", "in": 0, "until": 1.1, "moves": held}
    assert soft(pmag("build", json.dumps({"clips": [shot]}))["warnings"]) == []

    [final] = pmag("render", "--final")["files"]

    [proxy] = [proxy_path(folder, file) for file in library(folder).files]
    assert np.std(middle_row(proxy, 720, 1280)) < 30
    assert np.std(middle_row(Path(final), 1080, 1920)) > 80
