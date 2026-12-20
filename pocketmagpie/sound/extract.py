import shutil
import tempfile
from pathlib import Path
from typing import Any

from pocketmagpie.reference import reference_path
from pocketmagpie.sound import make
from pocketmagpie.sound.cleanup import Cleanup, apply_cleanup
from pocketmagpie.sound.facts import measure
from pocketmagpie.sound.library import (
    SoundRecord,
    check_free_name,
    check_role,
    closest_cleared,
    read_sound,
    sound_row,
    store_sound,
    to_wav,
)
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import Folder, Seconds, UserError

LONGEST_EXTRACT_SECONDS = 10


def extract_sound(
    folder: Folder,
    reference: str,
    start: Seconds,
    end: Seconds,
    name: str,
    role: str | None,
    cleanup: Cleanup | None = None,
) -> dict[str, Any]:
    check_role(role)
    check_free_name(name)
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
    if cleanup and max(cleanup.fade_in or 0, cleanup.fade_out or 0) > (end - start) / 2:
        raise UserError(
            "A fade is longer than half of the part. Fix: a shorter --fade-in or "
            "--fade-out"
        )
    record = SoundRecord(
        role=role,
        source="extracted",
        licence="none",
        clip=reference,
        start=start,
        end=end,
        cleared=False,
        cleanup=cleanup,
    )
    before: dict[str, Any] | None = None
    with tempfile.TemporaryDirectory() as scratch:
        raw = Path(scratch) / "raw.wav"
        to_wav(path, raw, start=start, length=end - start)
        if cleanup:
            before = {"length": round(read_sound(raw), 3)} | measure(raw)._asdict()
            made = store_sound(
                name, record, lambda target: apply_cleanup(raw, target, cleanup)
            )
        else:
            made = store_sound(
                name, record, lambda target: shutil.copyfile(raw, target)
            )
    row = sound_row(name, made, read_sound(made))
    answer = {"sound": row, "closest": closest_cleared(row)}
    if cleanup and before:
        answer["cleanup"] = cleanup.model_dump(exclude_defaults=True)
        answer["before"] = before
    if role in make.KINDS:
        longest = min(max(row["length"], make.SHORTEST_SECONDS), make.LONGEST_SECONDS)
        answer["make"] = {"kind": role, "length": round(longest, 2)}
    return answer
