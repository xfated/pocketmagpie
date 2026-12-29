from pathlib import Path
from typing import Any

from pocketmagpie.reference import reference_path
from pocketmagpie.songs import KeptSong, read_kept, songs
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
from pocketmagpie.tools import scratch_folder

LONGEST_EXTRACT_SECONDS = 10
LONGEST_SONG_PART_SECONDS = 10 * 60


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
    answer = _cut_sound(path, name, record)
    row = answer["sound"]
    answer["closest"] = closest_cleared(row)
    if role in make.KINDS:
        longest = min(
            max(row["length"], make.SHORTEST_SECONDS), make.KINDS[role].longest
        )
        answer["make"] = {"kind": role, "length": round(longest, 2)}
    return answer


def _cleared_from(song: KeptSong) -> bool | None:
    # A reel's sound stays not cleared through a song unless the owner said otherwise.
    return song.cleared is True if song.from_reference else song.cleared


def extract_from_song(
    song: str,
    start: Seconds,
    end: Seconds,
    name: str,
    role: str | None,
    cleanup: Cleanup | None = None,
) -> dict[str, Any]:
    check_role(role)
    check_free_name(name)
    songs.refuse_linked()
    path = songs.check(song)
    kept = read_kept(path)
    if not 0 <= start < end <= kept.length + 0.01:
        raise UserError(
            f"The part {start} to {end} s is not inside {song}, which is "
            f"{kept.length:.2f} s long. Fix: choose --start and --end inside it"
        )
    if end - start > LONGEST_SONG_PART_SECONDS:
        raise UserError(
            f"The part is longer than {LONGEST_SONG_PART_SECONDS // 60} minutes. "
            "Fix: choose a shorter part"
        )
    record = SoundRecord(
        role=role,
        source="extracted",
        licence=kept.licence,
        credit=kept.credit,
        clip=kept.from_reference,
        song=song,
        start=start,
        end=min(end, kept.length),
        cleared=_cleared_from(kept),
        cleanup=cleanup,
    )
    return _cut_sound(path, name, record)


def _cut_sound(source: Path, name: str, record: SoundRecord) -> dict[str, Any]:
    assert record.start is not None and record.end is not None
    start, length, cleanup = record.start, record.end - record.start, record.cleanup
    before: dict[str, Any] = {}

    def write(target: Path) -> None:
        if not cleanup:
            to_wav(source, target, start=start, length=length)
            return
        with scratch_folder("pmag-extract-") as scratch:
            raw = scratch / "raw.wav"
            to_wav(source, raw, start=start, length=length)
            before.update(length=round(read_sound(raw), 3), **measure(raw)._asdict())
            apply_cleanup(raw, target, cleanup)

    made = store_sound(name, record, write)
    answer: dict[str, Any] = {"sound": sound_row(name, made, read_sound(made))}
    if cleanup:
        answer["cleanup"] = cleanup.model_dump(exclude_defaults=True)
        answer["before"] = before
    return answer
