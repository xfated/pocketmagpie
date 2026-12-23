import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from pocketmagpie.describe import Described
from pocketmagpie.sound import yamnet
from pocketmagpie.sound.timeline import chosen_classifier
from pocketmagpie.state import Seconds, UserError, config
from pocketmagpie.tools import run_tool, scratch_folder

MOST_HEARD = 8
HEARD_SECONDS: Seconds = 120


def heard_labels(source: Path) -> list[str]:
    classifier = chosen_classifier()
    try:
        classifier.check_ready()
    except UserError:
        fix = "just setup"
        if sys.platform != "darwin":
            fix = f"{fix} and {yamnet.FETCH_COMMAND}"
        raise UserError(
            f"The sound classifier is not ready. Fix: run listen after {fix}; "
            "recommend works without it"
        ) from None
    sure = config().sound_min_confidence
    with scratch_folder("pmag-heard-") as scratch:
        wav = scratch / "sound.wav"
        run_tool(
            *("ffmpeg", "-i", source, "-t", str(HEARD_SECONDS), "-map", "0:a:0"),
            *("-ac", "1", "-c:a", "pcm_s16le"),
            output=wav,
            folder=scratch,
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
    return computed_once(
        path,
        record,
        edit,
        again=again,
        done=lambda now: now.heard is not None,
        compute=lambda: heard_labels(path),
        store=lambda now, labels: now.model_copy(update={"heard": labels}),
        doing="heard",
        command="listen",
    )


def computed_once[Record: BaseModel, Value](
    path: Path,
    record: Record,
    edit: Callable[[Callable[[Record], Record]], Record],
    *,
    again: bool,
    done: Callable[[Record], bool],
    compute: Callable[[], Value],
    store: Callable[[Record, Value], Record],
    doing: str,
    command: str,
) -> Record:
    if done(record) and not again:
        return record
    before = _identity(path)
    value = compute()

    def keep_value(now: Record) -> Record:
        if _identity(path) != before:
            raise UserError(
                f"{path.stem} changed while it was being {doing}. "
                f"Fix: run {command} again"
            )
        return store(now, value)

    return edit(keep_value)


def _identity(path: Path) -> tuple[int, int, int] | None:
    try:
        found = path.stat()
    except FileNotFoundError:
        return None
    return found.st_ino, found.st_size, found.st_mtime_ns
