from collections.abc import Sequence
from itertools import accumulate

from pocketmagpie.assemble import Revision
from pocketmagpie.presets import presets
from pocketmagpie.project import SongSettings
from pocketmagpie.song import Beats, load_song, song_path
from pocketmagpie.sound.onsets import reel_onsets
from pocketmagpie.state import Folder, Seconds, State, frame_at

# Edits that a person liked had their cuts within this of a beat.
ON_BEAT_SECONDS = 0.08


class CutOnBeat(State):
    at: Seconds
    beat: str | None
    off_by: Seconds
    off_hit: Seconds | None


def on_frame(time: float, fps: float) -> float:
    return frame_at(time, fps) / fps


def nearest_off(marks: Sequence[Seconds], time: Seconds) -> Seconds | None:
    if not marks:
        return None
    return round(min(marks, key=lambda mark: abs(mark - time)) - time, 3)


def is_on_beat(time: Seconds, beats: Sequence[Seconds]) -> bool:
    off = nearest_off(beats, time)
    return off is not None and abs(off) <= ON_BEAT_SECONDS


def cuts_on_beats(
    cut: Revision, beats: Beats, fps: float, hits: Sequence[Seconds]
) -> list[CutOnBeat]:
    if not beats.times:
        return []
    ends = list(accumulate(clip.length for clip in cut.clips))[:-1]
    found = []
    for end in ends:
        frame = frame_at(end, beats.fps)
        on_grid = frame / beats.fps
        nearest = min(beats.step_frames, key=lambda each: abs(each - frame))
        found.append(
            CutOnBeat(
                at=round(on_frame(end, fps), 3),
                beat=beats.name(end),
                off_by=round(nearest / beats.fps - on_grid, 3),
                off_hit=nearest_off(hits, on_grid),
            )
        )
    return found


def hits_in_reel(folder: Folder, song: SongSettings) -> list[Seconds]:
    if not song_path(folder).exists():
        return []
    return [each.at for each in reel_onsets(folder, song)]


def beats_in_reel(folder: Folder, song: SongSettings) -> list[Seconds]:
    if not song_path(folder).exists():
        return []
    return [beat - song.reel_start for beat in load_song(folder).beats]


def cuts_of(folder: Folder, cut: Revision, fps: float) -> list[CutOnBeat]:
    beat_fps = presets(folder).defaults.fps
    return cuts_on_beats(
        cut,
        Beats.of(load_song(folder), cut.settings.song, beat_fps),
        fps,
        hits_in_reel(folder, cut.settings.song),
    )
