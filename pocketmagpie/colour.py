import hashlib
import re
import tempfile
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from math import log
from pathlib import Path
from statistics import median
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.scan import File
from pocketmagpie.state import (
    NAME_PATTERN,
    Folder,
    FolderSettings,
    State,
    UserError,
    folder_settings,
    refuse_claude_import,
    refuse_links,
    replace_file,
    tilde,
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
SAME_LEVELS_IN_RGB = "zscale=min=gbr:m=gbr:rin=full:r=full:d=none"
WARMTH_STOPS = 0.4
TINT_STOPS = 0.3
FROM_709 = f"zscale={AS_709}:{RGB},format=gbrpf32le"
# On processors without AVX-512, ffmpeg 8.0.1's `zscale` empties the frame store that a `movie`
# right before it still decodes into: 13 of 72 runs with ten films drew wrong colours, crashed
# or hung. With `null` between them, 0 of 144.
MOVIE_FROM_709 = f"null,{FROM_709}"

MOST_LIGHT = 0.08
MOST_TINT = 0.03
# The most that the power of red or blue may differ from that of green, as a ratio.
# Within it, the two curves are never more than MOST_TINT apart, at any level.
TINT_RATIOS = (0.922, 1.084)

type Gamma = tuple[float, float, float]

LUMA = np.array((0.2126, 0.7152, 0.0722))
DISPLAY_GAMMA = 2.2
CONTRAST_PIVOT = 0.45
# Measured: with 33 points, 99% of colours are within about 1 level of the function. At
# extremes, very saturated colours are up to 36 off, in drafts and finals alike. 65 points
# halved that but took 3 s on a busy Mac.
GRADE_LUT_POINTS = 33
# Tried with a hiker cut out and laid over fog, water, a balloon and daylight: a matched
# saturation made the colours of the clothes garish, so it stays out.
# In a scene near black, one level of 255 in one channel asked for the strongest colour.
CAST_FADES_BELOW = 0.04
TONE_LIMITS = {"exposure": 2.0, "contrast": 1.0}
STRENGTH_PENALTY = 0.001
MATCHED_PIXELS = 4000
FINEST_STEP = 1 / 32
GRADE_MATHS_VERSION = (
    1  # Raise it when grade() changes, so that old .cube files go unused.
)


class Tone(State):
    light: float
    black: float
    white: float
    grey: float | None = None
    red: float | None = None
    blue: float | None = None


class Grade(State):
    exposure: float = Field(
        default=0.0, ge=-2, le=2, description="1 doubles the light of dark parts."
    )
    contrast: float = Field(default=0.0, ge=-1, le=1)
    highlights: float = Field(default=0.0, ge=-1, le=1)
    shadows: float = Field(default=0.0, ge=-1, le=1)
    warmth: float = Field(
        default=0.0, ge=-1, le=1, description="White balance: above 0 is warmer."
    )
    tint: float = Field(
        default=0.0, ge=-1, le=1, description="Above 0 is more magenta."
    )
    saturation: float = Field(
        default=0.0, ge=-1, le=1, description="-1 is black and white."
    )

    @property
    def is_neutral(self) -> bool:
        return self == Grade()


class Balance(State):
    warmth: float
    tint: float
    reaches: bool


def _balanced_light(x: NDArray[Any], by: Grade) -> NDArray[Any]:
    warmth = WARMTH_STOPS * by.warmth
    balance = 2 ** np.array((warmth, -TINT_STOPS * by.tint, -warmth))
    balance /= LUMA @ balance
    keep_white = np.clip((x.min(axis=-1, keepdims=True) - 0.9) / 0.1, 0, 1)
    return np.minimum(1, x**DISPLAY_GAMMA * (balance + (1 - balance) * keep_white))


def neutralising_balance(grey: NDArray[Any]) -> Balance:
    warmth, tint = _neutralising(grey)
    return Balance(
        warmth=round(max(-1.0, min(1.0, warmth)), 3),
        tint=round(max(-1.0, min(1.0, tint)), 3),
        reaches=max(abs(warmth), abs(tint)) <= 1,
    )


def _neutralising(grey: NDArray[Any]) -> tuple[float, float]:
    red, green, blue = np.maximum(grey, 1e-3) ** DISPLAY_GAMMA
    warmth = float(np.log2(blue / red)) / (2 * WARMTH_STOPS)
    tint = -float(np.log2(np.sqrt(red * blue) / green)) / TINT_STOPS
    return warmth, tint


def matching_grade(
    pictures: Sequence[NDArray[Any]], goals: Sequence[NDArray[Any]]
) -> Grade:
    mine, goal = _sample(pictures), _sample(goals)
    cast, wanted_cast = (
        _neutralising(each.mean(axis=0) + CAST_FADES_BELOW) for each in (mine, goal)
    )
    warmth, tint = np.clip(np.subtract(cast, wanted_cast), -1, 1).round(3).tolist()
    return _lit_as(goal, mine, Grade(warmth=warmth, tint=tint))


def _lit_as(goal: NDArray[Any], mine: NDArray[Any], best: Grade) -> Grade:
    wanted = _tone_levels(goal)

    def distance(by: Grade) -> float:
        off = _tone_levels(grade(mine, by)) - wanted
        strength = by.exposure**2 + by.contrast**2
        return float((off**2).sum() + STRENGTH_PENALTY * strength)

    step = 0.5
    while step >= FINEST_STEP:
        tried = [
            best.model_copy(update={name: max(-most, min(most, value))})
            for name, most in TONE_LIMITS.items()
            for value in (getattr(best, name) - step, getattr(best, name) + step)
        ]
        nearest = min([best, *tried], key=distance)
        if nearest == best:
            step /= 2
        best = nearest
    return best


def _sample(pictures: Sequence[NDArray[Any]]) -> NDArray[Any]:
    pixels = np.concatenate([picture.reshape(-1, 3) for picture in pictures])
    chosen = np.random.default_rng(0).integers(0, len(pixels), MATCHED_PIXELS)
    return np.asarray(pixels[chosen])


def _tone_levels(pixels: NDArray[Any]) -> NDArray[Any]:
    return np.asarray(np.percentile(pixels @ LUMA, (5, 25, 50, 75, 95)))


def _exposed_picture(light: NDArray[Any], stops: float) -> NDArray[Any]:
    gain = 2**stops
    lit = np.clip(gain * light / (1 + (gain - 1) * light), 0, 1)
    return lit ** (1 / DISPLAY_GAMMA)


def _contrasted(x: NDArray[Any], by: float) -> NDArray[Any]:
    if by < 0:
        return CONTRAST_PIVOT + (x - CONTRAST_PIVOT) * (1 + by / 2)
    power = 2**by
    return np.where(
        x < CONTRAST_PIVOT,
        CONTRAST_PIVOT * (x / CONTRAST_PIVOT) ** power,
        1 - (1 - CONTRAST_PIVOT) * ((1 - x) / (1 - CONTRAST_PIVOT)) ** power,
    )


def _toned(x: NDArray[Any], by: Grade) -> NDArray[Any]:
    return np.asarray(
        x + 0.948 * (by.shadows * x * (1 - x) ** 3 + by.highlights * x**3 * (1 - x))
    )


def _saturated(x: NDArray[Any], by: float) -> NDArray[Any]:
    grey = (x @ LUMA)[..., None]
    return np.asarray(grey + (x - grey) * (1 + by))


def grade(rgb: NDArray[Any], by: Grade) -> NDArray[Any]:
    x = _exposed_picture(_balanced_light(np.clip(rgb, 0, 1), by), by.exposure)
    x = _toned(_contrasted(x, by.contrast), by)
    return np.asarray(np.clip(_saturated(x, by.saturation), 0, 1))


def grade_filter(cache: Path, clip: Grade, reel: Grade) -> str:
    if clip.is_neutral and reel.is_neutral:
        return ""
    wanted = f"{GRADE_MATHS_VERSION} {GRADE_LUT_POINTS} {clip.model_dump_json()}"
    wanted += reel.model_dump_json()
    name = hashlib.blake2b(wanted.encode(), digest_size=12).hexdigest()
    path = cube_file(
        cache / f"{name}.cube", lambda grid: grade(grade(grid, clip), reel)
    )
    return f"format=gbrp16le,{lut_filter(path)},"


def cube_file(path: Path, coloured: Callable[[NDArray[Any]], NDArray[Any]]) -> Path:
    if not path.exists():
        axis = np.linspace(0, 1, GRADE_LUT_POINTS)
        blue, green, red = np.meshgrid(axis, axis, axis, indexing="ij")
        grid = np.stack([red, green, blue], axis=-1).reshape(-1, 3)
        text = f"LUT_3D_SIZE {GRADE_LUT_POINTS}\n"
        text += "".join(f"{r:.6f} {g:.6f} {b:.6f}\n" for r, g, b in coloured(grid))
        refuse_links(path)
        replace_file(path, text.encode())
    return path


def measure_tone(picture: NDArray[np.uint8]) -> Tone:
    rgb = picture.reshape(-1, 3) / 255
    light = rgb @ LUMA
    grey = near_greys(rgb)
    values = {
        "light": light.mean(),
        "black": np.percentile(light, 1),
        "white": np.percentile(light, 99),
    }
    if grey is not None:
        values["grey"] = np.median(grey[:, 1])
        values["red"] = np.median(grey[:, 0] - grey[:, 1])
        values["blue"] = np.median(grey[:, 2] - grey[:, 1])
    return Tone(**{name: round(float(value), 3) for name, value in values.items()})


def near_greys(rgb: NDArray[Any]) -> NDArray[Any] | None:
    light = rgb @ LUMA
    grey = rgb[(np.ptp(rgb, axis=1) < 0.12) & (light > 0.15) & (light < 0.9)]
    return grey if len(grey) > len(rgb) / 20 else None


def middle(tones: Iterable[Tone]) -> Tone | None:
    all_ = [tone.model_dump() for tone in tones]
    if not all_:
        return None
    parts = {name: [t[name] for t in all_ if t[name] is not None] for name in all_[0]}
    return Tone(**{name: median(found) for name, found in parts.items() if found})


def match(mine: Tone, goal: Tone, strength: float) -> Gamma | None:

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
    grey = max(0.1, min(0.9, (mine.grey or light) ** power))
    low, high = TINT_RATIOS
    red, green, blue = (
        round(power * max(low, min(high, log(grey + tint) / log(grey))), 3)
        for tint in tints
    )
    return None if red == green == blue == 1 else (red, green, blue)


def curves(gamma: Gamma) -> str:
    levels = (0, 0.25, 0.5, 0.75, 1)
    parts = (
        f"{name}='{' '.join(f'{level}/{level**power:.4f}' for level in levels)}'"
        for name, power in zip("rgb", gamma, strict=True)
    )
    return f"format=gbrp16le,curves={':'.join(parts)},"


def warnings(
    folder: Folder, files: Iterable[File], tones: dict[str, list[Tone]]
) -> list[str]:
    found = defaultdict(list)
    for file in files:
        if file.kind == "photo" or file.is_gif:
            continue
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
    return tone.black >= 0.09 and tone.white - tone.black <= 0.55


def is_hdr(folder: Folder, file: File, settings: FolderSettings | None = None) -> bool:
    profile = _declared(folder, file, settings)
    return profile == "hdr" or (profile == "auto" and _transfer(file) in HDR)


def to_rgb(folder: Folder, file: File, settings: FolderSettings | None = None) -> str:
    settings = settings or folder_settings(folder)
    profile, transfer = _declared(folder, file, settings), _transfer(file)
    if is_hdr(folder, file, settings):
        source = "" if transfer in HDR else f"{AS_HLG}:"
        return (
            f"zscale={source}t=linear:npl=203:p=709,format=gbrpf32le,"
            f"tonemap=hable:desat=0,zscale={RGB}"
        )
    lut = _conversion(profile)
    if lut:
        limited = f"zscale={AS_709}:rin=limited:{RGB}"
        return f"{limited},format=gbrpf32le,{lut_filter(lut)}"
    source = "" if transfer in NORMAL else f"{AS_709}:"
    return f"zscale={source}{RGB},format=gbrpf32le"


def camera(file: File) -> str:
    return file.camera or "unknown"


def check_lut(folder: Folder, file: File) -> None:
    if file.kind == "photo":
        return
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


def lut_filter(path: Path) -> str:
    return f"lut3d={_option(path, 'file')}"


def movie_filter(path: Path) -> str:
    return f"movie={_option(path, 'filename')}"


# On 4 processors, a shot with ten held pictures drew 2 to 22% quicker with one thread each.
def picture_filter(path: Path) -> str:
    return f"{movie_filter(path)}:dec_threads=1"


def _option(path: Path, name: str) -> str:
    if re.search(r"[=:,;\[\]'\\\s%]", str(path)):
        return f"{name}={quote(path)}"
    return quote(path)


def quote(path: Path) -> str:
    """Escape a path twice: for the filter's options, and for the list of filters."""
    text = str(path)
    for special in ("\\':", "\\'[],;"):
        text = "".join(f"\\{c}" if c in special else c for c in text)
    return text


def _transfer(file: File) -> str | None:
    facts = file.video
    return facts.transfer if facts and facts.primaries and facts.matrix else None


def _declared(
    folder: Folder, file: File, settings: FolderSettings | None = None
) -> str:
    if file.is_gif:
        return "auto"
    settings = settings or folder_settings(folder)
    return settings.colour_profiles.get(camera(file), "auto")


def _conversion(profile: str) -> Path | None:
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


def list_luts() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = [
        {"kind": "look", "name": name, "origin": "built in", "file": None}
        for name in _built_in_looks()
    ]
    for kind in ("look", "conversion"):
        folder = _own("*", kind).parent
        rows += [
            {"kind": kind, "name": path.stem, "origin": "own", "file": tilde(path)}
            for path in sorted(folder.glob("*.cube"))
        ]
    rows += [
        {
            "kind": "conversion",
            "name": name,
            "origin": "DJI",
            "file": tilde(_dji(file)),
        }
        for name, file in LUTS.items()
    ]
    return rows


def add_lut(source: Path, kind: Kind, name: str | None) -> Path:
    refuse_claude_import("luts", " --kind <kind>")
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
                f"color=size=16x16:rate=1:duration=1,{lut_filter(copy)}",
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
