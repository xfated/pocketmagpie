from pathlib import Path
from typing import NamedTuple

import numpy as np

from pocketmagpie.analyse import analysed, load_shots, seconds_during
from pocketmagpie.assemble import Revision, footage_span
from pocketmagpie.colour import measure_tone
from pocketmagpie.state import Folder
from pocketmagpie.tools import run_tool

SAMPLES_PER_SECOND = 4
SAMPLE_EDGE = 64

type Light = float


class Brightness(NamedTuple):
    clips: Light
    draft: Light


def brightness(folder: Folder, cut: Revision, draft: Path) -> Brightness | None:
    clips = _light_of_the_clips(folder, cut)
    return None if clips is None else Brightness(clips, _light_of_the_video(draft))


def _light_of_the_clips(folder: Folder, cut: Revision) -> Light | None:
    tones = load_shots(folder).tones if analysed(folder) else {}
    if not all(tones.get(clip.file) for clip in cut.clips):
        return None
    lights = [
        np.mean(
            [
                tone.light
                for tone in seconds_during(tones[clip.file], *footage_span(clip))
            ]
        )
        for clip in cut.clips
    ]
    return float(np.average(lights, weights=[clip.length for clip in cut.clips]))


def _light_of_the_video(video: Path) -> Light:
    small = f"fps={SAMPLES_PER_SECOND},scale={SAMPLE_EDGE}:{SAMPLE_EDGE}:flags=area"
    raw = ["-vf", small, "-pix_fmt", "rgb24", "-f", "rawvideo"]
    data = run_tool("ffmpeg", "-i", video, *raw)
    return measure_tone(np.frombuffer(data, np.uint8).reshape(1, -1, 3)).light
