import math
import random
import re
import shutil
import tempfile
from itertools import accumulate
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from pocketmagpie import fonts as font_set
from pocketmagpie import health
from pocketmagpie.analyse import analyse, analysed
from pocketmagpie.cutouts import clip_file
from pocketmagpie.edit import wrong_fields
from pocketmagpie.layers import text
from pocketmagpie.presets import h264
from pocketmagpie.proxies import BT709_LIMITED, clips, make_proxies, still
from pocketmagpie.scan import scan
from pocketmagpie.state import (
    NAME_PATTERN,
    SCREENS,
    Folder,
    Seconds,
    State,
    UserError,
    folder_settings,
    locked,
    refuse_own_link,
    short_fingerprint,
    write_atomically,
    write_new,
)
from pocketmagpie.tools import run_tool

PAGE = Path(__file__).with_name("layers") / "screen.html"
MBPS = 16
END_HOLD_SECONDS = 1.5
SECONDS_PER_CHARACTER = 0.08
SHORTEST_TYPING_SECONDS = 0.5
SEND_AFTER_SECONDS = 0.5
MOST_SECONDS = 120
SET_BOLD_STYLES = ("SemiBold", "Bold")
FIX = "Fix: see pmag screens draw --help"

Colour = Annotated[str, Field(pattern="^#[0-9a-fA-F]{6}$")]
Time = Annotated[float, Field(ge=0, le=MOST_SECONDS)]
Side = Annotated[int, Field(ge=240, le=3840, multiple_of=2)]
Words = Annotated[str, Field(min_length=1, max_length=400)]


class Screen(State):
    width: Side = 1080
    fps: float = Field(default=30, ge=10, le=60)
    seconds: float | None = Field(default=None, ge=0.5, le=MOST_SECONDS)
    controls: bool = True
    font: str = "Inter"
    background: Colour = "#141517"
    bar: Colour = "#202226"
    text: Colour = "#e9e7e3"
    accent: Colour = "#e08a68"


class Line(State):
    from_: str | None = Field(default=None, alias="from", max_length=40)
    text: Words
    at: Time
    typing: float | None = Field(default=None, gt=0, le=60)
    send: Time | None = None


class Chat(Screen):
    kind: Literal["chat"]
    height: Side = 1200
    title: str = Field(default="Chat", max_length=80)
    lines: list[Line] = Field(min_length=1, max_length=40)
    bubble: Colour = "#3f74e8"
    seed: int = 1
    bubble_text: Colour = "#ffffff"


class Span(State):
    from_: Time = Field(alias="from")
    to: Time


class Scroll(Span):
    rows: float = Field(gt=0, le=60)


class Grid(Screen):
    kind: Literal["folder"]
    height: Side = 1200
    title: str = Field(default="Clips", max_length=80)
    clips: list[str] = Field(min_length=1, max_length=60)
    columns: int = Field(default=5, ge=2, le=8)
    pop: float = Field(default=0.04, ge=0, le=2)
    scroll: Scroll | None = None
    names: bool = False


class Piece(State):
    clip: str
    in_: float = Field(default=0, alias="in", ge=0)
    length: float = Field(gt=0, le=600)


class Stretch(Span):
    clip: int = Field(ge=1)
    length: float = Field(gt=0, le=600)


class Timeline(Screen):
    kind: Literal["timeline"]
    height: Side = 640
    title: str = Field(default="Timeline", max_length=80)
    clips: list[Piece] = Field(min_length=1, max_length=30)
    playhead: Span | None = None
    stretch: Stretch | None = None
    levels: list[Annotated[float, Field(ge=0, le=1)]] = Field(
        default_factory=list, max_length=400
    )

    @model_validator(mode="after")
    def _stretches_a_clip_of_the_strip(self) -> "Timeline":
        if self.stretch and self.stretch.clip > len(self.clips):
            raise ValueError(
                f"stretch.clip is {self.stretch.clip}, but the strip has "
                f"{len(self.clips)} clips"
            )
        return self


Spec = Annotated[Chat | Grid | Timeline, Field(discriminator="kind")]


class Typed(State):
    from_: Seconds = Field(alias="from")
    to: Seconds


class Sent(State):
    line: int
    from_: str | None = Field(alias="from")
    typing: Typed | None
    sent: Seconds


class Record(State):
    kind: str
    width: int
    height: int
    seconds: float
    made_from: str
    size: int
    mtime_ns: int


class Records(State):
    screens: dict[str, Record] = Field(default_factory=dict)


class Drawn(State):
    name: str
    clip: str
    file: str
    width: int
    height: int
    fps: float
    seconds: float
    replaced: str | None
    lines: list[Sent]


class Listed(State):
    name: str
    kind: str
    clip: str | None
    file: str
    width: int
    height: int
    seconds: float


def _parsed(given: str) -> Chat | Grid | Timeline:
    try:
        return TypeAdapter(Spec).validate_json(given)
    except ValidationError as error:
        said = "; ".join(wrong_fields(error, []))
        raise UserError(f"{said}. {FIX}") from None


def key_times(words: str, at: Seconds, typing: Seconds, seed: int) -> list[Seconds]:
    uneven = random.Random(f"{seed} {words}")
    gaps = [
        uneven.uniform(0.55, 1.45) * (1.25 if char == " " else 1) for char in words[1:]
    ]
    if not gaps:
        return [at]
    share = typing / sum(gaps)
    return [at, *(at + share * done for done in accumulate(gaps))]


def _up_to_a_frame(time: Seconds, fps: float) -> Seconds:
    return round(math.ceil(time * fps - 1e-6) / fps, 6)


class _Said(State):
    who: str | None
    words: str
    keys: list[float]
    opens: float
    sent: float


def _typed_line(number: int, line: Line, seed: int) -> _Said:
    typing = line.typing or max(
        SHORTEST_TYPING_SECONDS, len(line.text) * SECONDS_PER_CHARACTER
    )
    typed = line.at + typing
    sent = typed + SEND_AFTER_SECONDS if line.send is None else line.send
    if sent < typed:
        raise UserError(
            f"Line {number} is sent at {sent:g} s, before it is typed at {typed:g} s. "
            "Fix: send it later, or type it faster"
        )
    keys = key_times(line.text, line.at, typing, seed)
    return _Said(who=None, words=line.text, keys=keys, opens=line.at, sent=sent)


def _said(chat: Chat) -> list[_Said]:
    found: list[_Said] = []
    typing_until, typed_by = 0.0, 0
    for number, line in enumerate(chat.lines, 1):
        if line.from_ is None:
            said = _typed_line(number, line, chat.seed)
            if said.opens < typing_until:
                raise UserError(
                    f"Line {number} starts at {line.at:g} s, while line {typed_by} is "
                    f"being typed until it is sent at {typing_until:g} s. Fix: start "
                    "it later"
                )
            typing_until, typed_by = said.sent, number
        elif line.typing or line.send is not None:
            raise UserError(
                f"Line {number} is from {line.from_}: only your own lines (from null) "
                "are typed and sent. Fix: leave out typing and send"
            )
        else:
            said = _Said(
                who=line.from_, words=line.text, keys=[], opens=line.at, sent=line.at
            )
        found.append(said)
    return found


def _spans(spec: Chat | Grid | Timeline) -> list[Span]:
    if isinstance(spec, Chat):
        return []
    moves = [spec.scroll] if isinstance(spec, Grid) else [spec.playhead, spec.stretch]
    return [move for move in moves if move]


def _last_move(spec: Chat | Grid | Timeline, said: list[_Said]) -> Seconds:
    if isinstance(spec, Chat):
        return max(line.sent for line in said)
    popped = spec.pop * len(spec.clips) if isinstance(spec, Grid) else 0
    return max([popped, *(move.to for move in _spans(spec))])


def _length(spec: Chat | Grid | Timeline, said: list[_Said]) -> Seconds:
    last = _last_move(spec, said)
    if last > MOST_SECONDS:
        raise UserError(
            f"Something happens at {last:g} s, and a screen lasts at most "
            f"{MOST_SECONDS} s. Fix: start lines earlier"
        )
    seconds = spec.seconds or min(MOST_SECONDS, last + END_HOLD_SECONDS)
    if last > seconds:
        raise UserError(
            f"Something happens at {last:g} s, after the screen ends at {seconds:g} s. "
            "Fix: make seconds longer, or leave it out"
        )
    return _up_to_a_frame(seconds, spec.fps)


def _check_moves(spec: Chat | Grid | Timeline) -> None:
    if any(move.to < move.from_ for move in _spans(spec)):
        raise UserError("A move ends before it starts. Fix: give from before to")


def _small_picture(folder: Folder, clip: str, at: float | None) -> Path:
    file = clip_file(folder, clip)
    assert file.video
    return still(folder, file, file.video.duration / 2 if at is None else at)


def _piece_picture(folder: Folder, piece: Piece) -> Path:
    file = clip_file(folder, piece.clip)
    assert file.video
    if file.kind != "photo" and piece.in_ >= file.video.duration:
        raise UserError(
            f"Clip {piece.clip} is {file.video.duration:.2f} s long, so in "
            f"{piece.in_:g} is past its end. Fix: give an earlier in"
        )
    return _small_picture(folder, piece.clip, piece.in_ + piece.length / 2)


def _content(
    folder: Folder, spec: Chat | Grid | Timeline, said: list[_Said]
) -> tuple[dict[str, Any], list[Path]]:
    given = spec.model_dump(mode="json", by_alias=True)
    pictures: list[Path] = []
    if isinstance(spec, Chat):
        given["lines"] = [line.model_dump() for line in said]
    elif isinstance(spec, Grid):
        pictures = [_small_picture(folder, clip, None) for clip in spec.clips]
        files = [clip_file(folder, clip).path for clip in spec.clips]
        given["clips"] = [
            {
                "picture": picture.name,
                "name": Path(path).name if spec.names else None,
            }
            for picture, path in zip(pictures, files, strict=True)
        ]
    else:
        pictures = [_piece_picture(folder, piece) for piece in spec.clips]
        given["clips"] = [
            {"picture": picture.name, "length": piece.length}
            for picture, piece in zip(pictures, spec.clips, strict=True)
        ]
    return given, pictures


def _bold(font: str) -> str:
    family = font_set.catalogue().get(font)
    for style in SET_BOLD_STYLES:
        if family and style in family.styles:
            return font_set.full_name(font, style)
    return font


def _page(
    given: dict[str, Any], fonts: list[str], size: tuple[int, int], fps: float, n: int
) -> str:
    faces = [
        text.font_face(family, font)
        for family, font in zip(("screen", "screen-bold"), fonts, strict=True)
    ]
    values = {
        "FONTFACES": "\n".join(faces),
        "WIDTH": str(size[0]),
        "HEIGHT": str(size[1]),
        "FPS": f"{fps:.6f}",
        "DURATION": f"{n / fps:.6f}",
        "SETTINGS": text.script_safe(given),
    }
    return text.filled_template(PAGE.read_text(), values)


def _layer(
    folder: Folder, spec: Chat | Grid | Timeline, said: list[_Said], seconds: Seconds
) -> Path:
    given, pictures = _content(folder, spec, said)
    size = spec.width, spec.height
    n = round(seconds * spec.fps)
    fonts = [spec.font, _bold(spec.font)]
    html = _page(given, fonts, size, spec.fps, n)
    beside = [*pictures, *text.set_font_files(fonts)]
    return text.drawn_page(
        html, beside, spec.fps, n, folder.state / "cache/screens", "screen"
    )


def _encode(layer: Path, fps: float, output: Path) -> None:
    exact = "flags=accurate_rnd+full_chroma_int"
    limited = f"scale=out_color_matrix=bt709:out_range=tv:{exact},format=yuv420p"
    run_tool(
        "ffmpeg",
        *("-i", layer),
        *("-vf", f"{limited},setparams={BT709_LIMITED}"),
        *h264(MBPS, round(fps * 2)),
        *("-movflags", "+faststart"),
        output=output,
        folder=output.parent,
        timeout=600,
    )


def _records_path(folder: Folder) -> Path:
    return folder.state / "screens.json"


def _records(folder: Folder) -> Records:
    path = _records_path(folder)
    return Records.load(path) if path.exists() else Records()


def _file(folder: Folder, name: str) -> Path:
    return folder.root / SCREENS / f"{name}.mp4"


def _is_as_made(path: Path, record: Record | None) -> bool:
    if record is None or not path.is_file():
        return False
    found = path.stat()
    return (found.st_size, found.st_mtime_ns) == (record.size, record.mtime_ns)


def _refuse_other_files(folder: Folder, path: Path, record: Record | None) -> None:
    for parent in (path.parent.parent, path.parent):
        refuse_own_link(parent)
    refuse_own_link(path)
    if path.exists() and not _is_as_made(path, record):
        raise UserError(
            f"{path.relative_to(folder.root)} was not made by pmag screens, or was "
            "changed since, so it is not overwritten. Fix: use another name, or move "
            "the file away"
        )


def _save(folder: Folder, layer: Path, fps: float, path: Path) -> None:
    with tempfile.TemporaryDirectory(dir=layer.parent, prefix="work-") as work:
        made = Path(work) / path.name
        _encode(layer, fps, made)
        write = write_atomically if path.exists() else write_new
        with made.open("rb") as read:
            write(
                path,
                lambda file: shutil.copyfileobj(read, file),
                below=folder.root,
                mode=0o644,
            )


def _clip_at(folder: Folder, path: Path) -> str | None:
    name = str(path.relative_to(folder.root))
    found = (file.clip for file in clips(folder) if name in (file.path, *file.copies))
    return next(found, None)


def _sent_lines(said: list[_Said], fps: float) -> list[Sent]:
    found = []
    for number, line in enumerate(said, 1):
        typing = None
        if line.keys:
            first, last = (_up_to_a_frame(line.keys[at], fps) for at in (0, -1))
            typing = Typed.model_validate({"from": first, "to": last})
        found.append(
            Sent.model_validate(
                {
                    "line": number,
                    "from": line.who,
                    "typing": typing,
                    "sent": _up_to_a_frame(line.sent, fps),
                }
            )
        )
    return found


def draw(folder: Folder, name: str, given: str) -> Drawn:
    if not re.fullmatch(NAME_PATTERN, name):
        raise UserError(
            f"{name!r} can't name a screen. Fix: use small letters, digits and _, "
            "such as first_ask"
        )
    spec = _parsed(given)
    _check_moves(spec)
    said = _said(spec) if isinstance(spec, Chat) else []
    seconds = _length(spec, said)
    path = _file(folder, name)
    health.wait_for_room("drawing a screen", folder_settings(folder).health)
    with locked(folder.state / "stamps/screens.lock"):
        records = _records(folder)
        record = records.screens.get(name)
        _refuse_other_files(folder, path, record)
        before = _clip_at(folder, path) if record else None
        layer = _layer(folder, spec, said, seconds)
        made_from = short_fingerprint([layer.name, MBPS], 24)
        if not (record and record.made_from == made_from and _is_as_made(path, record)):
            _save(folder, layer, spec.fps, path)
        records.screens[name] = Record(
            kind=spec.kind,
            width=spec.width,
            height=spec.height,
            seconds=seconds,
            made_from=made_from,
            size=path.stat().st_size,
            mtime_ns=path.stat().st_mtime_ns,
        )
        records.save(_records_path(folder))
    scan(folder)
    make_proxies(folder)
    if analysed(folder):
        analyse(folder)
    clip = _clip_at(folder, path)
    if clip is None:
        raise UserError(f"{path} could not be read as a clip. Fix: pmag scan")
    return Drawn(
        name=name,
        clip=clip,
        file=str(path.relative_to(folder.root)),
        width=spec.width,
        height=spec.height,
        fps=spec.fps,
        seconds=seconds,
        replaced=before if before != clip else None,
        lines=_sent_lines(said, spec.fps),
    )


def listed(folder: Folder) -> list[Listed]:
    return [
        Listed(
            name=name,
            kind=record.kind,
            clip=_clip_at(folder, _file(folder, name)),
            file=str(_file(folder, name).relative_to(folder.root)),
            width=record.width,
            height=record.height,
            seconds=record.seconds,
        )
        for name, record in _records(folder).screens.items()
    ]
