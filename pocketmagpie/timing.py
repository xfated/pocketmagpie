import math
import re
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.keys import Key, joined_smoothly, piece_in_force, value_at
from pocketmagpie.state import Seconds

type Speed = float | list[Key]


class FollowPoint(NamedTuple):
    at: Seconds
    left: float
    top: float


type FollowPath = tuple[FollowPoint, ...]


MEAN_FILTER = "tmix@mean"
PICTURES_IN_MEAN = re.compile(MEAN_FILTER + r"=frames=(\d+)")
ROUNDING_PICTURES = 0.001


class MeanOfPictures(NamedTuple):
    pictures: int
    clip_fps: float
    colour_labels: str
    shot_in: Seconds
    footage: Seconds
    skips_pictures: bool = False

    @property
    def _reach(self) -> Seconds:
        return (self.pictures - 1) / 2 / self.clip_fps

    def lead(self, offset: Seconds) -> Seconds:
        return max(0.0, min(self._reach, self.shot_in + offset))

    def filters(self, offset: Seconds) -> str:
        late = self._reach + self.lead(offset)
        before_the_shot = int(late * self.clip_fps + ROUNDING_PICTURES)
        evenly_spaced = f"fps={self.clip_fps:.6f}:start_time=0,"
        return (
            f"{evenly_spaced if self.skips_pictures else ''}"
            f"tpad=stop={self.pictures - 1}:stop_mode=clone,"
            f"{MEAN_FILTER}=frames={self.pictures},trim=start_frame={before_the_shot},"
            f"setpts='max(0,round(PTS-{late:.9f}/TB))',{self.colour_labels}"
        )


class Playback(NamedTuple):
    speed: Speed
    reverse: bool = False
    freeze: bool = False
    follow: FollowPath = ()
    making_run_up: int = 0
    frames_before_in: int = 0
    between_starts_at: int | None = None
    mean: MeanOfPictures | None = None

    @property
    def makes_pictures(self) -> bool:
        return self.making_run_up > 0 or self.between_starts_at is not None

    @property
    def as_filmed(self) -> "Playback":
        return self._replace(making_run_up=0, between_starts_at=None, mean=None)


class PicturesBetween(NamedTuple):
    video: Path
    source: Path
    start: str
    speed: Speed
    filters: str
    frames: int
    source_size: tuple[int, int]
    size: tuple[int, int]
    full_range: bool = False


# On ten real clips with every second picture taken out, this came as close to the missing
# picture as optical flow from OpenCV did: 24 to 42 dB, against 19 to 35 dB for a mix of
# the two neighbours. It needs pictures on both sides, so the last one is repeated.
# On ten real clips, looking for movement from the picture between (bilat) took 40% less time
# than from both neighbours (bidir), and came closer to the missing picture on nine.
MAKING_FILTER = "minterpolate"
MADE_BETWEEN = (
    MAKING_FILTER
    + "{name}=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bilat:vsbmc=1:scd=none"
)
# The filter's name says how large its pictures are, for the memory they need.
MADE_SIZE = re.compile(MAKING_FILTER + r"@of(\d+)x(\d+)=")
# minterpolate of ffmpeg 8.1 fails on a picture of 5120x3414, because it asks for more
# memory than ffmpeg gives in one piece. 5120x3200 still works.
LARGEST_PICTURE_TO_MAKE = 5120 * 3200
HELD_FOR_THE_LAST = "tpad=stop=3:stop_mode=clone"
PICTURES_OF_RUN_UP = 3
# At normal speed pictures are one frame apart, give or take a tick of the file's clock.
CLOSE_ENOUGH_IN_FRAMES = 0.95

# ffmpeg cuts times off to whole ticks, so a picture that falls exactly between two frames
# can go to either. Played a little later it always goes to the second, and last_moment_shown
# counts with the same delay.
PAST_HALFWAY_SECONDS = 0.0001

SIMPSON_INTERVALS = 32
BISECTIONS = 60


def values(speed: Speed) -> list[float]:
    return [key.value for key in speed] if isinstance(speed, list) else [speed]


def slowest(speed: Speed) -> float:
    return min(values(speed))


def speed_at(speed: Speed, shot_time: Seconds) -> float:
    if isinstance(speed, list):
        return value_at(speed, shot_time)
    return speed


def _area(before: Key, after: Key, first: Seconds, last: Seconds) -> float:
    if after.ease == "hold":
        return before.value * (last - first)
    pair = [before, after]
    if after.ease == "linear":
        return (value_at(pair, first) + value_at(pair, last)) / 2 * (last - first)
    step = (last - first) / SIMPSON_INTERVALS
    heights = [value_at(pair, first + n * step) for n in range(SIMPSON_INTERVALS + 1)]
    odd, even = sum(heights[1:-1:2]), sum(heights[2:-1:2])
    return step / 3 * (heights[0] + heights[-1] + 4 * odd + 2 * even)


def _footage_from_first_key(keys: list[Key], shot_time: Seconds) -> float:
    if shot_time <= keys[0].at:
        return keys[0].value * (shot_time - keys[0].at)
    keys = joined_smoothly(keys)
    total = 0.0
    for before, after in pairwise(keys):
        if shot_time <= before.at:
            break
        total += _area(before, after, before.at, min(after.at, shot_time))
        if shot_time <= after.at:
            return total
    return total + keys[-1].value * (shot_time - keys[-1].at)


def clip_time(speed: Speed, shot_time: Seconds) -> Seconds:
    if isinstance(speed, list):
        return _footage_from_first_key(speed, shot_time) - _footage_from_first_key(
            speed, 0
        )
    return shot_time * speed


def reel_time(speed: Speed, clip_seconds: Seconds) -> Seconds:
    if not isinstance(speed, list):
        return clip_seconds / speed
    if clip_seconds < 0:
        return clip_seconds / speed[0].value
    low, high = 0.0, clip_seconds / slowest(speed)
    for _ in range(BISECTIONS):
        middle = (low + high) / 2
        low, high = (
            (middle, high) if clip_time(speed, middle) < clip_seconds else (low, middle)
        )
    return (low + high) / 2


def shifted(speed: Speed, by: Seconds) -> Speed:
    if not isinstance(speed, list):
        return speed
    return [
        key.model_copy(update={"at": max(0.0, round(key.at + by, 6))}) for key in speed
    ]


def played_at_frame_ends(
    speed: Speed, first: int, frames: int, fps: float, reverse: bool
) -> list[Seconds]:
    if reverse:
        top = first + frames
        last = clip_time(speed, top / fps)
        return [last - clip_time(speed, (top - n) / fps) for n in range(frames + 1)]
    before = clip_time(speed, first / fps)
    return [clip_time(speed, (first + n) / fps) - before for n in range(frames + 1)]


def last_moment_shown(start: Seconds, end: Seconds, fps: float) -> Seconds:
    return (start + end) / 2 - PAST_HALFWAY_SECONDS * fps * (end - start)


def _pieces(
    speed: Speed, first: int, frames: int, fps: float, reverse: bool
) -> list[tuple[Seconds, str]]:
    played = played_at_frame_ends(speed, first, frames, fps, reverse)
    return [
        (start, f"{n / fps:.6f}+(T-{start:.6f})*{1 / fps / (end - start):.9f}")
        for n, (start, end) in enumerate(pairwise(played))
    ]


def seek(
    speed: Speed, first: int, frames: int, fps: float, reverse: bool, footage: Seconds
) -> Seconds:
    if reverse:
        return footage - clip_time(speed, (first + frames) / fps)
    return clip_time(speed, first / fps)


def run_up(playback: Playback, first: int) -> int:
    return max(0, min(first + playback.frames_before_in, playback.making_run_up))


def made_between(fps: float, picture_size: tuple[int, int]) -> str:
    width, height = picture_size
    return MADE_BETWEEN.format(name=f"@of{width}x{height}", fps=fps)


MADE_ON_REEL_FRAMES = re.compile(
    rf"{MAKING_FILTER}(?P<size>@of\d+x\d+)=fps=(?P<fps>\d+)\.0(?P<how>[^,]+)"
    r"(?P<after>,fps=\d+\.0:start_time=0(?:,trim=start_frame=(?P<run_up>\d+))?.*)"
)


class MadeInTurns(NamedTuple):
    makers: list[str]
    joined: str


def made_in_turns(filters: str, frames: int, makers: int) -> MadeInTurns | None:
    found = MADE_ON_REEL_FRAMES.search(filters)
    if not found or makers < 2:
        return None
    before, size, how, after = (
        filters[: found.start()],
        *found.group("size", "how", "after"),
    )
    fps, first = int(found["fps"]), int(found["run_up"] or 0)

    def made_by(maker: int) -> str:
        start, end = (
            max(0, math.ceil((frame - maker) / makers))
            for frame in (first, first + frames)
        )
        # Every maker reads all the pictures, because the movement it finds in one depends
        # on those before. Ticks that a reel frame divides keep the times exact.
        return (
            f"{before}settb=expr=intb/{fps},setpts=PTS-round({maker}/{fps}/TB),"
            f"{MAKING_FILTER}{size}=fps={fps}/{makers}{how},"
            f"trim=start_pts={start}:end_pts={end}"
        )

    # interleave drops the last picture that it gets, so each input repeats its last one.
    inputs = "".join(
        f"[{maker}:v:0]settb=1/{fps},setpts=PTS+{maker},"
        f"tpad=stop=1:stop_mode=clone[{maker}];"
        for maker in range(makers)
    )
    labels = "".join(f"[{maker}]" for maker in range(makers))
    return MadeInTurns(
        [made_by(maker) for maker in range(makers)],
        f"{inputs}{labels}interleave=nb_inputs={makers}{after}[made]",
    )


def times_too_large_to_make(picture_size: tuple[int, int]) -> int:
    return math.ceil(math.sqrt(math.prod(picture_size) / LARGEST_PICTURE_TO_MAKE))


def _made_within_the_limit(fps: float, picture_size: tuple[int, int]) -> str:
    times = times_too_large_to_make(picture_size)
    if times == 1:
        return made_between(fps, picture_size)
    width, height = picture_size
    smaller = width // times // 2 * 2, height // times // 2 * 2
    shrink = f"scale={smaller[0]}:{smaller[1]}:flags=area"
    made = made_between(fps, smaller)
    return f"{shrink},{made},scale={width}:{height}:flags=lanczos"


# minterpolate bends a picture made between two that are far apart, such as an arm close to
# the camera, and passes on unchanged a picture that falls exactly on a frame.
def _snap_filmed_pictures_to_frames(fps: float) -> str:
    due = f"PTS*TB*{fps}"
    gap = f"(PTS-PREV_INPTS)*TB*{fps}"
    one_tick = f"TB*{fps}"
    nearest_to_a_frame = f"lte(abs({due}-round({due})),{gap}/2+{one_tick})"
    # setpts cuts times off to whole ticks, which can put a picture just before its frame.
    on_the_frame = f"round(round({due})/{fps}/TB)"
    snapped = f"lt({gap},{CLOSE_ENOUGH_IN_FRAMES})*{nearest_to_a_frame}"
    return (
        f"setpts='if({snapped},{on_the_frame},PTS)',"
        "select='isnan(prev_selected_pts)+gt(pts,prev_selected_pts)'"
    )


def on_reel_frames(
    retimed: str,
    fps: float,
    *,
    making: bool,
    picture_size: tuple[int, int] | None = None,
) -> str:
    if not making:
        later = f"{retimed}+{PAST_HALFWAY_SECONDS}/TB"
        return f"settb=AVTB,setpts={later},fps={fps}:start_time=0,"
    assert picture_size
    made = _made_within_the_limit(fps, picture_size)
    filmed = _snap_filmed_pictures_to_frames(fps)
    return (
        f"{HELD_FOR_THE_LAST},setpts={retimed},{filmed},{made},fps={fps}:start_time=0,"
    )


def retime(
    speed: Speed, first: int, frames: int, fps: float, reverse: bool = False
) -> str:
    if not isinstance(speed, list):
        return f"PTS/{speed}"
    pieces = _pieces(speed, first, max(1, frames), fps, reverse)
    return f"'({piece_in_force(pieces, 'T')})/TB'"
