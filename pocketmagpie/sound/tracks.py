import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie.tools import run_tool


class Track(NamedTuple):
    number: int
    channels: int
    rate: int


def probe_sound(source: Path, run: Callable[..., bytes] = run_tool) -> dict[str, Any]:
    show = ["-select_streams", "a", "-of", "json", "-show_entries"]
    show += [
        "stream=sample_fmt,sample_rate,channels:stream_disposition=default:format=duration"
    ]
    probed: dict[str, Any] = json.loads(run("ffprobe", *show, source))
    return probed


def best_track(probed: dict[str, Any]) -> Track | None:
    # iPhone spatial audio is a second, APAC track that ffmpeg can't decode, though
    # ffmpeg 9 names it. ffprobe gives a sample_fmt only where it found a decoder.
    tracks = [
        (not track["disposition"]["default"], number, track)
        for number, track in enumerate(probed["streams"])
        if "sample_fmt" in track
    ]
    if not tracks:
        return None
    _, number, track = min(tracks)
    return Track(number, track["channels"], int(track["sample_rate"]))
