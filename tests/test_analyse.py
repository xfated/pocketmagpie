import json
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import analyse, pipeline
from pocketmagpie.analyse import Features, Scores, best_windows
from pocketmagpie.cli import app
from pocketmagpie.outings import Entry, Outing, Outings
from pocketmagpie.scan import File, Video, library
from pocketmagpie.state import open_folder
from pocketmagpie.tools import find_tool

FIXTURES = Path(__file__).parent / "synthetic"
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def second(shift=lambda n: 0, blur=0, light=1.0, shape=(180, 320)):
    """Ten frames of a scene that moves `shift(n)` pixels to the side."""
    scene = np.random.default_rng(1).integers(0, 230, (30, 60), np.uint8)
    scene = cv2.resize(scene, (800, 400), interpolation=cv2.INTER_NEAREST)
    if blur:
        scene = cv2.GaussianBlur(scene, (0, 0), blur)
    scene = (scene * light).astype(np.uint8)
    height, width = shape
    return np.stack(
        [scene[:height, 100 + shift(n) : 100 + shift(n) + width] for n in range(10)]
    )


def measure(frames):
    return analyse.measure(frames, 10)


def test_scores_tell_good_seconds_from_bad_ones():
    still = measure(second())
    pan = measure(second(shift=lambda n: 4 * n))
    shaky = measure(second(shift=lambda n: 6 * (n % 2)))
    assert still.steadiness == 1
    assert pan.steadiness > 0.9
    assert shaky.steadiness < 0.1
    assert (still.motion, pan.motion > 0.3) == (0, True)
    assert still.sharpness > measure(second(blur=3)).sharpness + 0.3
    assert still.exposure > 0.9
    assert measure(second(light=0.1)).exposure < 0.4
    white = measure(np.full((10, 180, 320), 255, np.uint8))
    assert (white.exposure, white.sharpness) == (0, 0)
    noise = np.random.default_rng(1).integers(0, 2, (10, 180, 320), np.uint8) * 255
    harsh = measure(noise)  # Only black and white, so no detail in the light or dark.
    assert (harsh.exposure, harsh.sharpness) == (0, 1)
    assert measure(second()[:1]).steadiness == 1  # A clip of one frame.


def clip(duration):
    facts = dict.fromkeys(("primaries", "transfer", "matrix"))
    video = Video(
        width=320,
        height=180,
        rotation=0,
        fps=30,
        nominal_fps=30,
        **{"start": 0, "duration": duration, "bit_depth": 8, **facts},
    )
    return File(id="f_a", path="a", copies=[], kind="video", clip="c014", video=video)


def features(*values):
    return Features(
        seconds=[
            Scores(steadiness=v, sharpness=v, exposure=v, motion=0) for v in values
        ],
        length=len(values),
        subjects=[],
        tones=[],
    )


def test_the_best_windows_do_not_overlap():
    quality = features(0, 0, 1, 1, 1, 1, 0.5, 0.5, 0.5, 0.5, 0.1)
    found = best_windows(clip(11.4), quality)
    assert [(shot.id, shot.in_, shot.out, shot.total) for shot in found] == [
        ("c014_w01", 2, 6, 1),
        ("c014_w02", 6, 10, 0.5),
    ]
    [whole] = best_windows(clip(0.8), features(0.6))
    assert (whole.in_, whole.out) == (0, 0.8)
    # The file says that it is shorter than it is.
    [first, _] = best_windows(clip(0.5), features(*[0.5] * 8))
    assert (first.in_, first.out) == (0, 4)


def test_a_clip_shorter_than_a_second_is_measured(tmp_path):
    source = ["-f", "lavfi", "-i", "testsrc=s=320x180:r=30:d=0.5"]
    subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", *source, tmp_path / "a.mp4"], check=True
    )
    [frames] = analyse._seconds(tmp_path / "a.mp4", clip(0.5), 3, 10)
    assert frames.shape == (5, 180, 320)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    for name in ("variable_rate.mp4", "wide.mp4"):
        shutil.copy(FIXTURES / name, folder.root)
    pipeline.scan(folder)
    files = [Entry(id=file.id, path=file.path) for file in library(folder).files]
    outing = Outing(id="day", label="", date="2027-03-04", files=files)
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    pipeline.scan(folder)
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


def test_clips_are_measured_once(folder, monkeypatch):
    assert "Fix: pmag proxies" in pmag("analyse", "day").stderr
    pmag("proxies")
    assert pipeline.status(folder).next == "pmag analyse day"
    monkeypatch.setattr(analyse, "CHUNK", 3)  # The clips are 4 s and 1 s long.
    result = json.loads(pmag("analyse", "day", "--json").stdout)
    assert result["warnings"] == []
    found = result["shots"]
    assert sorted((shot["id"], shot["in"], shot["out"]) for shot in found) == [
        ("c001_w01", 0, 4),
        ("c002_w01", 0, 1),
    ]
    totals = [shot["total"] for shot in found]
    assert totals[0] > totals[1]  # The best first.
    [long, _] = sorted(
        (folder.state / "cache/features").iterdir(), key=lambda p: -p.stat().st_size
    )
    assert len(Features.load(long).seconds) == 4
    seen = analyse.load_shots(folder, pipeline.load_outings(folder).outings[0])
    assert sorted(map(len, seen.subjects.values())) == [1, 4]
    assert sorted(map(len, seen.tones.values())) == [1, 4]
    assert pipeline.status(folder).next == "pmag song day <file>"

    monkeypatch.setattr(analyse, "measure", lambda *_: pytest.fail("measured again"))
    assert pmag("analyse", "day").exit_code == 0
    assert len(pmag("shots", "day", "--top", "1").stdout.splitlines()) == 1
    monkeypatch.setattr(analyse, "VERSION", 99)
    step = pipeline.status(folder).outings["day"]["analyse"]
    assert (step.status, step.reason) == ("stale", "changed: c001, c002")


def test_a_pan_scores_the_same_at_every_frame_rate(folder, monkeypatch):
    for path in folder.root.glob("*.mp4"):
        path.unlink()
    noise = "nullsrc=s=40x12,geq=lum='mod(X*X*7+Y*Y*13+X*Y*5,40)+100':cb=128:cr=128,format=yuv444p"
    for rate in (25, 30):  # 6 and 5 whole pixels per frame.
        pan = f"{noise},loop=-1:1,scale=1280:384:flags=neighbor,fps={rate}"
        pan += ",crop=640:360:x='150*t':y=0,trim=duration=2"
        subprocess.run(
            [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", pan]
            + ["-pix_fmt", "yuv420p", folder.root / f"{rate}.mp4"],
            check=True,
        )
    pipeline.scan(folder)
    files = [
        Entry(id=f.id, path=f.path) for f in library(folder).files if not f.missing
    ]
    outing = Outing(id="day", label="", date="2027-03-04", files=files)
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    pmag("proxies")
    scores = [shot.scores for shot in analyse.analyse(folder, outing).shots]
    assert len(scores) == 2
    assert min(score.steadiness for score in scores) > 0.8
    assert max(s.motion for s in scores) - min(s.motion for s in scores) < 0.15
