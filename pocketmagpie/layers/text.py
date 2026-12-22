import json
import os
import re
import shutil
from fractions import Fraction
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie import fonts as font_set
from pocketmagpie.state import UserError, config, refuse_links, short_fingerprint
from pocketmagpie.tools import (
    frame_rate,
    node_version,
    required_tools,
    run_program,
    run_tool,
)

VERSION = "0.10.46"  # The one that was measured. Updates are reviewed first.
NODE_FROM = (22, 19)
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
# Chrome itself calls Google while it runs, so only the headless shell is used.
BROWSERS = ".cache/hyperframes/chrome/chrome-headless-shell/*/*/chrome-headless-shell"
FONT_NAME = re.compile(r"^[\w .\-]{1,80}$")
MOST_SECONDS_WITHOUT_WORK = 180
OFF = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "HYPERFRAMES_NO_AUTO_INSTALL": "1",
}
# Keeps the words from ending the script or starting an entity in the page.
SCRIPT_ESCAPES = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026"}
ANY_POINT_SIZE = 12


class Tools(NamedTuple):
    node: Path
    launcher: Path
    browser: Path


def tools() -> Tools:
    saved = config()
    plugins = Path.home() / ".claude/plugins/cache/hyperframes/hyperframes"
    which = shutil.which("node")
    browsers = sorted(Path.home().glob(BROWSERS))
    launcher = saved.graphics_launcher or (
        plugins / VERSION / "hyperframes/scripts/plugin-cli.mjs"
    )
    node = saved.graphics_node or (Path(which) if which else None)
    browser = saved.graphics_browser or (browsers[-1] if browsers else None)
    for key, path in [
        ("graphics_launcher", launcher),
        ("graphics_node", node),
        ("graphics_browser", browser),
    ]:
        if path is None or not path.is_file():
            raise UserError(
                f"Drawing text needs {key.removeprefix('graphics_')}, which is "
                f"missing. Fix: put its path as {key} in ~/.pocketmagpie/config.json"
            )
    assert node and browser
    if (now := node_version(node)) < NODE_FROM:
        raise UserError(
            f"Node {now[0]}.{now[1]} is too old for drawing text, which needs "
            f"{NODE_FROM[0]}.{NODE_FROM[1]} or newer. Fix: put a newer one as "
            "graphics_node in ~/.pocketmagpie/config.json"
        )
    return Tools(node=node, launcher=launcher, browser=browser)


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


def script_safe(settings: dict[str, Any]) -> str:
    data = json.dumps(settings)
    for char, escaped in SCRIPT_ESCAPES.items():
        data = data.replace(char, escaped)
    return data


def filled_template(template: str, values: dict[str, str]) -> str:
    return re.sub(r"__([A-Z]+)__", lambda found: values[found[1]], template)


def font_face_source(font: str) -> str:
    if file := font_set.file_of(font):
        return f'url("{file.name}")'
    names = dict.fromkeys(installed_font(font))
    return ", ".join(f'local("{_css_string(name)}")' for name in names)


def font_face(family: str, font: str) -> str:
    source = font_face_source(font)
    return f'@font-face {{ font-family: "{family}"; src: {source}; }}'


def _fonts_of(settings: dict[str, Any]) -> list[str]:
    return [settings["font"], *settings["fonts"]]


def set_font_files(fonts: list[str]) -> list[Path]:
    return [file for font in fonts if (file := font_set.file_of(font))]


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
            font_face(family, font)
            for family, font in zip(families, fonts, strict=True)
        ),
        "WIDTH": str(width),
        "HEIGHT": str(height),
        "FPS": f"{fps:.6f}",
        "DURATION": f"{n / fps:.6f}",
        "LAST": f"{(n - 1) / fps:.6f}",
        "SETTINGS": script_safe({**settings, "families": families}),
        "TILT": tilting,
    }
    return filled_template(PAGE.read_text(), values)


def layer(
    settings: dict[str, Any], size: tuple[int, int], fps: float, n: int, cache: Path
) -> Path:
    html = page(settings, *size, fps, n)
    files = set_font_files(_fonts_of(settings))
    return drawn_page(html, files, fps, n, cache, "text")


def drawn_page(
    html: str,
    beside_the_page: list[Path],
    fps: float,
    n: int,
    cache: Path,
    name: str,
) -> Path:
    made = short_fingerprint([html, VERSION], 24)
    output = cache / f"{name}-{made}.mov"
    if output.exists():
        return output
    refuse_links(output)
    work = cache / f"work-{made}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        (work / "index.html").write_text(html)
        for file in beside_the_page:
            shutil.copyfile(file, work / file.name)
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
