from pathlib import Path

import pytest

from pocketmagpie.layers import screen

PLAIN_FONTS = [
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
]
SERIF_FONTS = [
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
    Path("/System/Library/Fonts/Supplemental/Times New Roman.ttf"),
]


def stand_in(monkeypatch: pytest.MonkeyPatch, or_skip: bool = True) -> None:
    """The set's fonts are downloaded, so tests draw with a font of the computer."""
    plain = next((each for each in PLAIN_FONTS if each.is_file()), None)
    serif = next((each for each in SERIF_FONTS if each.is_file()), None)
    if not plain or not serif:
        if or_skip:
            pytest.skip("no system fonts")
        return
    monkeypatch.setattr(
        screen, "font_file", lambda name: serif if name == "Caveat" else plain
    )
