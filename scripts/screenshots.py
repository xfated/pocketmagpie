import hashlib
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import NamedTuple
from unittest.mock import patch
from urllib.request import Request, urlopen

from playwright.sync_api import Browser, Page, ViewportSize, sync_playwright
from typer.testing import CliRunner

from pocketmagpie import server
from pocketmagpie.cli import app
from pocketmagpie.tools import find_tool

OUT = Path(__file__).parents[1] / "docs/screenshots"
CACHE = Path.home() / ".cache/pocketmagpie-screenshots"
TABS = ["home", "review", "exports", "details", "activity"]
VIEWPORT: ViewportSize = {"width": 1280, "height": 860}
CLIP_SECONDS = 8
DOWNLOAD_SECONDS = 300
SONG_SECONDS = 32
BEAT_SECONDS = 0.5
REEL_SECONDS = 16
DEMO_FPS = 12
DEMO_WIDTH = 720
SETTLE_MS = 2500
PEXELS = "https://videos.pexels.com/video-files"


class Stock(NamedTuple):
    video: str
    file: str
    sha256_start: str


# Free to use under the Pexels licence (https://www.pexels.com/license/). Each page is
# https://www.pexels.com/video/<id>/.
STOCK = [
    Stock(
        "15422498",
        "15422498-hd_1920_1080_24fps.mp4",
        "e49359dc2d46e724739126236f9ec563",
    ),
    Stock(
        "28267635", "12344963_1920_1080_25fps.mp4", "c034917f2210aa76ab4ca19415cecab2"
    ),
    Stock(
        "18206418",
        "18206418-hd_1920_1080_24fps.mp4",
        "db979e099f424c8819aa1c2dad7c06a5",
    ),
    Stock(
        "12976585",
        "12976585-hd_1920_1080_30fps.mp4",
        "d97f8ad9d940880ce4d19e09bf8c7516",
    ),
    Stock(
        "18132576",
        "18132576-hd_1920_1080_30fps.mp4",
        "d2463576041f4d2934ee8f91845a0fd2",
    ),
    Stock(
        "7815657", "7815657-uhd_3840_2160_25fps.mp4", "1e61263be46ca125db32601a36f60f2c"
    ),
    Stock(
        "4763911", "4763911-uhd_3840_2160_24fps.mp4", "01743d290d8b9bad5dc61fa4ddeda4cb"
    ),
]
DRUM_AND_PAD = (
    "aevalsrc='0.6*sin(2*PI*55*t)*exp(-18*mod(t,0.5))"
    "+0.15*sin(2*PI*220*t)*(0.5+0.5*sin(2*PI*0.25*t))"
    "+0.1*sin(2*PI*330*t)*exp(-6*mod(t+0.25,0.5))'"
)
TITLE_FONT = "'Avenir Next', 'Helvetica Neue', Inter, sans-serif"
SHADOW = "text-shadow: 0 0 6px rgba(0,0,0,0.5), 0 2px 28px rgba(0,0,0,0.5)"
PICTURES = {
    "title": (
        f'<div style="font: 200 120px {TITLE_FONT}; letter-spacing: 0.45em;'
        f' color: white; {SHADOW}; padding: 40px 80px">THE RIDGE</div>'
    ),
    "wordmark": (
        f'<div style="font: 500 44px {TITLE_FONT}; letter-spacing: 0.3em;'
        f' color: white; {SHADOW}; padding: 20px 60px">POCKETMAGPIE</div>'
    ),
    "bar": '<div style="width: 1920px; height: 138px; background: black"></div>',
}
SEEK = """async seconds => {
    const video = document.querySelector('#draft');
    while (video.readyState < 1) await new Promise(wait => setTimeout(wait, 50));
    await new Promise(done => {
        video.addEventListener('seeked', () => requestAnimationFrame(done), { once: true });
        video.currentTime = seconds;
    });
}"""


def ffmpeg(*args: str) -> None:
    tool = find_tool("ffmpeg")
    if tool is None:
        raise SystemExit("ffmpeg is missing. Fix: just setup")
    subprocess.run([tool, "-v", "error", "-y", *args], check=True)


def download(stock: Stock, path: Path) -> None:
    part = path.with_suffix(".part")
    # Pexels refuses Python's own User-Agent.
    url = f"{PEXELS}/{stock.video}/{stock.file}"
    request = Request(url, headers={"User-Agent": "pocketmagpie-screenshots"})
    with urlopen(request, timeout=DOWNLOAD_SECONDS) as reply:
        part.write_bytes(reply.read())
    if not hashlib.sha256(part.read_bytes()).hexdigest().startswith(stock.sha256_start):
        part.unlink()
        raise SystemExit(
            f"Pexels video {stock.video} has changed since it was checked."
        )
    part.rename(path)


def stock_clip(stock: Stock) -> Path:
    path = CACHE / stock.file
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        download(stock, path)
    return path


def make_clips(folder: Path) -> None:
    for number, stock in enumerate(STOCK, 1):
        taken = f"2027-03-04T{7 + number:02}:00:00Z"
        ffmpeg(
            *(
                "-i",
                str(stock_clip(stock)),
                "-t",
                str(CLIP_SECONDS),
                "-an",
                "-map_metadata",
                "-1",
            ),
            *("-vf", "scale=1920:1080", "-c:v", "libx264", "-crf", "20"),
            *("-metadata", f"creation_time={taken}", str(folder / f"C{number:04}.mp4")),
        )


def make_song(path: Path) -> None:
    source = f"{DRUM_AND_PAD}:s=48000:d={SONG_SECONDS}"
    ffmpeg("-f", "lavfi", "-i", source, "-c:a", "flac", str(path))


def make_pictures(browser: Browser, folder: Path) -> None:
    page = browser.new_page()
    for name, html in PICTURES.items():
        page.set_content(
            f'<body style="margin: 0; display: inline-block; white-space: nowrap">{html}</body>'
        )
        picture = folder / f"{name}.png"
        page.locator("body > div").screenshot(path=picture, omit_background=True)
        pmag("pictures", "add", str(picture))
    page.close()


def fixed_beats(_: object) -> tuple[list[float], list[float]]:
    beats = [n * BEAT_SECONDS for n in range(int(SONG_SECONDS / BEAT_SECONDS))]
    return beats, beats[::4]


def no_subjects(_: object) -> list[object]:
    return []


def pmag(*args: str, actor: str = "you-terminal", exit_code: int = 0) -> None:
    result = CliRunner().invoke(app, list(args), env={"PMAG_ACTOR": actor})
    if result.exit_code != exit_code:
        raise SystemExit(f"pmag {' '.join(args)} failed:\n{result.output}")


def shot(
    clip: str, start: float, until: str, why: str, **then: object
) -> dict[str, object]:
    return {"clip": clip, "in": start, "until": until, "why": why} | (
        {"then": then} if then else {}
    )


def overlay(
    picture: str, start: float, end: float, **settings: object
) -> dict[str, object]:
    return {
        "effect": "overlay",
        "from": start,
        "to": end,
        "settings": {"picture": picture} | settings,
    }


def cinematic_edit() -> dict[str, object]:
    wipe = {"matte": {"matte": "wipe", "settings": {"angle": 0}}, "soft": 0.3}
    circle = {"matte": {"matte": "shape", "settings": {"shape": "circle"}}, "soft": 0.2}
    title_drift = [{"at": 0.8, "value": 0.47}, {"at": 3.6, "value": 0.44}]
    wordmark_drift = [{"at": 12.6, "value": 0.52}, {"at": 15.0, "value": 0.5}]
    return {
        "clips": [
            shot(
                "c007",
                1.0,
                "8b",
                "opens above the clouds",
                transition="mix",
                length=1.0,
            ),
            shot(
                "c005",
                1.5,
                "12b",
                "the lake from the rim",
                transition="dip",
                length=0.5,
            ),
            shot("c002", 1.0, "16b", "the climb starts on the drop"),
            shot("c001", 1.0, "18b", "close and in step"),
            shot(
                "c004",
                2.0,
                "20b",
                "the group on the trail",
                transition="reveal",
                length=0.5,
                settings=wipe,
            ),
            shot(
                "c003",
                1.5,
                "24b",
                "one walker against the sky",
                transition="reveal",
                length=0.75,
                settings=circle,
            ),
            shot(
                "c006",
                1.0,
                "32b",
                "the summit, held long",
                transition="dip",
                length=1.0,
            ),
        ],
        "effects": [
            {"effect": "fade", "from": 0, "to": 1.0, "settings": {"way": "in"}},
            overlay("bar", 0, REEL_SECONDS, y=0.064, width=1.0),
            overlay("bar", 0, REEL_SECONDS, y=0.936, width=1.0),
            overlay(
                "title", 0.8, 3.6, width=0.62, fade_in=0.8, fade_out=0.6, y=title_drift
            ),
            overlay(
                "wordmark",
                12.6,
                15.0,
                width=0.3,
                fade_in=0.6,
                fade_out=0.8,
                y=wordmark_drift,
            ),
        ],
    }


def build_project(browser: Browser, folder: Path, song: Path) -> Path:
    pmag("open", str(folder))
    pmag(
        *("make-reel", "--song", str(song), "--vibe", "cinematic"),
        *("--length", str(REEL_SECONDS), "--formats", "landscape_1080"),
    )
    make_pictures(browser, folder.parent)
    pmag("build", json.dumps(cinematic_edit()), actor="claude")
    pmag("render", actor="claude")
    pmag("render", "--final")
    [reel] = (folder / "Exports").glob("*.mp4")
    pmag("edit", "look", "muted_film", "--strength", "0.7", actor="claude")
    pmag("render", actor="claude")
    pmag("render", "--final", actor="claude", exit_code=4)
    return reel


def make_reel(folder: Path, song: Path) -> Path:
    # The beat model needs weights that may not be downloaded.
    # Vision exists only on macOS.
    with (
        patch("pocketmagpie.song.find_beats", fixed_beats),
        patch("pocketmagpie.analyse.find_subjects", no_subjects),
        sync_playwright() as playwright,
    ):
        chrome = playwright.chromium.launch(channel="chrome")
        reel = build_project(chrome, folder, song)
        chrome.close()
    return reel


def reel_to_webp(reel: Path) -> None:
    ffmpeg(
        *(
            "-i",
            str(reel),
            "-vf",
            f"fps={DEMO_FPS},scale={DEMO_WIDTH}:-1:flags=lanczos",
        ),
        *("-c:v", "libwebp_anim", "-quality", "60", "-compression_level", "6"),
        *("-loop", "0", str(OUT / "demo.webp")),
    )


def screenshot_tabs(page: Page, address: str, scheme: str) -> None:
    page.goto(f"http://{address}/#key=key")
    for tab in TABS:
        page.goto(f"http://{address}/#{tab}")
        page.wait_for_timeout(SETTLE_MS)
        if tab == "review":
            page.evaluate(SEEK, 1.6)
        page.screenshot(path=OUT / f"{tab}-{scheme}.png", full_page=tab == "review")
        if tab == "home":
            page.get_by_role("button", name="Look and decide…").click()
            page.wait_for_timeout(SETTLE_MS)
            page.screenshot(path=OUT / f"approve-{scheme}.png")
            page.keyboard.press("Escape")


def screenshot_app(address: str) -> None:
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome")
        for scheme in ("light", "dark"):
            context = chrome.new_context(
                viewport=VIEWPORT, device_scale_factor=2, color_scheme=scheme
            )
            screenshot_tabs(context.new_page(), address, scheme)
            context.close()
        chrome.close()


def main() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        # macOS gives /var/folders/..., which resolves to /private/var/folders/...
        home = str(Path(temporary).resolve())
        os.environ["HOME"] = home
        folder = Path(home) / "Movies/The ridge"
        folder.mkdir(parents=True)
        song = Path(home) / "Music/Morning run.flac"
        song.parent.mkdir()
        make_clips(folder)
        make_song(song)
        reel = make_reel(folder, song)
        OUT.mkdir(parents=True, exist_ok=True)
        reel_to_webp(reel)
        listener = server.listen(0)
        running = server.create(listener, "key")
        thread = threading.Thread(target=running.run, args=[[listener]])
        thread.start()
        try:
            screenshot_app(server.address(listener))
        finally:
            running.should_exit = True
            thread.join()


if __name__ == "__main__":
    main()
