import json
import os
import re
import shutil
from fractions import Fraction
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie import fonts as font_set
from pocketmagpie.state import UserError, config, refuse_links, short_fingerprint
from pocketmagpie.text_engine import (
    FIX_FETCH,
    OFF,
    VERSION,
    fetched_launcher,
    found_browser,
    required_part,
    usable_node,
)
from pocketmagpie.tools import frame_rate, required_tools, run_program, run_tool

PAGE = Path(__file__).with_name("text.html")
TILT_PAGE = Path(__file__).with_name("tilt.js")
TILTING = (
    "tilt_x",
    "tilt_y",
    "from_tilt_x",
    "from_tilt_y",
    "to_tilt_x",
    "to_tilt_y",
    "depth",
)
FONT_NAME = re.compile(r"^[\w .\-]{1,80}$")
MOST_SECONDS_WITHOUT_WORK = 180
# Keeps the words from ending the script or starting an entity in the page.
SCRIPT_ESCAPES = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026"}
ANY_POINT_SIZE = 12


class Tools(NamedTuple):
    node: Path
    launcher: Path
    browser: Path


def tools() -> Tools:
    launcher = required_part("launcher", _found_launcher(), FIX_FETCH)
    node = usable_node()
    browser = required_part("browser", found_browser(), FIX_FETCH)
    return Tools(node=node, launcher=launcher, browser=browser)


def _found_launcher() -> Path:
    if configured := config().graphics_launcher:
        return configured
    if (fetched := fetched_launcher()).is_file():
        return fetched
    plugins = Path.home() / ".claude/plugins/cache/hyperframes/hyperframes"
    return plugins / VERSION / "hyperframes/scripts/plugin-cli.mjs"


def _appkit_font(name: str) -> Any:
    try:
        from AppKit import NSFont  # Slow to load, so only when a font is checked.
    except ImportError:
        return None
    return NSFont.fontWithName_size_(name, ANY_POINT_SIZE)


def installed_font(name: str) -> tuple[str, str]:
    found = _appkit_font(name) if FONT_NAME.match(name) else None
    if found is None:
        raise UserError(f"{name!r} is not an installed font. Fix: pmag fonts")
    return str(found.displayName()), str(found.fontName())


def font_names(find: str = "") -> list[str]:
    try:
        from AppKit import NSFont, NSFontManager
    except ImportError:
        return []

    every = NSFontManager.sharedFontManager().availableFonts()
    names = {
        str(NSFont.fontWithName_size_(n, ANY_POINT_SIZE).displayName()) for n in every
    }
    return sorted(name for name in names if find.lower() in name.lower())


def _css_string(name: str) -> str:
    return re.sub(r'[\\"<>&\n]', lambda found: f"\\{ord(found[0]):x} ", name)


def _script_safe(settings: dict[str, Any]) -> str:
    data = json.dumps(settings)
    for char, escaped in SCRIPT_ESCAPES.items():
        data = data.replace(char, escaped)
    return data


def _filled(template: str, values: dict[str, str]) -> str:
    return re.sub(r"__([A-Z]+)__", lambda found: values[found[1]], template)


def font_face_source(font: str) -> str:
    if file := font_set.file_of(font):
        return f'url("{file.name}")'
    names = dict.fromkeys(installed_font(font))
    return ", ".join(f'local("{_css_string(name)}")' for name in names)


def _font_face(family: str, font: str) -> str:
    source = font_face_source(font)
    return f'@font-face {{ font-family: "{family}"; src: {source}; }}'


def _fonts_of(settings: dict[str, Any]) -> list[str]:
    return [settings["font"], *settings["fonts"]]


def _copy_set_fonts(settings: dict[str, Any], folder: Path) -> None:
    for font in _fonts_of(settings):
        if file := font_set.file_of(font):
            shutil.copyfile(file, folder / file.name)


def _without_unused_tilt(settings: dict[str, Any]) -> tuple[dict[str, Any], str]:
    if any(settings.get(name) for name in TILTING):
        return settings, TILT_PAGE.read_text()
    unused = {*TILTING, "perspective", "depth_colour"}
    return {k: v for k, v in settings.items() if k not in unused}, ""


def page(settings: dict[str, Any], width: int, height: int, fps: float, n: int) -> str:
    fonts = _fonts_of(settings)
    families = [f"pmag-text-{index}" for index in range(len(fonts))]
    settings, tilting = _without_unused_tilt(settings)
    values = {
        "FONTFACES": "\n".join(
            _font_face(family, font)
            for family, font in zip(families, fonts, strict=True)
        ),
        "WIDTH": str(width),
        "HEIGHT": str(height),
        "FPS": f"{fps:.6f}",
        "DURATION": f"{n / fps:.6f}",
        "LAST": f"{(n - 1) / fps:.6f}",
        "SETTINGS": _script_safe({**settings, "families": families}),
        "TILT": tilting,
    }
    return _filled(PAGE.read_text(), values)


def layer(
    settings: dict[str, Any], size: tuple[int, int], fps: float, n: int, cache: Path
) -> Path:
    html = page(settings, *size, fps, n)
    made = short_fingerprint([html, VERSION], 24)
    output = cache / f"text-{made}.mov"
    if output.exists():
        return output
    refuse_links(output)
    work = cache / f"work-{made}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        (work / "index.html").write_text(html)
        _copy_set_fonts(settings, work)
        _render(work, frame_rate(fps), cache / "engine")
        _check(work / "layer.mov", n)
        (work / "layer.mov").replace(output)
    finally:
        shutil.rmtree(work)
    return output


# HyperFrames looks for ffmpeg on the PATH and a few common folders, never in
# Homebrew's keg-only ffmpeg-full, which is where just setup installs it.
def _render(work: Path, fps: Fraction, engine: Path) -> None:
    media = required_tools("ffmpeg", "ffprobe")
    node, launcher, browser = tools()
    engine.mkdir(exist_ok=True)
    command: list[str | Path] = [node, launcher, "render", work, "--format", "mov"]
    command += ["--fps", str(fps), "-o", work / "layer.mov", "--quiet", "--no-wait"]
    env = {
        **os.environ,
        **OFF,
        "HYPERFRAMES_CACHE_DIR": str(engine),
        "HYPERFRAMES_BROWSER_PATH": str(browser),
        "HYPERFRAMES_FFMPEG_PATH": media["ffmpeg"],
        "HYPERFRAMES_FFPROBE_PATH": media["ffprobe"],
    }
    run_program(
        command,
        env=env,
        cwd=work,
        timeout=MOST_SECONDS_WITHOUT_WORK,
        what="text layer",
        failure="could not be drawn",
        exempt_launcher="npm exec ",
        while_working=True,
    )


def _check(file: Path, n: int) -> None:
    shown = run_tool(
        "ffprobe",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=nb_frames,pix_fmt",
        "-of",
        "json",
        file,
    )
    [stream] = json.loads(shown)["streams"]
    if int(stream["nb_frames"]) != n or not stream["pix_fmt"].startswith("yuva"):
        raise UserError(
            f"The text layer is wrong: it has {stream}. Expected {n} frames."
        )
