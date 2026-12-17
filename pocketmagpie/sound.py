import json
import re
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import Field

from pocketmagpie.state import (
    AUDIO,
    Seconds,
    State,
    UserError,
    file_hash,
    refuse_links,
    replace_file,
)
from pocketmagpie.tools import ToolError, run_tool

Decibels = float

SOUND_NAME = r"^[a-z0-9_]{1,40}$"
MOST_SOUND_BYTES = 500 * 1024 * 1024
LOUDEST_DECIBELS = 24
QUIETEST_DECIBELS = -100
LONGEST_SECONDS = 3600


class Placed(State):
    sound: str = Field(pattern=SOUND_NAME)
    at: Seconds = Field(ge=0)
    volume: Decibels = Field(default=0, ge=QUIETEST_DECIBELS, le=LOUDEST_DECIBELS)
    fade_in: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    fade_out: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    length: Seconds | None = Field(default=None, gt=0, le=LONGEST_SECONDS)


class Voices(NamedTuple):
    inputs: list[str | Path]
    chains: list[str]
    sources: list[str]

    def output(self, first: int) -> str:
        return "[out]" if self.chains else f"{first}:a:0"

    def filters(self, song: str, tail: str, first: int) -> list[str]:
        """The arguments that make the audio of the reel. `first` is the number of the
        input with the song."""
        if not self.chains:
            return ["-af", f"{song},{tail}" if tail else song]
        stereo = "aformat=channel_layouts=stereo"
        lines = [f"[{first}:a]{song},{stereo}[song]"]
        names = ["[song]"]
        for number, chain in enumerate(self.chains, first + 1):
            lines.append(f"[{number}:a]{chain},{stereo}[v{number}]")
            names.append(f"[v{number}]")
        mix = (
            f"amix=inputs={len(names)}:duration=first:normalize=0:dropout_transition=0"
        )
        lines.append(f"{''.join(names)}{mix}{',' + tail if tail else ''}[out]")
        return ["-filter_complex", ";".join(lines)]


NO_VOICES = Voices([], [], [])


def sounds_folder() -> Path:
    return Path.home() / ".pocketmagpie/sounds"


def sound_path(name: str) -> Path | None:
    if not re.fullmatch(SOUND_NAME, name):
        return None
    return next(iter(sorted(sounds_folder().glob(f"{name}.*"))), None)


def sound_names() -> list[str]:
    return sorted({path.stem for path in sounds_folder().glob("*.*")})


def check_sound(name: str) -> Path:
    found = sound_path(name)
    if found is None:
        raise UserError(
            f"There is no sound called {name}. Fix: choose from "
            f"{', '.join(sound_names()) or 'none yet'}, or pmag sounds add <file>"
        )
    return found


def read_sound(path: Path) -> Seconds:
    """The length of a file that holds sound."""
    try:
        text = run_tool(
            "ffprobe",
            "-show_entries",
            "stream=codec_type:format=duration",
            "-of",
            "json",
            path,
        )
        found = json.loads(text)
        kinds = [stream["codec_type"] for stream in found["streams"]]
        length = float(found["format"]["duration"])
    except (ToolError, KeyError, ValueError):
        raise UserError(f"{path.name} can't be read as sound") from None
    if "audio" not in kinds:
        raise UserError(f"{path.name} has no sound in it")
    return length


def has_sound(path: Path) -> bool:
    found = run_tool(
        "ffprobe", "-select_streams", "a", "-show_entries", "stream=index", path
    )
    return b"index" in found


def list_sounds() -> list[dict[str, Any]]:
    rows = []
    for name in sound_names():
        path = sound_path(name)
        assert path
        shown = f"~/{path.relative_to(Path.home())}"
        try:
            length = round(read_sound(path), 3)
        except UserError:
            continue
        rows.append({"name": name, "file": shown, "length": length})
    return rows


def add_sound(source: Path, name: str | None) -> Path:
    name = name or re.sub(r"[^a-z0-9_]", "_", source.stem.lower())[:40]
    if not source.is_file():
        raise UserError(f"{source.name} is not a file. Fix: give the path of a sound")
    suffix = source.suffix.lower()
    if suffix not in AUDIO:
        raise UserError(
            f"{source.name} is not a sound file. Fix: use one of "
            f"{', '.join(sorted(AUDIO))}"
        )
    if source.stat().st_size > MOST_SOUND_BYTES:
        raise UserError(f"{source.name} is too large (over 500 MB) for a sound")
    if not re.fullmatch(SOUND_NAME, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with 1 to 40 letters, "
            "digits or _"
        )
    if sound_path(name):
        raise UserError(f"The name {name} is already used. Fix: choose another --name")
    read_sound(source)
    content = source.read_bytes()
    target = sounds_folder() / f"{name}{suffix}"
    refuse_links(target)
    replace_file(target, content)
    return target


def _tempo(speed: float) -> list[str]:
    """`atempo` takes factors from 0.5 to 2."""
    steps = []
    while speed < 0.5:
        steps.append("atempo=0.5")
        speed /= 0.5
    while speed > 2:
        steps.append("atempo=2")
        speed /= 2
    return [*steps, f"atempo={speed:.6f}"]


def _delay(seconds: Seconds) -> str:
    return f"adelay=delays={seconds * 1000:.3f}:all=1"


def clip_voice(
    source: Path,
    start: Seconds,
    speed: float,
    first: Seconds,
    end: Seconds,
    volume: Decibels,
) -> tuple[list[str | Path], str]:
    """The sound of a shot, from `start` in the file, for the time `first` to `end`."""
    reach = (end - first) * speed + 0.5
    inputs: list[str | Path] = [
        "-ss",
        f"{start:.6f}",
        "-t",
        f"{reach:.6f}",
        "-i",
        source,
    ]
    chain = [
        *_tempo(speed),
        f"atrim=duration={end - first:.6f}",
        "asetpts=PTS-STARTPTS",
        f"volume={volume:g}dB",
        _delay(first),
    ]
    return inputs, ",".join(chain)


def effect_voice(path: Path, use: Placed, whole: Seconds) -> str:
    """The sound of a sound effect, from its start to the end of what is played."""
    played = min(whole, use.length or whole)
    chain = [f"atrim=duration={played:.6f}", "asetpts=PTS-STARTPTS"]
    if use.fade_in:
        chain.append(f"afade=t=in:d={min(use.fade_in, played):.6f}")
    if use.fade_out:
        out = min(use.fade_out, played)
        chain.append(f"afade=t=out:st={played - out:.6f}:d={out:.6f}")
    return ",".join([*chain, f"volume={use.volume:g}dB", _delay(use.at)])


def effect_voices(uses: list[Placed], reel: Seconds, warnings: list[str]) -> Voices:
    inputs: list[str | Path] = []
    chains, sources = [], []
    for number, use in enumerate(uses, 1):
        path = check_sound(use.sound)
        whole = read_sound(path)
        played = min(whole, use.length or whole)
        if use.at >= reel:
            warnings.append(
                f"Sound {number}, {use.sound} is left out: it starts after the reel ends."
            )
            continue
        if use.at + played > reel:
            warnings.append(
                f"Sound {number}, {use.sound} is cut short at {reel:.2f} s."
            )
        inputs += ["-i", path]
        chains.append(effect_voice(path, use, whole))
        sources.append(file_hash(path))
    return Voices(inputs, chains, sources)


def join(*parts: Voices) -> Voices:
    return Voices(
        [item for part in parts for item in part.inputs],
        [item for part in parts for item in part.chains],
        [item for part in parts for item in part.sources],
    )


def used_hashes(uses: list[Placed]) -> dict[str, str]:
    found = {}
    for name in sorted({use.sound for use in uses}):
        path = sound_path(name)
        found[f"sounds/{name}"] = file_hash(path) if path else "missing"
    return found
