"""Remake the README's screenshots and demo from made-up clips, never from real footage."""

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import Page, ViewportSize, sync_playwright
from typer.testing import CliRunner

from pocketmagpie import server
from pocketmagpie.cli import app
from pocketmagpie.tools import find_tool

OUT = Path(__file__).parents[1] / "docs/screenshots"
TABS = ["home", "review", "exports", "details", "activity"]
VIEWPORT: ViewportSize = {"width": 1280, "height": 860}
CLIP_SECONDS = 5
SONG_SECONDS = 24
BEAT_SECONDS = 0.5
REEL_SECONDS = 12
GIF_FPS = 10
GRADIENTS = [
    ("0xff7a59", "0x5b2a86", "0xffc857", "0x1b998b", 3, "radial"),
    ("0x0f4c75", "0x3282b8", "0xbbe1fa", "0xffffff", 8, "linear"),
    ("0x2d6a4f", "0x95d5b2", "0xd8f3dc", "0x40916c", 11, "spiral"),
    ("0xf72585", "0x7209b7", "0x3a0ca3", "0x4cc9f0", 21, "circular"),
]
PATTERNS = [
    (
        "mandelbrot=s=1280x720:rate=30:start_scale=1.5:end_scale=0.05:end_pts=150"
        ":inner=mincol"
    ),
    (
        "life=s=320x180:mold=10:r=30:ratio=0.2:death_color=#1a1a2e:life_color=#f9c74f"
        ":mold_color=#e76f51,scale=1280:720:flags=neighbor"
    ),
]
DRUM_AND_PAD = (
    "aevalsrc='0.6*sin(2*PI*55*t)*exp(-18*mod(t,0.5))"
    "+0.15*sin(2*PI*220*t)*(0.5+0.5*sin(2*PI*0.25*t))"
    "+0.1*sin(2*PI*330*t)*exp(-6*mod(t+0.25,0.5))'"
)


SEEK = """seconds => new Promise(done => {
    const video = document.querySelector('#draft');
    video.addEventListener('seeked', () => requestAnimationFrame(() => done()), { once: true });
    video.currentTime = seconds;
})"""


def ffmpeg(*args: str) -> None:
    tool = find_tool("ffmpeg")
    if tool is None:
        raise SystemExit("ffmpeg is missing. Fix: just setup")
    subprocess.run([tool, "-v", "error", "-y", *args], check=True)


def gradient(c0: str, c1: str, c2: str, c3: str, seed: int, kind: str) -> str:
    colours = f"c0={c0}:c1={c1}:c2={c2}:c3={c3}:n=4"
    return f"gradients=s=1280x720:{colours}:speed=0.03:seed={seed}:type={kind}"


def make_clips(folder: Path) -> None:
    sources = [gradient(*colours) for colours in GRADIENTS] + PATTERNS
    for number, source in enumerate(sources, 1):
        taken = f"2027-03-04T{8 + number:02}:00:00Z"
        ffmpeg(
            *("-f", "lavfi", "-i", source, "-t", str(CLIP_SECONDS), "-r", "30"),
            *("-c:v", "libx264", "-pix_fmt", "yuv420p", "-colorspace", "bt709"),
            *("-color_primaries", "bt709", "-color_trc", "bt709"),
            *("-metadata", f"creation_time={taken}", str(folder / f"C{number:04}.mp4")),
        )


def make_song(path: Path) -> None:
    source = f"{DRUM_AND_PAD}:s=48000:d={SONG_SECONDS}"
    ffmpeg("-f", "lavfi", "-i", source, "-c:a", "flac", str(path))


def fixed_beats(_: object) -> tuple[list[float], list[float]]:
    beats = [n * BEAT_SECONDS for n in range(int(SONG_SECONDS / BEAT_SECONDS))]
    return beats, beats[::4]


def no_subjects(_: object) -> list[object]:
    return []


def pmag(*args: str, actor: str = "you-terminal") -> None:
    result = CliRunner().invoke(app, list(args), env={"PMAG_ACTOR": actor})
    print("pmag", *args, "->", result.exit_code)


def edit_like_claude(folder: Path, song: Path) -> None:
    pmag("open", str(folder))
    pmag(
        *("make-reel", "--song", str(song), "--vibe", "upbeat"),
        *("--length", str(REEL_SECONDS), "--formats", "square,reels_vertical"),
    )
    pmag("render", "--final")
    pmag("edit", "pace", "high", "2 beats", actor="claude")
    pmag("render", actor="claude")
    pmag("render", "--final", actor="claude")


def show_draft_at(page: Page, seconds: float) -> None:
    page.evaluate(f"document.querySelector('#draft').currentTime = {seconds}")
    page.wait_for_timeout(1200)


def photograph(page: Page, address: str, scheme: str) -> None:
    page.goto(f"http://{address}/#key=key")
    for tab in TABS:
        page.goto(f"http://{address}/#{tab}")
        page.wait_for_timeout(2500)
        if tab == "review":
            show_draft_at(page, 3.2)
        page.screenshot(path=OUT / f"{tab}-{scheme}.png", full_page=tab == "review")
        if tab == "home":
            page.get_by_role("button", name="Look and decide…").click()
            page.wait_for_timeout(2500)
            page.screenshot(path=OUT / f"approve-{scheme}.png")
            page.keyboard.press("Escape")


def record_playback(page: Page, address: str, frames: Path) -> None:
    page.goto(f"http://{address}/#key=key")
    page.goto(f"http://{address}/#review")
    page.wait_for_timeout(2500)
    for frame in range(REEL_SECONDS * GIF_FPS):
        page.evaluate(SEEK, frame / GIF_FPS)
        page.screenshot(path=frames / f"{frame:04}.png")


def to_gif(frames: Path) -> None:
    palette = (
        "scale=800:-1:flags=lanczos,split[a][b];"
        "[a]palettegen=max_colors=96:stats_mode=diff[p];"
        "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
    )
    frames_in = ("-framerate", str(GIF_FPS), "-i", str(frames / "%04d.png"))
    ffmpeg(*frames_in, "-vf", palette, str(OUT / "demo.gif"))


def take_pictures(address: str, frames: Path) -> None:
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome")
        for scheme in ("light", "dark"):
            context = chrome.new_context(
                viewport=VIEWPORT, device_scale_factor=2, color_scheme=scheme
            )
            photograph(context.new_page(), address, scheme)
            context.close()
        context = chrome.new_context(viewport=VIEWPORT, color_scheme="dark")
        record_playback(context.new_page(), address, frames)
        context.close()
        chrome.close()
    to_gif(frames)


def main() -> int:
    with tempfile.TemporaryDirectory() as home:
        os.environ["HOME"] = home
        folder = Path(home) / "Movies/Hill walk"
        folder.mkdir(parents=True)
        song = Path(home) / "Music/Morning run.flac"
        song.parent.mkdir()
        make_clips(folder)
        make_song(song)
        # The beat model needs its weights, and a fixed beat gives the same cut every time.
        # Vision exists only on macOS, and the clips have no people in them.
        with (
            patch("pocketmagpie.song.find_beats", fixed_beats),
            patch("pocketmagpie.analyse.find_subjects", no_subjects),
        ):
            edit_like_claude(folder, song)
        listener = server.listen(0)
        running = server.create(listener, "key")
        thread = threading.Thread(target=running.run, args=[[listener]])
        thread.start()
        OUT.mkdir(parents=True, exist_ok=True)
        try:
            frames = Path(home) / "frames"
            frames.mkdir()
            take_pictures(server.address(listener), frames)
        finally:
            running.should_exit = True
            thread.join()
    return 0


if __name__ == "__main__":
    sys.exit(main())
