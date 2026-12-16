"""Colour: how a clip was recorded, and the ffmpeg filters that make it Rec.709."""

from collections import defaultdict
from collections.abc import Iterable
from math import log
from pathlib import Path
from statistics import median

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.scan import File
from pocketmagpie.state import Folder, State, UserError, folder_settings

HDR = {"arib-std-b67", "smpte2084"}
NORMAL = {"bt709", "smpte170m", "bt470bg", "iec61966-2-1"}
LUTS = {"dlog": "dlog_to_rec709.cube", "dlog2": "dlog2_to_rec709.cube"}
# For files that don't say how they were recorded, or say it wrong.
AS_709 = "pin=709:tin=709:min=709"
AS_HLG = "pin=2020:tin=arib-std-b67:min=2020_ncl:rin=limited"
RGB = "p=709:t=709:m=gbr:r=full"
FROM_709 = f"zscale={AS_709}:{RGB},format=gbrpf32le"

# The most that matching changes a clip, so that a night stays a night.
MOST_LIGHT = 0.08
MOST_TINT = 0.03
# The most that the power of red or blue may differ from that of green, as a ratio.
# Within it, the two curves are never more than MOST_TINT apart, at any level.
TINT_RATIOS = (0.9217, 1.0849)

# How much to brighten or darken red, green and blue: above 1 is darker.
type Gamma = tuple[float, float, float]


class Tone(State):
    """The light and colour of a picture. From 0 to 1, as a screen shows them."""

    light: float
    black: float  # The darkest and the brightest part.
    white: float
    # How light the nearly grey parts are, if it has some, and how much more red and
    # blue than green they are.
    grey: float | None = None
    red: float | None = None
    blue: float | None = None


def measure_tone(picture: NDArray[np.uint8]) -> Tone:
    """The tone of an RGB picture."""
    rgb = picture.reshape(-1, 3) / 255
    light = rgb @ (0.2126, 0.7152, 0.0722)
    # White balance shows in grey parts. Elsewhere, blue can just be the sea.
    grey = rgb[(np.ptp(rgb, axis=1) < 0.12) & (light > 0.15) & (light < 0.9)]
    values = {
        "light": light.mean(),
        "black": np.percentile(light, 1),
        "white": np.percentile(light, 99),
    }
    if len(grey) > len(rgb) / 20:
        values["grey"] = np.median(grey[:, 1])
        values["red"] = np.median(grey[:, 0] - grey[:, 1])
        values["blue"] = np.median(grey[:, 2] - grey[:, 1])
    return Tone(**{name: round(float(value), 3) for name, value in values.items()})


def middle(tones: Iterable[Tone]) -> Tone | None:
    """The median of each part."""
    all_ = [tone.model_dump() for tone in tones]
    if not all_:
        return None
    parts = {name: [t[name] for t in all_ if t[name] is not None] for name in all_[0]}
    return Tone(**{name: median(found) for name, found in parts.items() if found})


def match(mine: Tone, goal: Tone, strength: float) -> Gamma | None:
    """What brings this tone closer to the goal. A strength of 1 goes all the way, but
    never further than the limits."""

    def step(wanted: float | None, now: float | None, most: float) -> float:
        if wanted is None or now is None:
            return 0
        return max(-most, min(most, strength * (wanted - now)))

    # Curves can't move black and white, so stay away from them.
    light = max(0.1, min(0.9, mine.light))
    new = max(0.1, min(0.9, light + step(goal.light, light, MOST_LIGHT)))
    power = log(new) / log(light)
    tints = (
        step(goal.red, mine.red, MOST_TINT),
        0,
        step(goal.blue, mine.blue, MOST_TINT),
    )
    # A tint is as large as it was measured where the greys are, up to the limit.
    grey = max(0.1, min(0.9, (mine.grey or light) ** power))
    low, high = TINT_RATIOS
    red, green, blue = (
        round(power * max(low, min(high, log(grey + tint) / log(grey))), 3)
        for tint in tints
    )
    return None if red == green == blue == 1 else (red, green, blue)


def curves(gamma: Gamma) -> str:
    """Filters that apply it. Black and white stay as they are."""
    levels = (0, 0.25, 0.5, 0.75, 1)
    parts = (
        f"{name}='{' '.join(f'{level}/{level**power:.4f}' for level in levels)}'"
        for name, power in zip("rgb", gamma, strict=True)
    )
    return f"format=gbrp16le,curves={':'.join(parts)},"


def warnings(
    folder: Folder, files: Iterable[File], tones: dict[str, list[Tone]]
) -> list[str]:
    """Clips whose profile doesn't fit what the file says, or how its proxy looks."""
    found = defaultdict(list)
    for file in files:
        profile, transfer = _declared(folder, file), _transfer(file)
        problem = None
        if profile == "auto" and transfer not in HDR | NORMAL:
            problem = (
                "doesn't say how its colour was recorded, so it is treated as normal"
            )
        elif profile not in ("auto", "hdr") and transfer in HDR:
            problem = f"says that it is HDR, but its camera is set to {profile}"
        elif profile == "hdr" and transfer in NORMAL:
            problem = "says that its colour is normal, but its camera is set to hdr"
        if problem:
            found[f"the file {problem}", camera(file)].append(file.clip)
        tone = middle(tones.get(file.id, []))
        if tone and profile not in LUTS and _is_flat(tone):
            flat = "there is so little contrast that it may be log"
            found[flat, camera(file)].append(file.clip)
    return [
        f"{', '.join(map(str, names))}: {problem}. To correct it: pmag set-folder "
        f"colour_profiles.{name}=<profile>, which is normal, hdr, dlog or dlog2"
        for (problem, name), names in found.items()
    ]


def _is_flat(tone: Tone) -> bool:
    """It never gets near black and has little contrast, like log."""
    return tone.black >= 0.09 and tone.white - tone.black <= 0.55


def to_rgb(folder: Folder, file: File) -> str:
    """Filters that turn the picture into Rec.709 RGB in 32-bit float."""
    profile, transfer = _declared(folder, file), _transfer(file)
    if profile == "hdr" or (profile == "auto" and transfer in HDR):
        source = "" if transfer in HDR else f"{AS_HLG}:"
        return (
            f"zscale={source}t=linear:npl=203:p=709,format=gbrpf32le,"
            f"tonemap=hable:desat=0,zscale={RGB}"
        )
    lut = _dji_lut(profile)
    if lut:
        limited = f"zscale={AS_709}:rin=limited:{RGB}"
        return f"{limited},format=gbrpf32le,lut3d={quote(lut)}"
    source = "" if transfer in NORMAL else f"{AS_709}:"
    return f"zscale={source}{RGB},format=gbrpf32le"


def camera(file: File) -> str:
    """The name of its camera in the settings."""
    return file.camera or "unknown"


def check_lut(folder: Folder, file: File) -> None:
    lut = _dji_lut(_declared(folder, file))
    if lut and not lut.exists():
        fix = "uv run python -m scripts.fetch_luts"
        raise UserError(f"DJI's conversion LUT {lut.name} is missing. Fix: {fix}")


def quote(path: Path) -> str:
    """Escape a path twice: for the filter's options, and for the list of filters."""
    text = str(path)
    for special in ("\\':", "\\'[],;"):
        text = "".join(f"\\{c}" if c in special else c for c in text)
    return text


def _transfer(file: File) -> str | None:
    """The transfer function, if the file states all of its colour facts."""
    facts = file.video
    return facts.transfer if facts and facts.primaries and facts.matrix else None


def _declared(folder: Folder, file: File) -> str:
    return folder_settings(folder).colour_profiles.get(camera(file), "auto")


def _dji_lut(profile: str) -> Path | None:
    name = LUTS.get(profile)
    return Path.home() / ".pocketmagpie/luts/dji" / name if name else None
