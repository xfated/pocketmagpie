from typing import NamedTuple

from pydantic import Field

from pocketmagpie import watch
from pocketmagpie.proxies import kept_clips
from pocketmagpie.sound.timeline import (
    Event,
    Label,
    SoundClassifier,
    Timeline,
    chosen_classifier,
    events,
    heard,
    sound_timeline,
)
from pocketmagpie.state import Folder, Seconds, State, UserError

SEEN_AS: dict[Label, tuple[str, ...]] = {
    "laughter": ("people laughing",),
    "cheering": ("people cheering or clapping", "a crowd"),
    "applause": ("people cheering or clapping",),
    "music": ("music being played",),
    "speech": ("people talking",),
    "chatter": ("people talking", "a crowd"),
    "shouting": ("people talking", "people cheering or clapping", "a crowd"),
    "singing": ("people singing",),
    "clinks": ("glasses or dishes",),
    "footsteps": ("people walking", "on foot"),
    "train": ("a train",),
    "traffic": ("cars or road traffic", "a car or bus"),
    "aircraft": ("a plane or helicopter", "a plane"),
    "boat": ("a boat",),
    "siren": ("an emergency vehicle",),
    "wind": ("wind moving trees or grass",),
    "wind_noise": (),
    "water": ("running water or waves",),
    "rain": ("rain",),
    "birds": ("birds",),
    "insects": ("insects",),
    "animals": ("other animals",),
    "fire": ("fire",),
    "fireworks": ("fireworks",),
    "bells": ("bells",),
}


MAYBE_OUT_OF_VIEW: set[Label] = {
    "laughter",
    "cheering",
    "applause",
    "speech",
    "chatter",
    "shouting",
}


class KindTotal(State):
    label: Label
    seconds: Seconds
    peak: float
    seen: bool | None


class ClipSounds(State):
    clip: str
    length: Seconds
    sounds: list[KindTotal]
    unseen: list[Label] = Field(
        description="Kinds heard where the video model saw nothing that makes them, "
        "such as a train heard from inside a car: left out of sounds."
    )


class Sight(NamedTuple):
    start: Seconds
    end: Seconds
    things: set[str]
    complete: bool


def _sight(each: watch.ClipResult, notes: watch.ClipNotes) -> Sight:
    sources = notes.sound_sources
    things = {notes.camera_in, *(sources or [])} - {""}
    complete = bool(notes.camera_in) and sources is not None
    return Sight(each.start, each.end, things, complete)


def sights(folder: Folder, clip: str) -> list[Sight]:
    try:
        watched = watch.saved_results(folder, clip).parts
    except UserError:
        return []
    return [
        _sight(each, each.notes)
        for each in watched
        if isinstance(each.notes, watch.ClipNotes)
    ]


def seen(event: Event, found: list[Sight]) -> bool | None:
    names = set(SEEN_AS[event.label])
    around = [
        each for each in found if each.start < event.end and event.start < each.end
    ]
    if not names or not around:
        return None
    if any(each.things & names for each in around):
        return True
    if event.label in MAYBE_OUT_OF_VIEW or not all(each.complete for each in around):
        return None
    return False


def _with_sight(found: list[Event], looked: list[Sight]) -> list[Event]:
    return [each.model_copy(update={"seen": seen(each, looked)}) for each in found]


def _totals(found: list[Event]) -> list[KindTotal]:
    spans: dict[Label, list[Event]] = {}
    for each in found:
        if each.seen is not False:
            spans.setdefault(each.label, []).append(each)
    totals = [
        KindTotal(
            label=label,
            seconds=round(sum(e.end - e.start for e in group), 3),
            peak=max(e.peak for e in group),
            seen=True if any(e.seen for e in group) else None,
        )
        for label, group in spans.items()
    ]
    return sorted(totals, key=lambda each: (-each.seconds, each.label))


def _unseen(found: list[Event]) -> list[Label]:
    labels = {each.label for each in found}
    kept = {each.label for each in found if each.seen is not False}
    return sorted(labels - kept)


def every_clip(
    folder: Folder,
    min_confidence: float,
    classifier: SoundClassifier | None = None,
) -> list[ClipSounds]:
    chosen = classifier or chosen_classifier()
    found = []
    for file in kept_clips(folder):
        if file.kind == "photo":
            continue
        sound, _ = heard(folder, file, chosen)
        if not sound.loudness:
            continue
        length = sound.length
        clip = str(file.clip)
        heard_events = _with_sight(
            events(sound.scores, min_confidence, 0, length, length),
            sights(folder, clip),
        )
        found.append(
            ClipSounds(
                clip=clip,
                length=round(length, 3),
                sounds=_totals(heard_events),
                unseen=_unseen(heard_events),
            )
        )
    return found


def seen_timeline(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds | None,
    min_confidence: float,
    classifier: SoundClassifier | None = None,
) -> Timeline:
    found = sound_timeline(folder, clip, start, end, min_confidence, classifier)
    return found.model_copy(
        update={"events": _with_sight(found.events, sights(folder, clip))}
    )
