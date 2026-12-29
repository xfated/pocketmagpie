import json
import os
import re
import shutil
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

from pocketmagpie import fonts as font_set
from pocketmagpie import text_engine
from pocketmagpie.layers import made_by_one_thread
from pocketmagpie.machine_budget import room_for
from pocketmagpie.state import UserError, refuse_links, short_fingerprint
from pocketmagpie.tools import frame_rate, required_tools, run_program, run_tool

PAGE = Path(__file__).with_name("text.html")
TILT_PAGE = Path(__file__).with_name("tilt.js")
ROLL_PAGE = Path(__file__).with_name("roll.js")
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
# One render, with its browser and ffmpeg, took up to 750 MB.
BYTES_AN_ENGINE_RENDER = 800 * 1024**2
PROCESSORS_AN_ENGINE_RENDER = 2
# Keeps the words from ending the script or starting an entity in the page.
SCRIPT_ESCAPES = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026"}
ANY_POINT_SIZE = 12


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


def _with_the_script_it_needs(
    settings: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    if any(settings.get(name) for name in TILTING):
        return settings, TILT_PAGE.read_text()
    unused = {*TILTING, "perspective", "depth_colour"}
    used = {k: v for k, v in settings.items() if k not in unused}
    return used, ROLL_PAGE.read_text() if settings.get("roll") else ""


def page(settings: dict[str, Any], width: int, height: int, fps: float, n: int) -> str:
    fonts = _fonts_of(settings)
    families = [f"pmag-text-{index}" for index in range(len(fonts))]
    settings, script = _with_the_script_it_needs(settings)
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
        "TILT": script,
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
    made = short_fingerprint([html, text_engine.VERSION], 24)
    output = cache / f"{name}-{made}.mov"
    with made_by_one_thread(output) as is_made:
        if not is_made:
            _draw_page(html, beside_the_page, fps, n, output)
    return output


def _draw_page(
    html: str, beside_the_page: list[Path], fps: float, n: int, output: Path
) -> None:
    cache = output.parent
    refuse_links(output)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="work-", dir=cache) as made_in:
        work = Path(made_in)
        (work / "index.html").write_text(html)
        for file in beside_the_page:
            shutil.copyfile(file, work / file.name)
        with room_for(BYTES_AN_ENGINE_RENDER, PROCESSORS_AN_ENGINE_RENDER):
            _render(work, frame_rate(fps), cache / "engine")
            _check(work / "layer.mov", n)
        (work / "layer.mov").replace(output)


# HyperFrames looks for ffmpeg on the PATH and a few common folders, never in
# Homebrew's keg-only ffmpeg-full, which is where just setup installs it.
def _render(work: Path, fps: Fraction, engine: Path) -> None:
    media = required_tools("ffmpeg", "ffprobe")
    node, launcher, browser = text_engine.tools()
    engine.mkdir(exist_ok=True)
    command: list[str | Path] = [node, launcher, "render", work, "--format", "mov"]
    command += ["--fps", str(fps), "-o", work / "layer.mov", "--quiet", "--no-wait"]
    env = {
        **os.environ,
        **text_engine.REPORTS_AND_UPDATES_OFF,
        # It refuses a second render of the same user, but here each waits for room.
        "HYPERFRAMES_RENDER_LOCK": "off",
        "HYPERFRAMES_CACHE_DIR": str(engine),
        "NODE_COMPILE_CACHE": str(text_engine.compiled_code_folder()),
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
