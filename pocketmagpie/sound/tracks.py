import json
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie.tools import run_tool


class Track(NamedTuple):
    number: int
    channels: int


def probe_sound(source: Path) -> dict[str, Any]:
    show = ["-select_streams", "a", "-of", "json", "-show_entries"]
    show += ["stream=codec_name,channels:stream_disposition=default:format=duration"]
    probed: dict[str, Any] = json.loads(run_tool("ffprobe", *show, source))
    return probed


def best_track(probed: dict[str, Any]) -> Track | None:
    # iPhone videos have a second track that ffmpeg has no decoder or name for.
    tracks = [
        (not track["disposition"]["default"], number, track["channels"])
        for number, track in enumerate(probed["streams"])
        if track.get("codec_name", "unknown") != "unknown"
    ]
    if not tracks:
        return None
    _, number, channels = min(tracks)
    return Track(number, channels)
