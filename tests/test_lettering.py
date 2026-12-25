import json
import shutil
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
import pytest

from pocketmagpie import fonts, lettering, reference
from pocketmagpie.reference import OnScreenText, ShotSpan, with_fonts
from pocketmagpie.scan import Video
from pocketmagpie.tools import ToolError, ffmpeg_filters

HEIGHT, WIDTH = 240, 640
WHITE = (240, 240, 240)
KNOWN_FONTS = {
    "Sans": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ],
    "Serif": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
    ],
    "Mono": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/System/Library/Fonts/Supplemental/Courier New.ttf",
    ],
}
FILES = {
    name: next((Path(each) for each in paths if Path(each).is_file()), None)
    for name, paths in KNOWN_FONTS.items()
}

Draw = Callable[[np.ndarray, np.ndarray], np.ndarray]

pytestmark = pytest.mark.skipif(
    not all(FILES.values()) or " drawtext " not in ffmpeg_filters(),
    reason="no system fonts or no drawtext",
)


def style(name: str, size: int = 100) -> fonts.Style:
    sha = name.encode().hex().ljust(64, "0")
    return fonts.Style(f"https://fonts.gstatic.com/{name}", sha, size, False)


def family(name: str, size: int = 100) -> fonts.Family:
    styles = {"Regular": style(name, size)}
    return fonts.Family("sans", [], "", "OFL 1.1", [], [], [], styles)


@pytest.fixture
def font_set(monkeypatch: pytest.MonkeyPatch) -> None:
    made = {name: family(name) for name in FILES}
    made["Gone"] = family("Gone")
    made["Huge"] = family("Huge", fonts.LARGE_BYTES + 1)
    monkeypatch.setattr(fonts, "catalogue", lambda: made)
    fonts.folder().mkdir(parents=True)
    for name in FILES:
        copy_font(name, name)


def copy_font(source: str, name: str) -> None:
    path = FILES[source]
    assert path
    shutil.copy(path, fonts.path_of(style(name)))


def file_of(name: str) -> Path:
    path = FILES[name]
    assert path
    return path


def picture(seed: int = 1) -> np.ndarray:
    coarse = np.random.default_rng(seed).integers(20, 120, (6, 6, 3), np.uint8)
    return cv2.resize(coarse, (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR)


def scaled(mask: np.ndarray) -> np.ndarray:
    smaller = cv2.resize(
        mask.astype(np.uint8) * 255, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA
    )
    return smaller > 127


def mask_of(word: str, font: str = "Serif", gap: int = 12) -> np.ndarray:
    letters = {
        letter: scaled(drawn)
        for letter, drawn in lettering.drawn_letters(
            file_of(font), sorted(set(word))
        ).items()
    }
    mask = np.zeros((HEIGHT, WIDTH), bool)
    left, tallest = 40, max(each.shape[0] for each in letters.values())
    for letter in word:
        height, width = letters[letter].shape
        bottom = 40 + tallest
        mask[bottom - height : bottom, left : left + width] = letters[letter]
        left += width + gap
    return mask


def solid(under: np.ndarray, at: np.ndarray) -> np.ndarray:
    return np.where(at[..., None], np.array(WHITE, np.uint8), under)


def inverted(under: np.ndarray, at: np.ndarray) -> np.ndarray:
    drawn = np.abs(under.astype(int) - WHITE).astype(np.uint8)
    return np.where(at[..., None], drawn, under)


def text(
    word: str, first: int = 1, stop: int = 3, at: np.ndarray | None = None
) -> OnScreenText:
    at = mask_of(word) if at is None else at
    rows, columns = np.nonzero(at)
    return OnScreenText(
        start=first / 10,
        end=stop / 10,
        text=word,
        x=(columns.min() + columns.max() + 1) / 2 / WIDTH,
        y=(rows.min() + rows.max() + 1) / 2 / HEIGHT,
        width=(columns.max() + 1 - columns.min()) / WIDTH,
        height=(rows.max() + 1 - rows.min()) / HEIGHT,
    )


def one_shot(frames: int) -> list[ShotSpan]:
    return [ShotSpan(0, frames / 10, frames / 10)]


def compared(frames: list[np.ndarray], *texts: OnScreenText) -> list[OnScreenText]:
    pictures = np.stack(frames)
    return with_fonts(
        texts,
        lambda wanted: pictures[wanted.start : wanted.stop],
        len(frames),
        10,
        fonts.downloaded(),
        one_shot(len(frames)),
    )


def named(frames: list[np.ndarray], *texts: OnScreenText) -> list[list[str]]:
    return [[each.name for each in one.fonts] for one in compared(frames, *texts)]


def shown(
    word: str, draw: Draw = solid, at: np.ndarray | None = None
) -> list[np.ndarray]:
    drawn = draw(picture(), mask_of(word) if at is None else at)
    return [picture(), drawn, drawn, picture()]


@pytest.mark.parametrize("font", list(KNOWN_FONTS))
def test_the_font_a_word_is_drawn_with_is_found_first(
    font_set: None, font: str
) -> None:
    at = mask_of("MAGPIE", font)
    [found] = named(shown("MAGPIE", at=at), text("MAGPIE", at=at))
    assert found[0] == font and len(found) == 3


def test_how_alike_the_first_font_is_is_given(font_set: None) -> None:
    [one] = compared(shown("MAGPIE"), text("MAGPIE"))
    assert one.fonts[0].alike > 0.9 > one.fonts[1].alike


def test_inverted_letters_over_a_picture_are_compared(font_set: None) -> None:
    [found] = named(shown("MAGPIE", inverted), text("MAGPIE"))
    assert found[0] == "Serif"


def test_a_word_that_follows_another_with_no_picture_between_is_compared(
    font_set: None,
) -> None:
    first, second = (
        solid(picture(), mask_of("HOUSE")),
        solid(picture(), mask_of("MAGPIE")),
    )
    [_, found] = named([first, second], text("HOUSE", 0, 1), text("MAGPIE", 1, 2))
    assert found[0] == "Serif"


def test_the_dot_of_an_i_belongs_to_its_letter(font_set: None) -> None:
    [found] = named(shown("minimal"), text("minimal"))
    assert found[0] == "Serif"


def test_punctuation_is_not_a_letter(font_set: None) -> None:
    [found] = named(
        shown("MAGPIE"), text("MAGPIE").model_copy(update={"text": "MAGPIE."})
    )
    assert found[0] == "Serif"


def test_letters_that_touch_are_not_compared(font_set: None) -> None:
    at = mask_of("MAGPIE")
    at[100:104, 40:400] = True
    assert named(shown("MAGPIE", at=at), text("MAGPIE", at=at)) == [[]]


def test_fewer_than_three_different_letters_are_not_compared(font_set: None) -> None:
    assert named(shown("NOON"), text("NOON")) == [[]]


def test_other_writing_is_not_compared(font_set: None) -> None:
    assert lettering.comparable_letters("Ωmega, 42!") == "Ωmega42"
    assert lettering.comparable_letters("abc かな") is None
    assert lettering.comparable_letters("!?") is None


def reading(
    folder: Path,
    texts: list[OnScreenText],
    monkeypatch: pytest.MonkeyPatch,
    calls: list[range] | None = None,
) -> tuple[list[OnScreenText], dict[str, str]]:
    pictures = np.stack(shown("MAGPIE"))

    def window(path: Path, video: Video, wanted: range) -> np.ndarray:
        if calls is not None:
            calls.append(wanted)
        return pictures[wanted.start : wanted.stop]

    monkeypatch.setattr(reference, "_window", window)
    parts = object.__new__(reference.Parts)
    parts.path, parts.key, parts.missing = folder / "one.mp4", "key", {}
    parts.cache = folder / "cache"
    video = Video(
        width=WIDTH,
        height=HEIGHT,
        rotation=0,
        fps=10,
        nominal_fps=10,
        start=0,
        duration=0.4,
        bit_depth=8,
        primaries=None,
        transfer=None,
        matrix=None,
    )
    return parts.fonts(texts, video, 0.2, one_shot(4)), parts.missing


def test_the_fonts_that_are_not_downloaded_are_counted(
    font_set: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    [found], missing = reading(tmp_path, [text("MAGPIE")], monkeypatch)
    assert found.fonts[0].name == "Serif"
    assert missing == {
        "fonts": "Fonts of the set not downloaded, so not compared: 1. "
        "Fix: pmag fetch-fonts"
    }


def test_the_fonts_are_kept_until_another_font_is_downloaded(
    font_set: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[range] = []
    reading(tmp_path, [text("MAGPIE")], monkeypatch, calls)
    read = len(calls)
    reading(tmp_path, [text("MAGPIE")], monkeypatch, calls)
    assert len(calls) == read
    copy_font("Sans", "Gone")
    _, missing = reading(tmp_path, [text("MAGPIE")], monkeypatch, calls)
    assert len(calls) == 2 * read and missing == {}


def test_without_drawtext_the_fonts_are_missing(
    font_set: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reference, "ffmpeg_filters", lambda: " T.C scale V->V")
    [found], missing = reading(tmp_path, [text("MAGPIE")], monkeypatch)
    assert found.fonts == [] and "drawtext" in missing["fonts"]


def test_the_fonts_are_in_the_printed_and_the_json_reading(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from pocketmagpie.cli import _print_reading

    one = text("MAGPIE", at=np.ones((HEIGHT, WIDTH), bool)).model_copy(
        update={"fonts": [lettering.Likeness(name="Serif", alike=0.91)]}
    )
    found = reference.Reading(
        name="one",
        length=1,
        width=WIDTH,
        height=HEIGHT,
        fps=10,
        shots=[],
        runs=[],
        pace=[],
        rhythm=None,
        sounds=[],
        text=[one],
        speech=[],
        loudness=[],
        storyboards=[],
        stills=0,
        motion=reference.Motion(sheets=[], every=0.5),
        missing={},
    )
    _print_reading(found, False)
    assert "Serif 0.91" in capsys.readouterr().out
    _print_reading(found, True)
    printed = json.loads(capsys.readouterr().out)
    assert printed["text"][0]["fonts"] == [{"name": "Serif", "alike": 0.91}]


def test_marks_beside_parts_with_their_corner_are_joined() -> None:
    letter = lettering.Part(0, 20, np.ones((40, 10), bool))
    taller = lettering.Part(30, 8, np.ones((30, 4), bool))
    beside = lettering.Part(0, 8, np.ones((25, 1), bool))
    mark = lettering.Part(0, 8, np.ones((8, 6), bool))

    joined = lettering._with_marks_joined([letter, taller, beside, mark])

    assert sorted(part.mask.shape[0] for part in joined) == [25, 30, 52]


def test_a_font_that_cant_be_drawn_costs_only_that_font(
    font_set: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken, drawn_letters = Path("broken.ttf"), lettering.drawn_letters

    def draw(font: Path, letters: list[str]) -> dict[str, np.ndarray]:
        if font == broken:
            raise ToolError("ffmpeg failed")
        return drawn_letters(font, letters)

    monkeypatch.setattr(lettering, "drawn_letters", draw)
    word = [(letter, mask_of(letter)[40:110, 40:100]) for letter in "MAG"]

    [found] = lettering.closest_fonts(
        [[word]], {"Broken": broken, "Serif": file_of("Serif")}
    )

    assert [each.name for each in found] == ["Serif"]
