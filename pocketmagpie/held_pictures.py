import json
import re
from bisect import bisect_right
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.scan import Video, read_video
from pocketmagpie.state import Seconds
from pocketmagpie.timing import MAKING_FILTER
from pocketmagpie.tools import run_tool

# With B-frames, a jump into a hold can land on the keyframe after it, because the decoding
# times of up to 16 pictures come early. So the jump goes to well before the hold.
PICTURES_READ_EARLIER = 32
LONGER_THAN_USUAL = 1.5
GAPS_NEARBY = 16
LONGEST_USUAL_GAP_SECONDS = 0.1
# Matroska files state the rate they were set up with, also when pictures are missing.
STATE_AN_EVEN_RATE = {".mkv", ".webm"}
ROUNDING_SECONDS = 0.001


class HeldStart(NamedTuple):
    jump_to: Seconds
    held_since: Seconds
    start: Seconds
    repeat_every: Seconds

    def shown_from_the_start(self, *, repeated: bool) -> str:
        drop = self.held_since - self.jump_to - ROUNDING_SECONDS
        earlier = self.start - self.jump_to
        shown = (
            f"trim=start={max(0.0, drop):.6f},"
            f"setpts='max(0,round(PTS-{earlier:.6f}/TB))',"
        )
        repeat = f"fps={1 / self.repeat_every:.6f}:start_time=0,"
        return shown + repeat if repeated else shown


def can_hold_pictures(name: str, video: Video) -> bool:
    missing_pictures = (video.nominal_fps - video.fps) * video.duration
    states_an_even_rate = Path(name).suffix.lower() in STATE_AN_EVEN_RATE
    return states_an_even_rate or missing_pictures > LONGER_THAN_USUAL


def held_start(original: Path, start: Seconds) -> HeldStart | None:
    if not original.exists():  # ffmpeg says which file is missing.
        return None
    if not _can_hold(original, *_stamp(original)):
        return None
    times = picture_times(original)
    next_one = bisect_right(times, start)
    if not 0 < next_one < len(times):
        return None
    held_since = times[next_one - 1]
    usual_before = _usual_gap(times[max(0, next_one - 1 - GAPS_NEARBY) : next_one])
    usual_after = _usual_gap(times[next_one : next_one + 1 + GAPS_NEARBY])
    # Where the frame rate changes, the slower side's gaps are no holds.
    sides = [usual_before] if next_one > 1 else []
    sides += [usual_after] if next_one + 1 < len(times) else []
    usual = max(sides, default=LONGEST_USUAL_GAP_SECONDS)
    if times[next_one] - held_since <= LONGER_THAN_USUAL * usual:
        return None
    earlier = times[max(0, next_one - 1 - PICTURES_READ_EARLIER)]
    return HeldStart(
        max(0.0, earlier - ROUNDING_SECONDS), held_since, start, usual_after
    )


def _usual_gap(times: list[Seconds]) -> Seconds:
    gaps = sorted(after - before for before, after in pairwise(times))
    return min([*gaps[len(gaps) // 4 :][:1], LONGEST_USUAL_GAP_SECONDS])


def picture_times(original: Path) -> list[Seconds]:
    return _probed_times(original, *_stamp(original))


def _stamp(original: Path) -> tuple[int, int]:
    file = original.stat()
    return file.st_mtime_ns, file.st_size


@cache
def _can_hold(original: Path, _changed: int, _size: int) -> bool:
    video = read_video(original)
    return video is not None and can_hold_pictures(original.name, video)


@cache
def _probed_times(original: Path, _changed: int, _size: int) -> list[Seconds]:
    show = ["-select_streams", "V:0", "-show_entries"]
    show += ["packet=pts_time:format=start_time", "-of", "json"]
    probed = json.loads(run_tool("ffprobe", *show, original, timeout=600))
    file_start = float(probed["format"].get("start_time", 0))
    stated = {float(p["pts_time"]) for p in probed["packets"] if "pts_time" in p}
    return sorted(time - file_start for time in stated)


def with_held_starts(options: list[str], held: list[HeldStart | None]) -> list[str]:
    # Without repeats, minterpolate would turn the held picture slowly into the next one.
    repeated = any(MAKING_FILTER in option for option in options)

    def shown(found: re.Match[str]) -> str:
        start = held[int(found["source"])]
        return found.group() + (
            start.shown_from_the_start(repeated=repeated) if start else ""
        )

    changed = list(options)
    for at, (name, value) in enumerate(pairwise(options), 1):
        if name == "-vf" and held[0]:
            changed[at] = held[0].shown_from_the_start(repeated=repeated) + value
        if name == "-filter_complex":
            changed[at] = re.sub(r"\[(?P<source>\d+):V:0\]", shown, value)
    return changed
