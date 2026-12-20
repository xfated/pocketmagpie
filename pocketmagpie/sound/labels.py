import tempfile
from collections import Counter
from pathlib import Path

from pocketmagpie.describe import HEARD_SECONDS, MOST_HEARD
from pocketmagpie.sound.timeline import SoundClassifier, _chosen_classifier
from pocketmagpie.state import UserError, config
from pocketmagpie.tools import run_tool


def _ready(classifier: SoundClassifier) -> None:
    try:
        classifier.check_ready()
    except UserError as error:
        if "Fix:" in str(error):
            raise
        raise UserError(
            f"{error} Fix: run listen on a Mac; recommend works without it"
        ) from None


def heard_labels(source: Path, classifier: SoundClassifier | None = None) -> list[str]:
    classifier = classifier or _chosen_classifier()
    _ready(classifier)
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
