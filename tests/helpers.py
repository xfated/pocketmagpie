import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from pocketmagpie import pipeline
from pocketmagpie.assemble import Clip, Head, Revision
from pocketmagpie.cli import app
from pocketmagpie.outings import Entry, Outing, Outings, OutingSettings
from pocketmagpie.scan import library
from pocketmagpie.state import Folder
from pocketmagpie.tools import find_tool

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"


def ffmpeg(*args):
    subprocess.run([find_tool("ffmpeg"), "-v", "error", *map(str, args)], check=True)


def make_trip(made, edge):
    """A scanned folder. In its two clips, every frame is one level brighter."""
    tall = f"color=s={edge * 9 // 16}x{edge}:r=30:d=3,format=gray,geq=lum='20+N'"
    ffmpeg("-f", "lavfi", "-i", tall, "-pix_fmt", "yuv420p", made / "a.mp4")
    # The sound starts half a second before the picture. The sides are white, and a
    # vertical reel doesn't show them.
    wide = f"color=s={edge}x{edge * 9 // 16}:r=60:d=2,format=gray"
    wide += f",geq=lum='if(lt(abs(X-{edge // 2}),{edge * 21 // 128}),100+N,255)'"
    sound = ["-f", "lavfi", "-i", "sine=d=2.5", "-pix_fmt", "yuv420p"]
    ffmpeg("-itsoffset", "0.5", "-f", "lavfi", "-i", wide, *sound, made / "b.mov")
    folder = Folder(made)
    pipeline.scan(folder)
    files = {file.path: file.id for file in library(folder).files}
    entries = [Entry(id=id, path=path) for path, id in files.items()]
    outing = Outing(id="day", label="", date="2027-03-04", files=entries)
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    pipeline.scan(folder)
    return made


def cut(folder, settings):
    files = {file.path: file.id for file in library(folder).files}
    places = [("a.mp4", 1, 1.5), ("b.mov", 0.5, 1.25), ("a.mp4", 2.5, 3.1)]
    clips = [
        Clip(slot=n, shot=f"s{n}", file=files[path], **{"in": a}, out=b, why="")
        for n, (path, a, b) in enumerate(places, 1)
    ]
    clips[1].speed = 0.75
    head = Head(alternative="a", revision=1)
    edits = folder.state / "outings/day/edits"
    Revision(
        **head.model_dump(),
        parent=None,
        command="assemble",
        settings=OutingSettings.model_validate(settings),
        clips=clips,
    ).save(edits / "a/r0001.json")
    head.save(edits / "head.json")


def pmag(*args):
    result = CliRunner().invoke(app, [args[0], "day", *map(str, args[1:]), "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def build(folder, monkeypatch, **more):
    """Two shots: 15 frames of a.mp4, then 18 of b.mov."""
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    pmag("song", CLICKS)
    lengths = {file.id: file.video.duration for file in library(folder).files}
    path = folder.state / "outings/day/shots.json"
    path.write_text(json.dumps({"shots": [], "lengths": lengths}))
    pmag("set", "look.preset=null")
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
    return pmag("build", json.dumps({"clips": plan} | more))
