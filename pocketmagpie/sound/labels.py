import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from pocketmagpie.describe import Described
from pocketmagpie.sound.timeline import chosen_classifier
from pocketmagpie.state import Seconds, UserError, config
from pocketmagpie.tools import run_tool

MOST_HEARD = 8
HEARD_SECONDS: Seconds = 120


def heard_labels(source: Path) -> list[str]:
    classifier = chosen_classifier()
    try:
        classifier.check_ready()
    except UserError:
        raise UserError(
            "The sound classifier is not ready. Fix: run listen on a Mac after "
            "just setup; recommend works without it"
        ) from None
    sure = config().sound_min_confidence
    with tempfile.TemporaryDirectory(prefix="pmag-heard-") as scratch:
        wav = Path(scratch) / "sound.wav"
        run_tool(
            *("ffmpeg", "-i", source, "-t", str(HEARD_SECONDS), "-map", "0:a:0"),
            *("-ac", "1", "-c:a", "pcm_s16le"),
            output=wav,
            folder=Path(scratch),
        )
        windows = classifier.classify(wav)
    covered = Counter(
        label
        for window in windows
        for label, score in window.scores.items()
        if score >= sure
    )
    ranked = sorted(covered, key=lambda label: (-covered[label], label))
    return ranked[:MOST_HEARD]


def listened[Record: Described](
    path: Path,
    record: Record,
    edit: Callable[[Callable[[Record], Record]], Record],
    *,
    again: bool,
) -> Record:
    if record.heard is not None and not again:
        return record
    before = _identity(path)
    labels = heard_labels(path)

    def keep_heard(now: Record) -> Record:
        if _identity(path) != before:
            raise UserError(
                f"{path.stem} changed while it was being heard. Fix: run listen again"
            )
        return now.model_copy(update={"heard": labels})

    return edit(keep_heard)


def _identity(path: Path) -> tuple[int, int, int] | None:
    try:
        found = path.stat()
    except FileNotFoundError:
        return None
    return found.st_ino, found.st_size, found.st_mtime_ns
