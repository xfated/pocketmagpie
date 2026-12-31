import json
import re
import tempfile
import unicodedata
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Literal, NamedTuple

import cv2
import numpy as np
from pydantic import ValidationError

from pocketmagpie import edit, effect_examples, samples, techniques
from pocketmagpie.chat import share_sheet
from pocketmagpie.effect_choices import name_key
from pocketmagpie.notes import STORY_LENGTH, checked_text, place_rule
from pocketmagpie.presets import check_formats, h264, presets
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import clips, ready_proxy
from pocketmagpie.questions import (
    LONGEST_ASK,
    LONGEST_CAPTION,
    LONGEST_DETAIL,
    LONGEST_LABEL,
    LONGEST_OPTION_DETAIL,
    Media,
    Option,
    Question,
    QuestionDraft,
    QuestionMedia,
    Shown,
    add_question,
    media_folder,
    media_path,
    story_paragraph,
    withdraw_question,
)
from pocketmagpie.reference import reference_path
from pocketmagpie.render import (
    LONGEST_TRIAL_SECONDS,
    partial_drafts,
    render_cut,
    rendered,
)
from pocketmagpie.scan import read_video
from pocketmagpie.sheets import Picture, labelled_sheet
from pocketmagpie.song import song_path
from pocketmagpie.sound.library import read_sound, sounds
from pocketmagpie.state import (
    Folder,
    Seconds,
    UserError,
    clip_fix,
    refuse_links,
    replace_file,
)
from pocketmagpie.tools import run_tool
from pocketmagpie.variants import draft_revision

STILL_LONG_EDGE = 960
VIDEO_LONG_EDGE = 720
VIDEO_BITRATE_MBPS = 4
VIDEO_KEYFRAME_EVERY = 30
SHEET_CELL = (320, 320)
SWATCH_PIXELS = 100
# Containers round a length, so a stretch may end this far past the stated one.
LENGTH_ROUNDING_SECONDS = 0.05
NOT_PLAIN = re.compile(r"://|www\.|</?[A-Za-z!]|(?:^|\s)(?:~|\.{1,2})?/[^\s/]+/")


def _plain(text: str, limit: int, noun: str, minimum: int = 0) -> str:
    if minimum and not text.strip():
        raise UserError(f"{noun} is blank. Fix: give it some words")
    checked = checked_text(text, limit, noun, minimum)
    if NOT_PLAIN.search(checked):
        raise UserError(
            f"{noun} is plain words, without a path, a link or HTML. Fix: say what "
            "it is in words"
        )
    return checked


def _optional(text: str | None, limit: int, noun: str) -> str | None:
    return None if text is None else _plain(text, limit, noun) or None


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        yield from _strings([*value.keys(), *value.values()])
    elif isinstance(value, list):
        for each in value:
            yield from _strings(each)


def _refuse_places(given: dict[str, Any] | str | None, noun: str) -> None:
    for text in _strings(given):
        if rule := place_rule(text):
            raise UserError(
                f"Saved text never says where a clip was filmed, and {noun} has "
                f"{rule}. Fix: leave it out"
            )


NAMES_SHOWN = ("clip", "draft", "reference", "technique", "sample", "effect", "sound")
# A name has none of these. Refused before a lookup can repeat it into activity.jsonl.
PATH_SIGNS = re.compile(r"[/\\~]|^\.")


def _refuse_a_path_or_place(value: str | None, noun: str) -> None:
    if value and (place_rule(value) or PATH_SIGNS.search(value)):
        raise UserError(
            f"{noun} is a name, not a path or a place. Fix: give the name alone"
        )


SAY_IT_INSTEAD = "leave out show for it and say what one sees in detail"


def _listed_effect(name: str) -> str:
    if listed := effect_examples.listed_names().get(name_key(name)):
        return listed
    raise UserError(f"{name} has no example video. Fix: {SAY_IT_INSTEAD}")


def _checked_shown(shown: Shown) -> Shown:
    for name in NAMES_SHOWN:
        _refuse_a_path_or_place(getattr(shown, name), f"A picture's {name}")
    _refuse_places(shown.edit, "an edit")
    caption = _optional(shown.caption, LONGEST_CAPTION, "A caption")
    effect = None if shown.effect is None else _listed_effect(shown.effect)
    return shown.model_copy(update={"caption": caption, "effect": effect})


def _checked_option(option: Option) -> Option:
    return option.model_copy(
        update={
            "label": _plain(option.label, LONGEST_LABEL, "A label", minimum=1),
            "detail": _optional(
                option.detail, LONGEST_OPTION_DETAIL, "An option's detail"
            ),
            "show": [_checked_shown(each) for each in option.show],
        }
    )


def _checked_story(option: Option) -> Option:
    checked = option.model_copy(
        update={
            "label": _plain(option.label, LONGEST_LABEL, "A title", minimum=1),
            "detail": _plain(option.detail or "", STORY_LENGTH, "A story", minimum=1),
        }
    )
    _refuse_places(story_paragraph(checked), "a story")
    return checked


def checked_draft(text: str) -> QuestionDraft:
    try:
        given = json.loads(text)
        if not isinstance(given, dict):
            raise TypeError
        draft = QuestionDraft.model_validate(given)
    except ValidationError as error:
        wrong = "; ".join(edit.wrong_fields(error, []))
        if "Fix:" not in wrong:
            wrong += ". Fix: change those fields of the question"
        raise UserError(wrong) from None
    except (ValueError, TypeError):
        raise UserError(
            "The question isn't JSON that ask can read. Fix: give one JSON object "
            'with "ask"'
        ) from None
    _refuse_places(draft.edit, "an edit")
    _refuse_a_path_or_place(draft.format, "The format")
    check_option = _checked_story if draft.story else _checked_option
    return draft.model_copy(
        update={
            "ask": _plain(draft.ask, LONGEST_ASK, "The question", minimum=1),
            "detail": _optional(draft.detail, LONGEST_DETAIL, "The detail"),
            "show": [_checked_shown(each) for each in draft.show],
            "options": [check_option(each) for each in draft.options],
        }
    )


class _Source(NamedTuple):
    path: Path
    length: Seconds
    name: str


def _video_length(path: Path, name: str) -> Seconds:
    video = read_video(path)
    if video is None:
        raise UserError(f"{name} has no picture. Fix: show another")
    return video.duration


def _refuse_past_the_end(source: _Source, time: Seconds) -> None:
    if time > source.length + LENGTH_ROUNDING_SECONDS:
        raise UserError(
            f"{source.name} is {source.length:.2f} s long, so there is nothing at "
            f"{time:g} s. Fix: choose earlier times"
        )


def _refuse_long(seconds: Seconds, name: str) -> None:
    if seconds > LONGEST_TRIAL_SECONDS + LENGTH_ROUNDING_SECONDS:
        raise UserError(
            f"{name}: a stretch is at most {LONGEST_TRIAL_SECONDS} s, and this is "
            f"{seconds:.2f} s. Fix: give from and to"
        )


def _fitted(long_edge: int) -> str:
    return (
        f"scale=w='min({long_edge},iw)':h='min({long_edge},ih)'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2"
    )


class _Maker:
    def __init__(
        self,
        folder: Folder,
        into: Path,
        shared: dict[str, Any] | None,
        format_: str,
        scratch: Path | None,
    ) -> None:
        self.folder = folder
        self.into = into
        self.shared = shared
        self.format = format_
        self.scratch = scratch
        self.trials: dict[str, Path] = {}
        self.made = 0

    def make(self, shown: Shown) -> Media:
        if shown.colours is not None:
            return Media(kind="colours", caption=shown.caption, colours=shown.colours)
        source = self._source(shown)
        if shown.at is not None:
            _refuse_past_the_end(source, shown.at)
            return self._still(shown, source, shown.at)
        if shown.from_ is not None and shown.to is not None:
            _refuse_past_the_end(source, shown.to)
            _refuse_long(shown.to - shown.from_, source.name)
            return self._stretch(shown, source, shown.from_, shown.to)
        if shown.clip is not None:
            return self._still(shown, source, source.length / 2)
        if shown.technique is None and shown.sample is None:
            _refuse_long(source.length, source.name)
        return self._stretch(shown, source, 0, None)

    def _source(self, shown: Shown) -> _Source:
        match shown.source:
            case "edit":
                return self._trial(shown.edit or {})
            case "clip":
                return self._clip(shown)
            case "draft":
                return self._draft(shown.draft or "")
            case "reference":
                path, video = reference_path(self.folder, shown.reference or "")
                return _Source(path, video.duration, f"Reference {shown.reference}")
            case "technique":
                return self._technique(shown.technique or "")
            case "effect":
                return self._effect(shown.effect or "")
            case "sample":
                path = samples.sample(shown.sample or "")
                name = f"Sample {shown.sample}"
                return _Source(path, _video_length(path, name), name)
            case "sound":
                path = sounds.check(shown.sound or "")
                return _Source(path, read_sound(path), f"Sound {shown.sound}")
            case _:
                return self._song()

    def _trial(self, mine: dict[str, Any]) -> _Source:
        given = {**(self.shared or {}), **mine}
        key = json.dumps(given, sort_keys=True)
        if key not in self.trials:
            assert self.scratch
            trial = edit.trial(self.folder, given, self.format)
            self.trials[key], _ = render_cut(
                self.folder,
                trial,
                self.format,
                final=False,
                into=self.scratch,
                trial=True,
            )
        path = self.trials[key]
        return _Source(path, _video_length(path, "The edit"), "The edit")

    def _clip(self, shown: Shown) -> _Source:
        files = {file.clip: file for file in clips(self.folder)}
        file = files.get(shown.clip)
        if file is None or file.video is None:
            raise UserError(f"That isn't a clip. Fix: {clip_fix(files)}")
        if file.kind == "photo" and shown.from_ is not None:
            raise UserError(f"{file.clip} is a photo. Fix: leave out from and to")
        path = ready_proxy(self.folder, file)
        if file.kind == "photo":
            return _Source(path, 0, f"Clip {file.clip}")
        return _Source(path, file.video.duration, f"Clip {file.clip}")

    def _draft(self, label: str) -> _Source:
        revision = draft_revision(self.folder, label)
        videos = [
            (video.format != self.format, path)
            for path, video in rendered(self.folder, None).items()
            if not video.final
            and (video.alternative, video.revision)
            == (revision.alternative, revision.revision)
        ]
        if not videos:
            raise UserError(
                f"Draft {label} has no video. Fix: render it with pmag render --draft"
            )
        path = min(videos, key=lambda each: each[0])[1]
        name = f"Draft {label}"
        return _Source(path, _video_length(path, name), name)

    def _technique(self, name: str) -> _Source:
        techniques.find(name)
        path = techniques.kept_file(name, ".mp4")
        if path is None:
            raise UserError(
                f"The technique {name} has no example video. Fix: show another"
            )
        noun = f"Technique {name}"
        return _Source(path, _video_length(path, noun), noun)

    def _effect(self, name: str) -> _Source:
        try:
            path = effect_examples.kept(effect_examples.files(name).video)
        except UserError as error:
            raise UserError(f"{error}, or {SAY_IT_INSTEAD}") from None
        noun = f"Effect {name}"
        return _Source(path, _video_length(path, noun), noun)

    def _song(self) -> _Source:
        path = song_path(self.folder)
        if not path.is_file():
            raise UserError("There is no song yet. Fix: pmag song <file>")
        return _Source(path, read_sound(path), "The song")

    def _place(self, suffix: str) -> Path:
        self.made += 1
        return self.into / f"{self.made}{suffix}"

    def _still(self, shown: Shown, source: _Source, at: Seconds) -> Media:
        path = self._place(".jpg")
        last = max(0, source.length - LENGTH_ROUNDING_SECONDS)
        draw_still(self.folder, source.path, min(at, last), path)
        return Media(kind="picture", file=path.name, caption=shown.caption)

    def _stretch(
        self, shown: Shown, source: _Source, start: Seconds, end: Seconds | None
    ) -> Media:
        sound_only = shown.sound is not None or shown.song is not None
        path = self._place(".m4a" if sound_only else ".mp4")
        length = [] if end is None else ["-t", f"{end - start:.6f}"]
        picture = ["-vn", "-map", "0:a:0"]
        if not sound_only:
            picture = ["-map", "0:V:0", "-map", "0:a:0?"]
            picture += ["-vf", f"{_fitted(VIDEO_LONG_EDGE)},format=yuv420p"]
            picture += h264(VIDEO_BITRATE_MBPS, VIDEO_KEYFRAME_EVERY)
        read: list[str | Path] = ["-ss", f"{start:.6f}", *length, "-i", source.path]
        run_tool(
            "ffmpeg",
            *read,
            *picture,
            *("-c:a", "aac", "-map_chapters", "-1", "-movflags", "+faststart"),
            output=path,
            folder=self.folder.state,
        )
        kind: Literal["sound", "video"] = "sound" if sound_only else "video"
        return Media(
            kind=kind,
            file=path.name,
            caption=shown.caption,
            is_effect_example=shown.effect is not None,
        )


def draw_still(folder: Folder, source: Path, at: Seconds, path: Path) -> None:
    run_tool(
        "ffmpeg",
        *("-ss", f"{at:.6f}", "-i", source),
        *("-map", "0:V:0", "-frames:v", "1", "-update", "1"),
        # JPEG holds full range colour, and ffmpeg's encoder refuses the video's.
        *("-vf", f"{_fitted(STILL_LONG_EDGE)},scale=out_range=pc,format=yuvj420p"),
        output=path,
        folder=folder.state,
    )


def _read_picture(path: Path) -> Picture:
    picture = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    return np.asarray(picture, np.uint8)


def _swatches(colours: list[str]) -> Picture:
    stripes = [
        np.full(
            (SWATCH_PIXELS, SWATCH_PIXELS, 3),
            tuple(bytes.fromhex(colour[1:])[::-1]),
            np.uint8,
        )
        for colour in colours
    ]
    return np.concatenate(stripes, axis=1)


def _seen(folder: Folder, made: Path, media: Media) -> Picture | None:
    if media.colours:
        return _swatches(media.colours)
    if media.file is None or media.kind == "sound":
        return None
    path = made / media.file
    if media.kind == "picture":
        return _read_picture(path)
    middle = made / "middle.jpg"
    draw_still(folder, path, _video_length(path, "The video") / 2, middle)
    picture = _read_picture(middle)
    middle.unlink()
    return picture


def _drawable(text: str) -> str:
    # OpenCV's built-in font has only ASCII.
    split = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in split if not unicodedata.combining(c))
    return plain.encode("ascii", "replace").decode()


def _sheet(
    folder: Folder, made: Path, draft: QuestionDraft, media: QuestionMedia
) -> bytes | None:
    groups = [("Question", media.show)] + [
        (f"{number} {option.label}", shown)
        for number, (option, shown) in enumerate(
            zip(draft.options, media.options, strict=True), 1
        )
    ]
    cells = [
        (_drawable(f"{title}  {each.caption or ''}"), picture)
        for title, shown in groups
        for each in shown
        if (picture := _seen(folder, made, each)) is not None
    ]
    return labelled_sheet(cells, SHEET_CELL) if cells else None


def _shows_an_edit(draft: QuestionDraft) -> bool:
    every = [*draft.show, *(each for option in draft.options for each in option.show)]
    return any(each.edit is not None for each in every)


def ask(folder: Folder, text: str) -> tuple[Question, Path | None]:
    draft = checked_draft(text)
    found = presets(folder)
    names = project_settings(folder).formats or found.defaults.formats
    format_ = draft.format or names[0]
    check_formats(found, [format_])
    place = media_folder(folder)
    refuse_links(place / "new")
    place.mkdir(parents=True, exist_ok=True)
    guard = partial_drafts(folder) if _shows_an_edit(draft) else nullcontext(None)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=place) as partial:
        made = Path(partial).resolve() / "made"
        made.mkdir()
        with guard as scratch:
            maker = _Maker(folder, made, draft.edit, format_, scratch)
            media = QuestionMedia(
                show=[maker.make(each) for each in draft.show],
                options=[
                    [maker.make(each) for each in option.show]
                    for option in draft.options
                ],
            )
        sheet = _sheet(folder, made, draft, media)
        added = add_question(folder, draft, media, made)
    if sheet is None:
        return added, None
    try:
        path = media_path(folder, added.media, f"question-{added.id}.jpg")
        replace_file(path, sheet)
        return added, share_sheet(folder, path)
    except BaseException:
        withdraw_question(folder, added.id)
        raise
