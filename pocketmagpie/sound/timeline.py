import math
import platform
import re
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from functools import cache
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Literal, NamedTuple, Protocol

import numpy as np
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.scan import File, library, moving_video, original
from pocketmagpie.sound import yamnet
from pocketmagpie.sound.tracks import Track, best_track, probe_sound
from pocketmagpie.state import (
    DEFAULT_SOUND_CLASSIFIER,
    Folder,
    Seconds,
    State,
    UserError,
    clip_fix,
    config,
    fingerprint,
)
from pocketmagpie.tools import run_tool

type Lufs = float
type Label = Literal[
    "laughter",
    "cheering",
    "applause",
    "music",
    "speech",
    "chatter",
    "shouting",
    "singing",
    "clinks",
    "footsteps",
    "train",
    "traffic",
    "aircraft",
    "boat",
    "siren",
    "wind",
    "wind_noise",
    "water",
    "rain",
    "birds",
    "insects",
    "animals",
    "fire",
    "fireworks",
    "bells",
]

GROUPS: dict[Label, tuple[str, ...]] = {
    "laughter": (
        *("laughter", "baby_laughter", "giggling"),
        *("snicker", "belly_laugh", "chuckle_chortle"),
    ),
    "cheering": ("cheering",),
    "applause": ("applause", "clapping"),
    "music": ("music",),
    "speech": ("speech",),
    "chatter": ("chatter", "babble", "crowd"),
    "shouting": ("shout", "yell", "screaming", "children_shouting"),
    "singing": ("singing", "choir_singing"),
    "clinks": ("glass_clink", "cutlery_silverware", "dishes_pots_pans"),
    "footsteps": ("person_walking", "person_running", "person_shuffling"),
    "train": (
        *("rail_transport", "train", "railroad_car", "subway_metro"),
        *("train_horn", "train_whistle", "train_wheels_squealing"),
    ),
    "traffic": (
        *("traffic_noise", "car_passing_by", "bus", "truck", "motorcycle"),
        "car_horn",
    ),
    "aircraft": ("aircraft", "airplane", "helicopter"),
    "boat": (
        *("boat_water_vehicle", "motorboat_speedboat", "rowboat_canoe_kayak"),
        *("sailing", "foghorn"),
    ),
    "siren": (
        *("siren", "police_siren", "ambulance_siren", "fire_engine_siren"),
        *("civil_defense_siren", "emergency_vehicle"),
    ),
    "wind": ("wind", "wind_rustling_leaves"),
    "wind_noise": ("wind_noise_microphone",),
    "water": (
        *("water", "stream_burbling", "waterfall", "ocean", "sea_waves"),
        *("liquid_splashing", "gurgling", "liquid_trickle_dribble"),
    ),
    "rain": ("rain", "raindrop", "thunder", "thunderstorm"),
    "birds": (
        *("bird", "bird_chirp_tweet", "bird_vocalization", "bird_squawk"),
        *("bird_flapping", "crow_caw", "pigeon_dove_coo", "owl_hoot", "rooster_crow"),
        *("chicken", "chicken_cluck", "fowl", "turkey_gobble", "duck_quack"),
        "goose_honk",
    ),
    "insects": ("insect", "cricket_chirp", "bee_buzz", "fly_buzz", "mosquito_buzz"),
    "animals": (
        *("dog", "dog_bark", "dog_bow_wow", "dog_howl", "dog_growl", "dog_whimper"),
        *("cat", "cat_meow", "cat_purr", "horse_neigh", "horse_clip_clop", "cow_moo"),
        *("sheep_bleat", "pig_oink", "frog", "frog_croak", "lion_roar", "coyote_howl"),
        *("elk_bugle", "whale_vocalization", "snake_hiss", "snake_rattle"),
    ),
    "fire": ("fire", "fire_crackle"),
    "fireworks": ("fireworks", "firecracker"),
    "bells": ("bell", "church_bell", "wind_chime", "chime"),
}
WINDOW_SECONDS = 1.0
OVERLAP = 0.5
SILENCE_LUFS = -70
TIMEOUT_BASE_SECONDS = 60
TIMEOUT_SECONDS_PER_SECOND = 1
YAMNET_NAME = "yamnet"
# The model takes exactly this many samples at this rate.
YAMNET_RATE = 16000
YAMNET_SAMPLES = 15600
YAMNET_HOP_SAMPLES = YAMNET_RATE // 2
CMTIME_RATE = 48000
LOUDNESS_KEY = "lavfi.r128.M"
LOUDNESS_LINE = re.compile(
    rf"pts_time:(?P<time>[\d.]+)\s*\n{re.escape(LOUDNESS_KEY)}=(?P<value>\S+)"
)


class Window(NamedTuple):
    start: Seconds
    end: Seconds
    scores: dict[str, float]


class Heard(State):
    classifier: str
    length: Seconds
    loudness: list[Lufs | None]
    scores: dict[Label, list[float]]


class Event(State):
    label: Label
    start: Seconds
    end: Seconds
    peak: float
    seen: bool | None = Field(
        default=None,
        description="Whether the video model saw a thing that makes this sound, or the camera in it, "
        "in the same part of the clip. null: not watched yet, the video model's answer was unclear, not a thing to see, or people out of view could make it.",
    )


class Timeline(State):
    clip: str
    length: Seconds
    start: Seconds
    end: Seconds
    classifier: str
    min_confidence: float
    has_sound: bool
    heard: bool
    loudness: list[Lufs | None]
    events: list[Event]


class SoundClassifier(Protocol):
    name: str

    @property
    def version(self) -> str: ...

    def check_ready(self) -> None: ...

    def classify(self, wav: Path) -> list[Window]: ...


class AppleSoundAnalysis:
    name = DEFAULT_SOUND_CLASSIFIER

    @property
    def version(self) -> str:
        # The built-in model can change with a macOS update.
        return f"v1-{platform.mac_ver()[0]}-{WINDOW_SECONDS}-{OVERLAP}"

    def check_ready(self) -> None:
        if sys.platform != "darwin":
            raise UserError("Sound events need a Mac.")
        try:
            import SoundAnalysis  # noqa: F401
        except ImportError:
            raise UserError(
                "Apple's sound classifier is not installed. Fix: just setup"
            ) from None

    def classify(self, wav: Path) -> list[Window]:
        # Imported here because they take long to load.
        import CoreMedia
        import objc
        import SoundAnalysis
        from Foundation import NSURL

        with objc.autorelease_pool():
            request, error = (
                SoundAnalysis.SNClassifySoundRequest.alloc().initWithClassifierIdentifier_error_(
                    SoundAnalysis.SNClassifierIdentifierVersion1, None
                )
            )
            if request is None:
                raise UserError(f"Apple's sound classifier failed: {error}")
            width = CoreMedia.CMTimeMakeWithSeconds(WINDOW_SECONDS, CMTIME_RATE)
            request.setWindowDuration_(width)
            request.setOverlapFactor_(OVERLAP)
            analyzer, error = (
                SoundAnalysis.SNAudioFileAnalyzer.alloc().initWithURL_error_(
                    NSURL.fileURLWithPath_(str(wav)), None
                )
            )
            if analyzer is None:
                raise UserError(f"Apple's sound classifier failed: {error}")
            observer = _observer_class().alloc().init()
            observer.windows, observer.failure = [], None
            ok, error = analyzer.addRequest_withObserver_error_(request, observer, None)
            if not ok:
                raise UserError(f"Apple's sound classifier failed: {error}")
            analyzer.analyze()
            if observer.failure is not None:
                raise UserError(f"Apple's sound classifier failed: {observer.failure}")
            windows: list[Window] = observer.windows
            return windows


@cache
def _observer_class() -> Any:
    import objc
    from Foundation import NSObject

    protocol = objc.protocolNamed("SNResultsObserving")

    class PmagSoundObserver(NSObject, protocols=[protocol]):  # type: ignore[misc,call-arg]
        def request_didProduceResult_(self, request: Any, result: Any) -> None:
            import CoreMedia

            span = result.timeRange()
            start = CoreMedia.CMTimeGetSeconds(span.start)
            length = CoreMedia.CMTimeGetSeconds(span.duration)
            scores = {
                c.identifier(): float(c.confidence()) for c in result.classifications()
            }
            self.windows.append(Window(start, start + length, scores))

        def request_didFailWithError_(self, request: Any, error: Any) -> None:
            self.failure = error

        def requestDidComplete_(self, request: Any) -> None:
            pass

    return PmagSoundObserver


class YamnetClassifier:
    name = YAMNET_NAME

    @property
    def version(self) -> str:
        return f"v1-{yamnet.MODEL_SHA256[:12]}-{YAMNET_HOP_SAMPLES}"

    def check_ready(self) -> None:
        if find_spec("ai_edge_litert") is None:
            raise UserError("YAMNet's runtime is not installed. Fix: just setup")
        if not yamnet.model_path().is_file():
            raise UserError(
                f"The sound model is missing. Fix: run: {yamnet.FETCH_COMMAND}"
            )

    def classify(self, wav: Path) -> list[Window]:
        raw = ["-ac", "1", "-ar", str(YAMNET_RATE), "-f", "f32le"]
        samples = np.frombuffer(run_tool("ffmpeg", "-i", wav, *raw), np.float32)
        model = yamnet.model_path()
        names = [yamnet.apple_name(each) for each in yamnet.labels(model)]
        score = _yamnet_scorer(model)
        return [
            Window(
                start / YAMNET_RATE,
                min(start + YAMNET_SAMPLES, len(samples)) / YAMNET_RATE,
                _highest_by_name(names, score(_padded(samples[start:]))),
            )
            for start in _window_starts(len(samples))
        ]


def _window_starts(samples: int) -> range:
    if not samples:
        return range(0)
    after_last_whole = max(samples - YAMNET_SAMPLES, 0) + YAMNET_HOP_SAMPLES
    return range(0, after_last_whole, YAMNET_HOP_SAMPLES)


def _padded(samples: np.ndarray) -> np.ndarray:
    window = np.zeros(YAMNET_SAMPLES, np.float32)
    window[: len(samples[:YAMNET_SAMPLES])] = samples[:YAMNET_SAMPLES]
    return window


def _highest_by_name(names: list[str], scores: Sequence[float]) -> dict[str, float]:
    found: dict[str, float] = {}
    for name, score in zip(names, scores, strict=True):
        found[name] = max(found.get(name, 0.0), float(score))
    return found


def _yamnet_scorer(model: Path) -> Callable[[np.ndarray], Sequence[float]]:
    # Imported here because it takes long to load, and a Mac doesn't install it.
    from ai_edge_litert.interpreter import Interpreter

    network = Interpreter(model_path=str(model))
    network.allocate_tensors()
    taken = network.get_input_details()[0]["index"]
    given = network.get_output_details()[0]["index"]

    def score(window: np.ndarray) -> Sequence[float]:
        network.set_tensor(taken, window)
        network.invoke()
        scores: list[float] = network.get_tensor(given).ravel().tolist()
        return scores

    return score


CLASSIFIERS: dict[str, Callable[[], SoundClassifier]] = {
    DEFAULT_SOUND_CLASSIFIER: AppleSoundAnalysis,
    YAMNET_NAME: YamnetClassifier,
}


def _classifier_name() -> str:
    name = config().sound_classifier
    if name == DEFAULT_SOUND_CLASSIFIER and sys.platform != "darwin":
        return YAMNET_NAME
    return name


def chosen_classifier() -> SoundClassifier:
    name = _classifier_name()
    if name not in CLASSIFIERS:
        raise UserError(
            f"There is no sound classifier {name}. Choose from: {', '.join(CLASSIFIERS)}"
        )
    return CLASSIFIERS[name]()


def parse_loudness(text: str) -> list[Lufs | None]:
    loudest: dict[int, float] = {}
    for found in LOUDNESS_LINE.finditer(text):
        second = math.floor(float(found["time"]) + 1e-6)
        value = float(found["value"])
        loudest[second] = max(loudest.get(second, -math.inf), value)
    return [
        None if loudest.get(n, -math.inf) <= SILENCE_LUFS else round(loudest[n], 1)
        for n in range(max(loudest, default=-1) + 1)
    ]


def loudness(wav: Path, scratch: Path, duration: Seconds) -> list[Lufs | None]:
    printed = scratch / "loudness.txt"
    filters = f"ebur128=metadata=1,ametadata=mode=print:key={LOUDNESS_KEY}"
    filters += f":file={colour.quote(printed)}"
    run_tool(
        *("ffmpeg", "-i", wav, "-af", filters, "-f", "null"),
        timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * duration,
    )
    return parse_loudness(printed.read_text() if printed.exists() else "")


def per_second[Key: str](
    windows: list[Window],
    length: Seconds,
    groups: Mapping[Key, Sequence[str]],
) -> dict[Key, list[float]]:
    seconds = math.ceil(length - 1e-6)
    found: dict[Key, list[float]] = {label: [0.0] * seconds for label in groups}
    for window in windows:
        first = max(0, math.floor(window.start + 1e-6))
        last = min(seconds, math.ceil(window.end - 1e-6))
        for label, names in groups.items():
            score = max((window.scores.get(name, 0.0) for name in names), default=0.0)
            for n in range(first, last):
                found[label][n] = max(found[label][n], score)
    return found


def events(
    scores: dict[Label, list[float]],
    min_confidence: float,
    start: Seconds,
    end: Seconds,
    length: Seconds,
) -> list[Event]:
    found = []
    shown = range(math.floor(start + 1e-6), math.ceil(min(end, length) - 1e-6))
    for label, each in scores.items():
        span: list[int] = []
        for n in [*shown, None]:
            if n is not None and n < len(each) and each[n] >= min_confidence:
                span.append(n)
                continue
            if span:
                found.append(
                    Event(
                        label=label,
                        start=round(max(span[0], start), 3),
                        end=round(min(span[-1] + 1, end, length), 3),
                        peak=round(max(each[n] for n in span), 2),
                    )
                )
            span = []
    return sorted(found, key=lambda each: (each.start, each.label))


def _cache_path(folder: Folder, file: File, classifier: SoundClassifier) -> Path:
    key = fingerprint(
        [classifier.name, classifier.version, GROUPS, SILENCE_LUFS]
    ).removeprefix("b2:")[:12]
    return folder.state / "cache/sounds" / f"{file.id}-{key}.json"


def _listen(
    folder: Folder,
    source: Path,
    track: Track,
    duration: Seconds,
    classifier: SoundClassifier,
) -> Heard:
    classifier.check_ready()
    work = folder.state / "cache/sounds"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work, prefix="work-") as scratch:
        wav = Path(scratch) / "sound.wav"
        run_tool(
            *("ffmpeg", "-i", source, "-map", f"0:a:{track.number}"),
            *("-ac", "1", "-c:a", "pcm_s16le"),
            output=wav,
            folder=folder.state,
            timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * duration,
        )
        quiet = loudness(wav, Path(scratch), duration)
        windows = classifier.classify(wav)
    if not windows and duration >= WINDOW_SECONDS:
        raise UserError(
            f"{classifier.name} heard nothing in a clip that has sound. "
            "Fix: run it again, or choose another sound_classifier."
        )
    seconds = math.ceil(duration - 1e-6)
    return Heard(
        classifier=classifier.name,
        length=duration,
        loudness=[*quiet, *[None] * seconds][:seconds],
        scores=per_second(windows, duration, GROUPS),
    )


def heard(
    folder: Folder, file: File, classifier: SoundClassifier
) -> tuple[Heard, bool]:
    assert file.video
    path = _cache_path(folder, file, classifier)
    if path.exists():
        return Heard.load(path), False
    source = original(folder, file)
    duration = file.video.duration
    track = best_track(probe_sound(source))
    if track:
        found = _listen(folder, source, track, duration, classifier)
    else:
        found = Heard(
            classifier=classifier.name, length=duration, loudness=[], scores={}
        )
    found.save(path)
    return found, True


def sound_timeline(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds | None,
    min_confidence: float,
    classifier: SoundClassifier | None = None,
) -> Timeline:
    files = {file.clip: file for file in library(folder).files if file.clip}
    if clip not in files:
        raise UserError(f"{clip} isn't a clip. Fix: {clip_fix(files)}")
    file = files[clip]
    length = moving_video(file).duration
    end = length if end is None else min(end, length)
    if start >= end:
        raise UserError(
            f"There is no sound from {start:g} to {end:g} s. {clip} is {length:.2f} s "
            "long. Fix: change --start or --end."
        )
    found, fresh = heard(folder, file, classifier or chosen_classifier())
    first = math.floor(start + 1e-6)
    return Timeline(
        clip=clip,
        length=round(length, 3),
        start=start,
        end=round(end, 3),
        classifier=found.classifier,
        min_confidence=min_confidence,
        has_sound=bool(found.loudness),
        heard=fresh,
        loudness=found.loudness[first : math.ceil(end - 1e-6)],
        events=events(found.scores, min_confidence, start, end, length),
    )
