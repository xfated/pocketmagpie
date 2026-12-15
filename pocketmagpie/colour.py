"""Colour: how a clip was recorded, and the ffmpeg filters that make it Rec.709."""

from pathlib import Path

from pocketmagpie.scan import File
from pocketmagpie.state import Folder, UserError, folder_settings

HDR = {"arib-std-b67", "smpte2084"}
NORMAL = {"bt709", "smpte170m", "bt470bg", "iec61966-2-1"}
LUTS = {"dlog": "dlog_to_rec709.cube", "dlog2": "dlog2_to_rec709.cube"}
# For files that don't say how they were recorded, or say it wrong.
AS_709 = "pin=709:tin=709:min=709"
AS_HLG = "pin=2020:tin=arib-std-b67:min=2020_ncl:rin=limited"
RGB = "p=709:t=709:m=gbr:r=full"
FROM_709 = f"zscale={AS_709}:{RGB},format=gbrpf32le"


def is_unknown(folder: Folder, file: File) -> bool:
    """Neither the settings nor the file say how the colour was recorded."""
    return _declared(folder, file) == "auto" and _transfer(file) not in HDR | NORMAL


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
