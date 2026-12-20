import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from pocketmagpie.describe import Described
from pocketmagpie.sound.timeline import _chosen_classifier
from pocketmagpie.state import Seconds, UserError, config
from pocketmagpie.tools import run_tool

MOST_HEARD = 8
HEARD_SECONDS: Seconds = 120


def heard_labels(source: Path) -> list[str]:
    classifier = _chosen_classifier()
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


def listening[Record: Described](
    source: Path, *, again: bool
) -> Callable[[Record], Record]:
    def listen(record: Record) -> Record:
        if record.heard is not None and not again:
            return record
        return record.model_copy(update={"heard": heard_labels(source)})

    return listen
