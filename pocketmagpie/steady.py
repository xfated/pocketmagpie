import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import Discriminator, Field, Tag

from pocketmagpie import colour, timing
from pocketmagpie.state import Seconds, State, UserError, fingerprint, refuse_links
from pocketmagpie.timing import Speed
from pocketmagpie.tools import ffmpeg_filters

SMOOTHED, HELD = "smoothed", "held"

type Edges = Literal["zoom", "follow", "black"]

DETECT_FILTER = "vidstabdetect"
TRANSFORM_FILTER = "vidstabtransform"
# vidstab's default search took over 60 times real time on 4K iPhone footage on an M1.
# These two together were 14 times faster and left the same shake at 4K, but 4 to 7 times
# more at 1280 and below, on synthetic shaking.
FAST_SEARCH = ":accuracy=9:stepsize=32"
THOROUGH_SEARCH = ""
FULL_HD_LONG_EDGE = 1920
OPTIMAL_ZOOM: dict[Edges, int] = {"black": 0, "zoom": 1, "follow": 2}
# vidstabtransform and vidstabdetect work only on 8-bit pictures. In a final, ffmpeg would
# turn a 10-bit original into 8 bits before the tone mapping, and that bands the sky.
EIGHT_BIT_709 = "zscale=m=709:r=full,format=yuv444p"


class Steady(State):
    smoothing: Seconds = Field(
        ge=0.1,
        le=5,
        strict=True,
        description="Seconds of the shot, as it plays in the reel, over which the "
        "camera's path is smoothed. More removes slower sway but follows the "
        "camera less.",
    )
    edges: Edges = Field(
        description="What shows where the picture was moved: zoom enlarges the whole "
        "shot a fixed amount, follow enlarges it only as much as each moment needs, "
        "black leaves black edges.",
    )


class Held(State):
    hold: Seconds = Field(
        ge=0,
        strict=True,
        description="A moment of the clip, in seconds of the clip. Every picture of the "
        "shot is lined up with it, as if the camera had stood still there.",
    )
    enlarge: float = Field(
        default=1.0,
        ge=1,
        le=1.5,
        strict=True,
        description="Enlarges the held picture, 1 to 1.5, to hide the black edges where "
        "the camera had moved away. Give every part that is held together the same.",
    )


def _steady_or_held(value: Any) -> str:
    held = isinstance(value, Held) or (isinstance(value, dict) and "hold" in value)
    return HELD if held else SMOOTHED


type Steadying = Annotated[
    Annotated[Steady, Tag(SMOOTHED)] | Annotated[Held, Tag(HELD)],
    Discriminator(_steady_or_held),
]


class HeldPicture(NamedTuple):
    start: str
    size: tuple[int, int]
    enlarge: float


class Reading(NamedTuple):
    first: int
    last: int

    @property
    def frames(self) -> int:
        return self.last - self.first


@dataclass(frozen=True)
class Stabilising:
    steady: Steadying
    reading: Reading
    trace: Path
    speed: Speed
    fps: float
    search: str
    picture_size: tuple[int, int]
    making: bool = False
    held: HeldPicture | None = None
    made_once: timing.PicturesBetween | None = None
    mean_filters: str = ""

    @property
    def retime(self) -> str:
        return timing.retime(
            self.speed, self.reading.first, self.reading.frames, self.fps
        )

    @property
    def span(self) -> tuple[int, int]:
        return self.reading.first, self.reading.frames

    @property
    def measuring_timeout(self) -> Seconds:
        footage = timing.clip_time(self.speed, self.reading.frames / self.fps)
        return 60 + 60 * footage

    def timed(self) -> str:
        if self.made_once:
            return timing.on_reel_frames("PTS", self.fps, making=False)
        return timing.on_reel_frames(
            self.retime, self.fps, making=self.making, picture_size=self.picture_size
        )

    def transform(self) -> str:
        return transform_filter(self.steady, self.fps, self.trace)

    def measuring_filters(self, result: Path) -> str:
        return (
            f"{self.mean_filters}{self.timed()}"
            f"{DETECT_FILTER}=result={colour.quote(result)}{self.search}"
        )


def check_ready() -> None:
    filters = ffmpeg_filters()
    missing = [
        name for name in (DETECT_FILTER, TRANSFORM_FILTER) if f" {name} " not in filters
    ]
    if missing:
        raise UserError(
            f"This ffmpeg has no {' or '.join(missing)} filter (vidstab), so a shot "
            "can't be steadied. Fix: brew install ffmpeg-full, or run: just setup"
        )


def search_options(long_edge: int) -> str:
    return FAST_SEARCH if long_edge > FULL_HD_LONG_EDGE else THOROUGH_SEARCH


def smoothing_frames(smoothing: Seconds, fps: float) -> int:
    return max(1, round(smoothing * fps / 2))


def transform_filter(steady: Steadying, fps: float, trace: Path) -> str:
    if isinstance(steady, Held):
        how = "tripod=1:optzoom=0"
    else:
        smoothing = smoothing_frames(steady.smoothing, fps)
        how = f"smoothing={smoothing}:optzoom={OPTIMAL_ZOOM[steady.edges]}"
    return (
        f"{TRANSFORM_FILTER}=input={colour.quote(trace)}:{how}"
        ":crop=black:interpol=bicubic"
    )


def trace_path(
    cache: Path,
    content: str,
    start: str,
    reading: Reading,
    speed: Speed,
    fps: float,
    search: str,
    making: bool = False,
    held: HeldPicture | None = None,
    picture_size: tuple[int, int] | None = None,
    mean_filters: str = "",
) -> Path:
    retime = timing.retime(speed, reading.first, reading.frames, fps)
    timed = mean_filters + timing.on_reel_frames(
        retime, fps, making=making, picture_size=picture_size
    )
    how = [*held] if held else [search]
    made = fingerprint([content, start, reading.frames, timed, fps, *how])
    return cache / "steady" / f"{made.removeprefix('b2:')[:24]}.trf"


@contextmanager
def writing(trace: Path) -> Iterator[Path]:
    refuse_links(trace)
    trace.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=trace.parent) as work:
        result = Path(work, trace.name)
        yield result
        result.replace(trace)
