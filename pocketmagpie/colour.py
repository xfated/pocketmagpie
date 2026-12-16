"""Colour: how a clip was recorded, and the ffmpeg filters that make it Rec.709."""

import re
import tempfile
from collections import defaultdict
from collections.abc import Iterable
from math import log
from pathlib import Path
from statistics import median
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.scan import File
from pocketmagpie.state import (
    NAME_PATTERN,
    Folder,
    State,
    UserError,
    folder_settings,
    refuse_links,
    replace_file,
)
from pocketmagpie.tools import ToolError, run_tool

HDR = {"arib-std-b67", "smpte2084"}
NORMAL = {"bt709", "smpte170m", "bt470bg", "iec61966-2-1"}
LUTS = {"dlog": "dlog_to_rec709.cube", "dlog2": "dlog2_to_rec709.cube"}
PLAIN = ("auto", "normal", "hdr")
BUILT_IN_LOOKS = Path(__file__).parents[1] / "luts/looks"
MOST_LUT_BYTES = 50 * 1024 * 1024
type Kind = Literal["look", "conversion"]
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
TINT_RATIOS = (0.922, 1.084)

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
        if tone and profile in PLAIN and _is_flat(tone):
            flat = "there is so little contrast that it may be log"
            found[flat, camera(file)].append(file.clip)
    return [
        f"{', '.join(map(str, names))}: {problem}. To correct it: pmag set-folder "
        f"colour_profiles.{name}=<profile>, which is normal, hdr, dlog, dlog2 or "
        "the name of an own conversion (pmag luts)"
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
    lut = _conversion(profile)
    if lut:
        limited = f"zscale={AS_709}:rin=limited:{RGB}"
        return f"{limited},format=gbrpf32le,lut3d={quote(lut)}"
    source = "" if transfer in NORMAL else f"{AS_709}:"
    return f"zscale={source}{RGB},format=gbrpf32le"


def camera(file: File) -> str:
    """The name of its camera in the settings."""
    return file.camera or "unknown"


def check_lut(folder: Folder, file: File) -> None:
    profile = _declared(folder, file)
    lut = _conversion(profile)
    if lut and not lut.exists():
        if profile in LUTS:
            fix = "uv run python -m scripts.fetch_luts"
            raise UserError(f"DJI's conversion LUT {lut.name} is missing. Fix: {fix}")
        if profile in _all_looks():
            raise UserError(
                f"{profile} is a look, not a conversion. Fix: pmag set-folder "
                f"colour_profiles.{camera(file)}=<a conversion>, or add the "
                f"conversion under another name: pmag luts add <file.cube> "
                "--kind conversion --name <name>"
            )
        fix = f"pmag luts add <file.cube> --kind conversion --name {profile}"
        raise UserError(f"The own conversion {profile} is missing. Fix: {fix}")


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


def _conversion(profile: str) -> Path | None:
    """The LUT that turns a camera's log into Rec.709, if the profile has one."""
    if profile in LUTS:
        return _dji(LUTS[profile])
    if profile in PLAIN or not re.fullmatch(NAME_PATTERN, profile):
        return None
    return _own(profile, "conversion")


def _dji(file: str) -> Path:
    return Path.home() / ".pocketmagpie/luts/dji" / file


def _own(name: str, kind: Kind) -> Path:
    return Path.home() / f".pocketmagpie/luts/{kind}s/{name}.cube"


def _built_in_looks() -> list[str]:
    return sorted(path.stem for path in BUILT_IN_LOOKS.glob("*.cube"))


def look_path(name: str) -> Path:
    """The file of a look, which is built in or one of your own."""
    if re.fullmatch(NAME_PATTERN, name):
        for path in (BUILT_IN_LOOKS / f"{name}.cube", _own(name, "look")):
            if path.exists():
                return path
    raise UserError(
        f"There is no look called {name}. Fix: choose from {', '.join(_all_looks())}"
        ", or pmag luts add <file.cube> --kind look"
    )


def _all_looks() -> list[str]:
    return [row["name"] for row in list_luts() if row["kind"] == "look"]


def _tilde(path: Path) -> str:
    return f"~/{path.relative_to(Path.home())}"


def list_luts() -> list[dict[str, Any]]:
    """Every LUT that can be used: its kind, its name, and where it comes from."""
    rows: list[dict[str, Any]] = [
        {"kind": "look", "name": name, "origin": "built in", "file": None}
        for name in _built_in_looks()
    ]
    for kind in ("look", "conversion"):
        folder = _own("*", kind).parent
        rows += [
            {"kind": kind, "name": path.stem, "origin": "own", "file": _tilde(path)}
            for path in sorted(folder.glob("*.cube"))
        ]
    rows += [
        {
            "kind": "conversion",
            "name": name,
            "origin": "DJI",
            "file": _tilde(_dji(file)),
        }
        for name, file in LUTS.items()
    ]
    return rows


def add_lut(source: Path, kind: Kind, name: str | None) -> Path:
    """Check a `.cube` file and copy it in, under a name that is never used again."""
    name = name or re.sub(r"[^a-z0-9_]", "_", source.stem.lower())
    if source.suffix.lower() != ".cube":
        raise UserError(f"{source.name} is not a .cube file. Fix: export it as .cube")
    if not source.is_file():
        raise UserError(
            f"{source.name} is not a file. Fix: give the path of a .cube file"
        )
    if source.stat().st_size > MOST_LUT_BYTES:
        raise UserError(f"{source.name} is too large (over 50 MB) for a LUT")
    if not re.fullmatch(NAME_PATTERN, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with 1 to 40 letters, "
            "digits or _, starting with a letter"
        )
    taken = {*PLAIN, *LUTS, *(row["name"] for row in list_luts())}
    if name in taken:
        raise UserError(f"The name {name} is already used. Fix: choose another --name")
    content = source.read_bytes()
    text = content.decode("ascii", "replace")
    if not re.search(r"^\s*LUT_3D_SIZE\s+\d+", text, re.MULTILINE):
        what = (
            "is a 1D LUT; PocketMagpie needs a 3D one"
            if "LUT_1D_SIZE" in text
            else ("has no LUT_3D_SIZE line, so it is not a 3D .cube file")
        )
        raise UserError(f"{source.name} {what}")
    with tempfile.TemporaryDirectory() as made:
        copy = Path(made, "lut.cube")
        copy.write_bytes(content)
        try:
            run_tool(
                "ffmpeg",
                "-filter_complex",
                f"color=size=16x16:rate=1:duration=1,lut3d={quote(copy)}",
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
            )
        except ToolError as error:
            raise UserError(f"ffmpeg can't use {source.name}: {error}") from None
    target = _own(name, kind)
    refuse_links(target)
    replace_file(target, content)
    return target
