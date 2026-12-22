import json
import os
import pwd
import re
import sys
import types

import numpy as np
import pytest
from helpers import PRORES_4444, script
from typer.testing import CliRunner

from pocketmagpie import effects
from pocketmagpie.cli import app
from pocketmagpie.layers import text as drawing
from pocketmagpie.state import Config, UserError, config_path
from pocketmagpie.tools import find_tool, run_tool

TITLE = {
    "words": "Hi",
    "font": "Helvetica",
    "size": 0.1,
    "colour": "white",
    "in_time": 0.5,
    "out_time": 0.5,
    "from_y": 0.1,
    "to_y": -0.1,
}


def configure(tmp_path, **parts):
    node = script(tmp_path / "node", "echo v22.19.0")
    found = {
        "node": node,
        "launcher": script(tmp_path / "launcher", ""),
        "browser": script(tmp_path / "browser", ""),
    } | parts
    Config(**{f"graphics_{key}": path for key, path in found.items()}).save(
        config_path()
    )
    return found


def test_the_parts_for_drawing_are_found_or_named(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(UserError, match="needs launcher.*graphics_launcher"):
        drawing.tools()
    found = configure(tmp_path)
    assert drawing.tools() == (found["node"], found["launcher"], found["browser"])
    old = script(tmp_path / "old", "echo v22.18.9")
    configure(tmp_path, node=old)
    with pytest.raises(UserError, match="Node 22.18 is too old.*22.19.*graphics_node"):
        drawing.tools()
    configure(tmp_path, browser=tmp_path / "missing")
    with pytest.raises(UserError, match="needs browser.*graphics_browser"):
        drawing.tools()


def test_the_parts_are_found_where_they_usually_are(tmp_path, monkeypatch):
    home = tmp_path / "home"
    plugin = home / f".claude/plugins/cache/hyperframes/hyperframes/{drawing.VERSION}"
    shell = home / ".cache/hyperframes/chrome/chrome-headless-shell/1/mac"
    paths = [
        plugin / "hyperframes/scripts/plugin-cli.mjs",
        shell / "chrome-headless-shell",
        tmp_path / "bin/node",
    ]
    for path in paths:
        path.parent.mkdir(parents=True)
        script(path, "echo v22.19.0")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    node, launcher, browser = drawing.tools()
    assert (launcher, browser, node) == tuple(paths)


def test_a_layer_is_drawn_by_the_launcher_once_and_checked(tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    monkeypatch.setenv("SEEN", str(seen))
    monkeypatch.setattr(drawing, "installed_font", lambda name: (name, name))
    monkeypatch.setattr("pocketmagpie.tools._remote", lambda root, exempt: [])
    draw = (
        f'echo "$@" > "$SEEN"; env >> "$SEEN"; exec {find_tool("ffmpeg")} -v error '
        '-f lavfi -i "color=c=black@0:s=16x16:r=30,format=yuva444p" -frames:v 3 '
        f'{" ".join(PRORES_4444)} "$3/layer.mov"'
    )
    node = script(
        tmp_path / "n", f'[ "$1" = --version ] && echo v22.19.0 && exit\n{draw}'
    )
    found = configure(tmp_path, node=node)
    cache = tmp_path / "cache"
    settings = effects.check("text", TITLE)
    made = drawing.layer(settings, (16, 16), 30, 3, cache)
    assert re.fullmatch(r"text-[0-9a-f]{24}", made.stem)
    work = f"{cache}/work-{made.stem[5:]}"
    words = seen.read_text().split("\n")
    launcher = found["launcher"]
    assert (
        words[0]
        == f"{launcher} render {work} --format mov --fps 30 -o {work}/layer.mov --quiet --no-wait"
    )
    for name in ["NO_TELEMETRY", "NO_UPDATE_CHECK", "NO_AUTO_INSTALL"]:
        assert f"HYPERFRAMES_{name}=1" in words
    assert "DO_NOT_TRACK=1" in words
    assert f"HYPERFRAMES_CACHE_DIR={cache}/engine" in words
    assert f"HYPERFRAMES_BROWSER_PATH={found['browser']}" in words
    assert [f.name for f in cache.iterdir() if f.name != "engine"] == [made.name]
    seen.unlink()
    assert drawing.layer(settings, (16, 16), 30, 3, cache) == made
    assert not seen.exists()
    with pytest.raises(UserError, match="layer is wrong.*Expected 4 frames"):
        drawing.layer(settings, (16, 16), 30, 4, cache)
    assert not list(cache.glob("work-*"))


def test_what_a_stopped_run_left_behind_is_cleared_before_drawing(
    tmp_path, drawn, monkeypatch
):
    monkeypatch.setattr(
        drawing, "short_fingerprint", lambda value, length: "f" * length
    )
    left = tmp_path / f"work-{'f' * 24}"
    left.mkdir()
    (left / "old.txt").write_text("left by a run that was stopped")
    drawing.layer(effects.check("text", TITLE), (16, 16), 30, 3, tmp_path)
    assert not left.exists()


def test_fonts_are_listed_by_name(monkeypatch):
    seen = []

    def names(find):
        seen.append(find)
        return ["Didot", "Zapfino"]

    monkeypatch.setattr(drawing, "font_names", names)
    out = CliRunner().invoke(app, ["fonts", "--json", "o"])
    assert json.loads(out.stdout) == {"fonts": ["Didot", "Zapfino"]}
    assert seen == ["o"]
    assert CliRunner().invoke(app, ["fonts"]).stdout == "Didot\nZapfino\n"
    monkeypatch.setattr(drawing, "font_names", lambda find: [])
    assert "No font has that" in CliRunner().invoke(app, ["fonts", "x"]).stdout


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"font": "Nope"}, "'Nope' is not an installed font.*pmag fonts"),
        ({"fonts": ["Nope"]}, "'Nope' is not an installed font.*pmag fonts"),
        ({"words": "  \n "}, "only spaces"),
    ],
)
def test_settings_that_cannot_be_drawn_are_refused(monkeypatch, change, message):
    def installed(name):
        if name == "Nope":
            raise UserError(f"{name!r} is not an installed font. Fix: pmag fonts")
        return name, name

    monkeypatch.setattr(drawing, "installed_font", installed)
    with pytest.raises(ValueError, match=message):
        effects.check("text", {**TITLE, **change})


def test_a_font_name_cannot_leave_the_style(monkeypatch, drawn):
    settings = effects.check("text", TITLE)
    monkeypatch.setattr(drawing, "installed_font", lambda name: ('A"</style>', "B"))
    html = drawing.page(settings, 8, 8, 30, 3)
    assert html.count("</style>") == 1
    assert r'local("A\22 \3c /style\3e "), local("B")' in html


class Font:
    def __init__(self, shown, name):
        self.shown, self.name = shown, name

    def displayName(self):
        return self.shown

    def fontName(self):
        return self.name


FONTS = {
    "Helvetica-Bold": Font("Helvetica Bold", "Helvetica-Bold"),
    "Didot": Font("Didot", "Didot"),
    "Zapfino": Font("Zapfino", "Zapfino"),
}


@pytest.fixture
def appkit(monkeypatch):
    class NSFont:
        @staticmethod
        def fontWithName_size_(name, size):
            assert size > 0
            return FONTS.get(name, Font("Anything", "Anything"))

    class Manager:
        def availableFonts(self):
            return list(FONTS)

    class NSFontManager:
        @staticmethod
        def sharedFontManager():
            return Manager()

    module = types.ModuleType("AppKit")
    module.NSFont, module.NSFontManager = NSFont, NSFontManager
    monkeypatch.setitem(sys.modules, "AppKit", module)


def test_installed_fonts_are_found_by_name_and_listed(appkit):
    assert drawing.installed_font("Helvetica-Bold") == (
        "Helvetica Bold",
        "Helvetica-Bold",
    )
    assert drawing.font_names("D") == ["Didot", "Helvetica Bold"]
    assert drawing.font_names() == ["Didot", "Helvetica Bold", "Zapfino"]
    for wrong in ['"; x', "", "x" * 81]:
        with pytest.raises(UserError, match="is not an installed font.*pmag fonts"):
            drawing.installed_font(wrong)


def test_a_title_is_drawn_for_real_with_a_fade_a_hold_and_a_slide(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", pwd.getpwuid(os.getuid()).pw_dir)
    try:
        drawing.tools()
        drawing.installed_font("Helvetica")
    except (UserError, ImportError) as error:
        pytest.skip(str(error))
    settings = effects.check("text", TITLE)
    made = drawing.layer(settings, (180, 320), 30, 45, tmp_path)
    raw = run_tool("ffmpeg", "-i", made, "-f", "rawvideo", "-pix_fmt", "rgba")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 320, 180, 4)
    assert len(frames) == 45
    covered = (frames[..., 3] > 128).sum(axis=(1, 2))
    assert covered[0] == 0
    assert frames[-1][..., 3].max() <= 2
    assert covered[22] > 150
    white = frames[22][frames[22][..., 3] == 255][:, :3]
    assert white.min() > 250
    assert not list(tmp_path.glob("work-*"))
    assert drawing.layer(settings, (180, 320), 30, 45, tmp_path) == made


def test_the_engine_is_told_where_ffmpeg_and_ffprobe_are(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr("pocketmagpie.tools.find_tool", lambda name: f"/keg/bin/{name}")
    monkeypatch.setattr(
        drawing,
        "tools",
        lambda: drawing.Tools(tmp_path / "node", tmp_path / "cli", tmp_path / "chrome"),
    )
    monkeypatch.setattr(
        drawing, "run_program", lambda command, **kwargs: seen.update(kwargs)
    )
    drawing._render(tmp_path, 30, tmp_path / "engine")
    assert seen["env"]["HYPERFRAMES_FFMPEG_PATH"] == "/keg/bin/ffmpeg"
    assert seen["env"]["HYPERFRAMES_FFPROBE_PATH"] == "/keg/bin/ffprobe"
    assert seen["while_working"]
