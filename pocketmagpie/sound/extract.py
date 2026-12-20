import re
from pathlib import Path
from typing import Any

from pocketmagpie.reference import reference_path
from pocketmagpie.sound.library import (
    ROLE_NAME,
    SoundRecord,
    check_new_name,
    closest_cleared,
    read_sound,
    sound_row,
    sounds,
    store_sound,
)
from pocketmagpie.sound.make import KINDS, SHORTEST_SECONDS
from pocketmagpie.sound.make import LONGEST_SECONDS as MAKE_LONGEST_SECONDS
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import Folder, Seconds, UserError
from pocketmagpie.tools import run_tool

LONGEST_EXTRACT_SECONDS = 10


def extract_sound(
    folder: Folder,
    reference: str,
    start: Seconds,
    end: Seconds,
    name: str,
    role: str | None,
) -> dict[str, Any]:
    if role is not None and not re.fullmatch(ROLE_NAME, role):
        raise UserError(f"The role {role!r} is not allowed. Fix: letters and _")
    check_new_name(name)
    path, video = reference_path(folder, reference)
    if best_track(probe_sound(path)) is None:
        raise UserError(f"{reference} has no sound. Fix: choose another reference")
    if not 0 <= start < end <= video.duration:
        raise UserError(
            f"The part {start} to {end} s is not inside {reference}, which is "
            f"{video.duration:.2f} s long. Fix: choose --start and --end inside it"
        )
    if end - start > LONGEST_EXTRACT_SECONDS:
        raise UserError(
            f"The part is longer than {LONGEST_EXTRACT_SECONDS} s. Fix: choose a "
            "shorter part around the sound"
        )
    record = SoundRecord(
        role=role,
        source="extracted",
        licence="none",
        clip=reference,
        start=start,
        end=end,
        cleared=False,
    )

    def cut(target: Path) -> None:
        keep = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-map", "0:a:0"]
        run_tool(
            "ffmpeg",
            "-i",
            path,
            *keep,
            "-vn",
            "-c:a",
            "pcm_s16le",
            output=target,
            folder=sounds.folder,
        )

    made = store_sound(name, record, cut)
    row = sound_row(name, made, read_sound(made))
    answer = {"sound": row, "closest": closest_cleared(row)}
    if role in KINDS:
        longest = min(max(row["length"], SHORTEST_SECONDS), MAKE_LONGEST_SECONDS)
        answer["make"] = {"kind": role, "length": round(longest, 2)}
    return answer
