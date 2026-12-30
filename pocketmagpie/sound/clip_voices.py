import math
import os
import tempfile
import wave
from pathlib import Path
from typing import NamedTuple

import numpy as np

from pocketmagpie import song_stems, tools
from pocketmagpie.scan import File
from pocketmagpie.song import Samples
from pocketmagpie.sound import Decibels, VoicesKept
from pocketmagpie.sound.timeline import (
    WINDOW_SECONDS,
    SoundClassifier,
    chosen_classifier,
)
from pocketmagpie.sound.voice_check import VOICE_NAMES
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    folder_settings,
    refuse_own_link,
    short_fingerprint,
)

TREATED_RATE = song_stems.SPLIT_RATE
RULES_VERSION = 1
MODELS: dict[VoicesKept, song_stems.Model] = {"out": "kim", "only": "deepfilter"}
# The four limits were measured on ten clips of one trip, with YAMNet.
VOICES_STILL_HEARD = 0.2
SHARE_OF_VOICES_STILL_HEARD = 0.6
MUCH_QUIETER: Decibels = 3
NEARLY_NOTHING: Decibels = 20
SILENT_POWER = 1e-10


class Change(State):
    before: float | None
    after: float | None
    quieter_by: Decibels


class Treated(NamedTuple):
    path: Path
    begins: Seconds
    name: str
    change: Change


def version(voices: VoicesKept) -> str:
    model = MODELS[voices]
    return short_fingerprint([RULES_VERSION, *song_stems.cells_version(model)])


def treated(
    folder: Folder,
    file: File,
    source: Path,
    track: int,
    heard: tuple[Seconds, Seconds],
    read: tuple[Seconds, Seconds],
    voices: VoicesKept,
) -> Treated:
    first = math.floor(read[0] * TREATED_RATE)
    last = math.ceil(read[1] * TREATED_RATE)
    heard_from, heard_to = (round(at * TREATED_RATE) - first for at in heard)
    classifier = _ready_classifier() if voices == "out" else None
    listens = classifier and [classifier.name, classifier.version]
    name = short_fingerprint(
        [
            *(file.id, track, voices, version(voices), listens),
            *(first, last, heard_from, heard_to),
        ]
    )
    place = folder.state / "cache/clip-voices"
    path, facts = place / f"{name}.wav", place / f"{name}.json"
    for each in (place, path, facts):
        refuse_own_link(each)
    if not (path.is_file() and facts.is_file()):
        part = song_stems.voice_of_part(
            folder,
            source,
            track,
            f"{file.id}-{track}",
            MODELS[voices],
            first / TREATED_RATE,
            last / TREATED_RATE,
            folder_settings(folder).health,
            tools.run_program,
        )
        kept = part.whole - part.voice if voices == "out" else part.voice
        within = slice(heard_from, heard_to)
        change = _change(part.whole[within], kept[within], classifier)
        place.mkdir(parents=True, exist_ok=True)
        _write_whole_file(path, kept)
        change.save(facts)
    return Treated(path, first / TREATED_RATE, name, Change.load(facts))


def warnings_of(label: str, voices: VoicesKept, change: Change) -> list[str]:
    quieter = f"{change.quieter_by:.1f} dB quieter"
    if voices == "only":
        if change.quieter_by < NEARLY_NOTHING:
            return []
        nothing_left = (
            f'{label}: `voices: "only"` left almost nothing ({quieter}). It keeps '
            "only someone close to the camera. Fix: leave out `voices`, or use "
            "other seconds."
        )
        return [nothing_left]
    found = []
    before, after = change.before, change.after
    if before is None or after is None:
        found.append(
            f'{label}: whether voices are still heard after `voices: "out"` wasn\'t '
            "checked, as the sound classifier isn't ready. Fix: ask the user, then "
            "run: just setup"
        )
    elif after >= VOICES_STILL_HEARD and after > SHARE_OF_VOICES_STILL_HEARD * before:
        found.append(
            f'{label}: voices are still heard after `voices: "out"` ({before:.2f} '
            f"before, {after:.2f} after). It can't take out a crowd or people far "
            "away. Fix: other seconds, another clip, or leave out `sound` and let "
            "the song play."
        )
    if change.quieter_by >= MUCH_QUIETER:
        found.append(
            f"{label}: its sound is {quieter} without the voices. If a voice was the "
            "loudest thing, raise `sound`. If you wanted something with a beat, such "
            "as a train or steps, it may have gone too. Fix: leave out `voices`, or "
            "use other seconds."
        )
    return found


def _ready_classifier() -> SoundClassifier | None:
    classifier = chosen_classifier()
    try:
        classifier.check_ready()
    except UserError:
        return None
    return classifier


def _change(
    whole: Samples, kept: Samples, classifier: SoundClassifier | None
) -> Change:
    before = after = None
    if classifier:
        with tempfile.TemporaryDirectory(prefix="pmag-voices-") as made:
            wav = Path(made).resolve() / "heard.wav"
            before = _voice_score(classifier, whole, wav)
            after = _voice_score(classifier, kept, wav)
    quieter_by = 10 * math.log10(_power(whole) / _power(kept))
    return Change(before=before, after=after, quieter_by=round(quieter_by, 1))


def _power(sound: Samples) -> float:
    return float(np.mean(sound**2)) + SILENT_POWER if len(sound) else SILENT_POWER


def _voice_score(classifier: SoundClassifier, sound: Samples, wav: Path) -> float:
    missing = max(round(WINDOW_SECONDS * TREATED_RATE) - len(sound), 0)
    _write_wav(wav, np.pad(sound, ((0, missing), (0, 0))))
    scores = [
        max(window.scores.get(name, 0.0) for name in VOICE_NAMES)
        for window in classifier.classify(wav)
    ]
    return round(sum(scores) / len(scores), 3) if scores else 0.0


def _write_whole_file(path: Path, sound: Samples) -> None:
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".partial-") as made:
        partial = Path(made, path.name)
        _write_wav(partial, sound)
        os.replace(partial, path)


def _write_wav(path: Path, sound: Samples) -> None:
    pairs = np.clip(np.rint(sound * 32768), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(TREATED_RATE)
        out.writeframes(pairs.tobytes())
