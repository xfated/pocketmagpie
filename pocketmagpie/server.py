"""The local server behind the UI. Only its own page, on this Mac, may use it."""

import logging
import os
import secrets
import shlex
import socket
import threading
from collections import Counter
from collections.abc import Callable
from functools import partial
from itertools import accumulate, chain
from pathlib import Path
from types import FrameType
from typing import Any

import uvicorn
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from pocketmagpie import colour, edit, pipeline, proxies, tools
from pocketmagpie import outings as grouping
from pocketmagpie.analyse import load_shots
from pocketmagpie.assemble import (
    HISTORY,
    Edit,
    Head,
    Revision,
    last_revision,
    load_revision,
)
from pocketmagpie.cli import parse_changes
from pocketmagpie.machines import answer as answer_request
from pocketmagpie.presets import change_folder, presets, save_vibe, vibes
from pocketmagpie.proxies import make_proxies, progress, proxy_path, still, thumbnail
from pocketmagpie.render import Made, render, rendered
from pocketmagpie.scan import File, library, scan
from pocketmagpie.song import Waveform, load_song, song_path
from pocketmagpie.state import (
    Busy,
    Folder,
    State,
    UserError,
    active_folder,
    activities,
    actor,
    config,
    fingerprint,
    folder_settings,
    locked,
    open_folder,
    recorded,
    storage,
)
from pocketmagpie.tools import choose_folder, show_in_finder

PAGES = Path(__file__).parents[1] / "app"


def listen(port: int) -> socket.socket:
    if actor() == "claude":
        raise UserError("Claude can't start the app, where it would act as the user.")
    try:
        return socket.create_server(("127.0.0.1", port))
    except OSError as error:
        raise UserError(
            f"Port {port} can't be used: {os.strerror(error.errno or 0)}. PocketMagpie may be running "
            f"already at http://127.0.0.1:{port}. Fix: use that, or add --port <number>"
        ) from None


def address(listener: socket.socket) -> str:
    host, port = listener.getsockname()
    return f"{host}:{port}"


class Server(uvicorn.Server):
    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        for stop in list(_stops.values()):
            stop.set()
        super().handle_exit(sig, frame)


def create(listener: socket.socket, key: str) -> uvicorn.Server:
    """Only a page that knows the key can change anything."""
    os.environ["PMAG_ACTOR"] = "you-ui"
    settings = uvicorn.Config(
        _app(address(listener), key),
        ws="none",  # The guard doesn't check WebSockets.
        log_level="warning",
        # uvicorn trusts forwarded headers from 127.0.0.1 by default, so any program here
        # could fake them.
        proxy_headers=False,
        timeout_graceful_shutdown=2,  # A paused video keeps its request open.
    )
    server = Server(settings)
    errors = logging.getLogger("uvicorn.error")
    errors.addFilter(lambda _: not server.should_exit)
    return server


def _with_safety_headers(response: Response) -> Response:
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-cache"
    return response


def _app(address: str, key: str) -> Starlette:
    async def guard(request: Request, answer: RequestResponseEndpoint) -> Response:
        """Refuse what other websites ask of the browser."""
        headers = request.headers
        # Another site can point its own name at 127.0.0.1, but can't change the Host.
        ours = headers.get("host") == address
        # Images and frames send no Origin, but Chrome says where they come from.
        ours &= headers.get("sec-fetch-site", "none") in ("same-origin", "none")
        if request.method not in ("GET", "HEAD"):
            ours &= headers.get("origin") == f"http://{address}"
        if not ours:
            error = f"Refused. Open the app at http://{address}"
            return _with_safety_headers(JSONResponse({"error": error}, 403))
        # A program on this Mac can send any header. It must not act as the user, for
        # example to approve what Claude asked for.
        given = headers.get("pmag-key", "")
        if request.method not in ("GET", "HEAD") and not secrets.compare_digest(
            given.encode(), key.encode()
        ):
            error = (
                "This page can only look, because `pmag app` didn't open it. Fix: use "
                "the page that it opened, or stop it and start it again."
            )
            return _with_safety_headers(JSONResponse({"error": error}, 403))
        return _with_safety_headers(await answer(request))

    return Starlette(
        routes=[
            Route("/api/folder", _folder),
            Route("/api/folder/choose", _choose_folder, methods=["POST"]),
            _post("/api/folder/open", Open, _open_folder),
            Route("/api/status", _status),
            _post("/api/approvals", Answer, _answer),
            _post("/api/proxies", OutingName, _make_proxies),
            _post("/api/render", Render, _render),
            _post("/api/reveal", VideoName, _reveal),
            _post("/api/stop", OutingName, _stop),
            Route("/api/review", _review),
            Route("/api/details", _details),
            _post("/api/set-folder", FolderChanges, _set_folder),
            _post("/api/set", Changes, _set_outing),
            _post("/api/save-vibe", Vibe, _save_vibe),
            _post("/api/restore", Restore, _restore),
            Route("/api/activity", _activity),
            Route("/api/scan", _scan, methods=["POST"]),
            Route("/api/outings", _outings),
            Route("/api/outings/{change}", _change_outings, methods=["POST"]),
            Route("/thumbnail/{id}", _thumbnail),
            Route("/still/{id}", _still),
            Route("/video/{id}", _video),
            Route("/made/{name}", _made_video),
            Mount("/", StaticFiles(directory=PAGES, html=True)),
        ],
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=guard)],
        exception_handlers={
            UserError: _explain,
            OSError: _explain,
            ValidationError: _explain,
        },
    )


def _explain(request: Request, error: Exception) -> Response:
    return JSONResponse({"error": str(error)}, 400)


def _post[T: State](
    path: str, kind: type[T], work: Callable[[T], dict[str, Any]]
) -> Route:
    async def answer(request: Request) -> Response:
        asked = kind.model_validate_json(await request.body())
        return JSONResponse(await run_in_threadpool(work, asked))

    return Route(path, answer, methods=["POST"])


def _folder(request: Request) -> Response:
    return JSONResponse(_folders())


def _folders() -> dict[str, Any]:
    saved = config()
    return {
        "folder": saved.active_folder and str(saved.active_folder),
        "recent": [str(path) for path in saved.recent_folders],
    }


def _choose_folder(request: Request) -> Response:
    chosen = choose_folder()
    return JSONResponse(_open_folder(Open(path=chosen)) if chosen else _folders())


class Open(State):
    path: Path


def _open_folder(asked: Open) -> dict[str, Any]:
    with recorded(shlex.join(["open", str(asked.path)])):
        open_folder(asked.path)
    return _folders()


def _status(request: Request) -> Response:
    folder = active_folder()
    found = pipeline.status(folder)
    exists = (folder.state / "outings.json").exists()
    outings = grouping.load_outings(folder).outings if exists else []
    cuts = {outing.id: pipeline.current_cut(folder, outing) for outing in outings}
    seen = [(outing, cut[1]) for outing in outings if (cut := cuts[outing.id])]
    videos = list(rendered(folder, seen).values())
    shown = {}
    for outing in outings:
        mine = [video for video in videos if video.outing == outing.id]
        cut = cuts[outing.id]
        shown[outing.id] = {
            **outing.model_dump(mode="json", exclude={"files"}),
            "steps": found.model_dump()["outings"].get(outing.id),
            "jobs": [
                job.model_dump(mode="json")
                for job in found.jobs
                if job.outing == outing.id
            ],
            "clips": progress(folder, outing).model_dump(),
            "ours": grouping.outing_folder(folder, outing) in _stops,
            "videos": [video.model_dump(mode="json") for video in mine],
            "cut": cut and _cut(folder, *cut),
        }
    return JSONResponse(
        {
            **found.model_dump(mode="json", include={"folder", "steps", "next"}),
            "outings": [outing for outing in shown.values() if outing["steps"]],
            "approvals": [
                {**asked.model_dump(mode="json"), "outing": shown.get(asked.outing)}
                for asked in found.approvals
                # A card to decide shows the cut, so it must be the one Claude asks for.
                if asked.state == "approved"
                or (
                    (its := shown.get(asked.outing))
                    and its["cut"]
                    and its["cut"]["inputs"] == asked.inputs
                )
            ],
            "others": [
                video.model_dump(mode="json")
                for video in videos
                if video.outing not in shown
            ],
        }
    )


def _cut(folder: Folder, cut: Revision, inputs: str) -> dict[str, Any]:
    names = {file.id: file.clip for file in library(folder).files}
    return {
        "inputs": inputs,
        "alternative": cut.alternative,
        "revision": cut.revision,
        "length": sum(clip.length for clip in cut.clips),
        "formats": cut.settings.formats or presets(folder).defaults.formats,
        "look": cut.settings.look.preset,
        "vibe": cut.settings.vibe,
        "shots": [
            {
                "file": clip.file,
                "clip": names.get(clip.file),
                "at": (clip.in_ + clip.out) / 2,
            }
            for clip in cut.clips
        ],
    }


def _review(request: Request) -> Response:
    folder = active_folder()
    exists = (folder.state / "outings.json").exists()
    outings = grouping.load_outings(folder).outings if exists else []
    names = [each.model_dump(mode="json", exclude={"files"}) for each in outings]
    wanted = request.query_params.get("id")
    outing = next((each for each in outings if wanted in (None, each.id)), None)
    if not outing:
        return JSONResponse({"outings": names, "id": None})
    try:
        shown = _drafts(folder, outing, request.query_params.get("video"))
    except (UserError, OSError, ValidationError) as error:
        shown = {"error": str(error)}
    return JSONResponse({"outings": names, "id": outing.id, **shown})


def _drafts(
    folder: Folder, outing: grouping.Outing, wanted: str | None
) -> dict[str, Any]:
    found = pipeline.current_cut(folder, outing)
    videos = rendered(folder, [(outing, found[1])] if found else []).values()
    drafts = [v for v in videos if v.outing == outing.id and not v.final]
    newest = next((v for v in drafts if v.current), drafts[0] if drafts else None)
    shown = next((v for v in drafts if v.name == wanted), newest)
    jobs = pipeline.status(folder).jobs
    timeline, broken = None, {}
    try:
        timeline = shown and _timeline(folder, outing, shown)
    except (UserError, OSError, ValidationError) as error:
        broken = {"error": str(error)}
    return {
        "jobs": [j.model_dump(mode="json") for j in jobs if j.outing == outing.id],
        "clips": progress(folder, outing).model_dump(),
        "ours": grouping.outing_folder(folder, outing) in _stops,
        "drafts": [video.model_dump(mode="json") for video in drafts],
        "shown": shown and shown.name,
        "newest": newest and newest.name,
        "timeline": timeline,
        **broken,
    }


def _timeline(folder: Folder, outing: grouping.Outing, video: Made) -> dict[str, Any]:
    head = Head.model_validate(video.model_dump(include={"alternative", "revision"}))
    cut = load_revision(folder, outing, head)
    starts = accumulate((clip.length for clip in cut.clips), initial=0.0)
    length = sum(clip.length for clip in cut.clips)
    has_song = (grouping.outing_folder(folder, outing) / "beats.json").exists()
    start = cut.settings.song.start
    return {
        "length": length,
        "clips": [
            clip.model_dump(by_alias=True) | {"start": at, "length": clip.length}
            for clip, at in zip(cut.clips, starts, strict=False)
        ],
        "song": has_song and _heard(folder, outing, start, start + length),
    }


def _heard(
    folder: Folder, outing: grouping.Outing, start: float, end: float
) -> dict[str, Any]:
    song = load_song(folder, outing)
    wave = Waveform.load(grouping.outing_folder(folder, outing) / "waveform.json")
    first, last = (round(time * wave.peaks_per_second) for time in (start, end))

    def inside(times: list[float]) -> list[float]:
        return [time - start for time in times if start <= time <= end]

    return {
        "peaks": wave.peaks[first:last],
        "peaks_per_second": wave.peaks_per_second,
        "beats": inside(song.beats),
        "downbeats": inside(song.downbeats),
        "bands": [
            {
                "band": bar.band,
                "start": max(bar.start, start) - start,
                "end": min(bar.end, end) - start,
            }
            for bar in song.bars
            if bar.start < end and bar.end > start
        ],
    }


class InFolder(State):
    folder: Path

    def open(self) -> Folder:
        """The folder that the page shows, unless another one was opened since."""
        folder = active_folder()
        if folder.root != self.folder:
            raise UserError("Another folder was opened. Fix: reload the page.")
        return folder


class Answer(InFolder):
    id: str
    approve: bool


def _answer(asked: Answer) -> dict[str, Any]:
    decline = [] if asked.approve else ["--decline"]
    with recorded(shlex.join(["approve", asked.id, *decline])):
        found = answer_request(asked.open(), asked.id, approve=asked.approve)
    return found.model_dump(mode="json")


class OutingName(InFolder):
    outing: str


_stops: dict[Path, threading.Event] = {}


def _stoppable[T](place: Path, work: Callable[[], T]) -> T:
    stop = threading.Event()
    if _stops.setdefault(place, stop) is not stop:
        raise Busy("The app is already working on this outing.")
    tools.stop.set(stop)
    try:
        return work()
    except KeyboardInterrupt:
        raise UserError("Stopped.") from None
    finally:
        del _stops[place]


def _make_proxies(asked: OutingName) -> dict[str, Any]:
    folder = asked.open()
    outing = grouping.load_outings(folder).find(asked.outing)

    def work() -> dict[str, Any]:
        with recorded(shlex.join(["proxies", outing.id])):
            return make_proxies(folder, outing).model_dump()

    return _stoppable(grouping.outing_folder(folder, outing), work)


class Render(InFolder):
    outing: str
    confirmed: str | None  # What the page showed before you chose the final.


def _render(asked: Render) -> dict[str, Any]:
    folder = asked.open()
    outing = grouping.load_outings(folder).find(asked.outing)
    final = asked.confirmed is not None

    def work() -> dict[str, Any]:
        kind = "--final" if final else "--draft"
        with recorded(shlex.join(["render", outing.id, kind])):
            made = render(folder, outing, final=final, confirmed=asked.confirmed)
        return made.model_dump()

    return _stoppable(grouping.outing_folder(folder, outing), work)


def _made(name: str) -> tuple[Folder, Path]:
    """One of the videos that renders made. Any other file doesn't count."""
    folder = active_folder()
    for path in rendered(folder, []):
        if path.name == name:
            return folder, path
    raise HTTPException(404)


def _made_video(request: Request) -> Response:
    return _send(*_made(request.path_params["name"]))


class VideoName(State):
    name: str


def _reveal(asked: VideoName) -> dict[str, Any]:
    show_in_finder(_made(asked.name)[1])
    return {}


def _details(request: Request) -> Response:
    folder = active_folder()

    def part(read: Callable[[], Any]) -> Any:
        try:
            return read()
        except (UserError, OSError) as error:
            return {"error": str(error)}

    return JSONResponse(
        {
            "footage": part(lambda: _footage(folder)),
            "settings": part(lambda: _folder_settings(folder)),
            "outings": part(
                lambda: [
                    {
                        **outing.model_dump(mode="json", exclude={"files"}),
                        "clips": len(outing.files),
                        "saved": part(partial(_saved, folder, outing)),
                        "warnings": part(partial(_warnings, folder, outing)),
                    }
                    for outing in grouping.load_outings(folder).outings
                ]
            ),
            "formats": part(lambda: list(presets(folder).formats)),
            "vibes": list(vibes()),
            "storage": part(lambda: storage(folder)),
        }
    )


def _footage(folder: Folder) -> dict[str, Any]:
    files = library(folder).files
    days = sorted(file.taken.date() for file in files if file.taken)
    return {
        "kinds": Counter(file.kind for file in files),
        "cameras": Counter(file.camera for file in files if file.camera),
        "seconds": sum(file.video.duration for file in files if file.video),
        "days": [str(day) for day in (days[:1] + days[-1:])],
        "duplicates": sum(len(file.copies) for file in files),
        "missing": sum(file.missing for file in files),
    }


def _folder_settings(folder: Folder) -> dict[str, Any]:
    return {
        **folder_settings(folder).model_dump(),
        "presets": presets(folder).model_dump(),
    }


def _saved(folder: Folder, outing: grouping.Outing) -> dict[str, Any]:
    place = grouping.outing_folder(folder, outing)
    cut = last_revision(folder, outing)
    return {
        "settings": grouping.outing_settings(folder, outing).model_dump(),
        "song": song_path(folder, outing).exists(),
        "cut": cut and {"alternative": cut.alternative, "revision": cut.revision},
        "history": [
            line.model_dump(mode="json")
            for line in Edit.load_lines(place / HISTORY)[::-1]
        ],
    }


def _warnings(folder: Folder, outing: grouping.Outing) -> list[str]:
    analysed = (grouping.outing_folder(folder, outing) / "shots.json").exists()
    tones = load_shots(folder, outing).tones if analysed else {}
    return colour.warnings(folder, proxies.clips(folder, outing), tones)


class FolderChanges(InFolder):
    changes: list[str]


def _set_folder(asked: FolderChanges) -> dict[str, Any]:
    folder = asked.open()
    with recorded(shlex.join(["set-folder", *asked.changes])):
        change_folder(folder, parse_changes(asked.changes))
    return {}


class Changes(OutingName):
    changes: list[str]


def _set_outing(asked: Changes) -> dict[str, Any]:
    folder = asked.open()
    outing = grouping.load_outings(folder).find(asked.outing)
    changes = shlex.join(asked.changes)
    with recorded(f"set {outing.id} {changes}"):
        wanted = parse_changes(asked.changes)
        pipeline.set_settings(folder, outing, wanted, f"set {changes}")
    return {}


class Vibe(OutingName):
    name: str


def _save_vibe(asked: Vibe) -> dict[str, Any]:
    folder = asked.open()
    outing = grouping.load_outings(folder).find(asked.outing)
    with recorded(shlex.join(["save-vibe", outing.id, asked.name])):
        settings = grouping.outing_settings(folder, outing)
        save_vibe(asked.name, settings.model_dump())
    return {}


class Restore(OutingName):
    alternative: str
    revision: int


def _restore(asked: Restore) -> dict[str, Any]:
    folder = asked.open()
    outing = grouping.load_outings(folder).find(asked.outing)
    to = [str(asked.revision), "--alternative", asked.alternative]
    with recorded(shlex.join(["edit", "restore", outing.id, *to])):
        edit.restore(folder, outing, asked.revision, asked.alternative)
    return {}


def _stop(asked: OutingName) -> dict[str, Any]:
    folder = asked.open()
    outing = grouping.load_outings(folder).find(asked.outing)
    stop = _stops.get(grouping.outing_folder(folder, outing))
    if not stop:
        raise UserError("The app isn't working on this. In a terminal, press Ctrl+C.")
    stop.set()
    return {}


def _activity(request: Request) -> Response:
    last = activities(active_folder())[:-201:-1]
    return JSONResponse({"commands": [line.model_dump(mode="json") for line in last]})


def _video(request: Request) -> Response:
    folder = active_folder()
    return _send(folder, proxy_path(folder, _clip(folder, request)))


def _thumbnail(request: Request) -> Response:
    folder = active_folder()
    return _send(folder, thumbnail(folder, _clip(folder, request)))


def _still(request: Request) -> Response:
    folder = active_folder()
    try:
        at = float(request.query_params.get("at", ""))
    except ValueError:
        raise HTTPException(404) from None
    return _send(folder, still(folder, _clip(folder, request), at))


def _clip(folder: Folder, request: Request) -> File:
    for file in library(folder).files:
        if file.id == request.path_params["id"] and file.video:
            return file
    raise HTTPException(404)


def _send(folder: Folder, path: Path) -> Response:
    # A link, or an odd id in a folder from someone else, could lead elsewhere.
    inside = folder.root.resolve() / path.relative_to(folder.root)
    if path.is_file() and path.resolve() == inside:
        return FileResponse(path)
    raise HTTPException(404)


def _scan(request: Request) -> Response:
    folder = active_folder()
    with recorded("scan"):
        found = scan(folder)
        grouping.update_outings(folder)
        return JSONResponse(_show(folder) | {"scan": found.model_dump()})


def _outings(request: Request) -> Response:
    return JSONResponse(_show(active_folder()))


def _show(folder: Folder, preview: grouping.Outings | None = None) -> dict[str, Any]:
    exists = (folder.state / "outings.json").exists()
    saved = grouping.load_outings(folder) if exists else None
    shown = preview or saved or grouping.Outings(outings=[], ungrouped=[])
    files = {file.id: file for file in library(folder).files}
    times = grouping.capture_times(folder)

    def show(entry: grouping.Entry) -> dict[str, Any]:
        file = files.get(entry.id)
        video = file.video if file else None
        taken = times.get(entry.id)
        return {
            "id": entry.id,
            "path": entry.path,
            "clip": file.clip if file else None,
            "taken": taken and taken.isoformat(),
            "duration": video and video.duration,
            "missing": file is None or file.missing,
            "playable": bool(file and video and proxy_path(folder, file).exists()),
        }

    return {
        "folder": str(folder.root),
        "version": _version(folder, saved),
        "gap_hours": shown.gap_hours,
        "preview": preview is not None,
        "outings": [
            {
                **outing.model_dump(mode="json"),
                "files": [show(entry) for entry in outing.files],
            }
            for outing in shown.outings
        ],
        "ungrouped": [show(entry) for entry in shown.ungrouped],
        "duplicates": [
            {"path": copy, "of": file.path}
            for file in files.values()
            for copy in file.copies
        ],
    }


def _version(folder: Folder, saved: grouping.Outings | None) -> str:
    return fingerprint([str(folder.root), saved and saved.model_dump(mode="json")])


class Change(State):
    version: str

    def command(self) -> list[str]:
        values = self.model_dump(exclude={"version"}).values()
        words = chain(*(v if isinstance(v, list) else [v] for v in values))
        return ["outings", type(self).__name__.lower(), *words]

    def make(self, folder: Folder) -> grouping.Outings | None:
        raise NotImplementedError


class Rename(Change):
    outing: str
    label: str

    def make(self, folder: Folder) -> None:
        grouping.rename(folder, self.outing, self.label)


class Merge(Change):
    outing: str
    others: list[str]

    def make(self, folder: Folder) -> None:
        grouping.merge(folder, self.outing, self.others)


class Split(Change):
    outing: str
    file: str

    def make(self, folder: Folder) -> None:
        grouping.split(folder, self.outing, self.file)


class Move(Change):
    file: str
    outing: str

    def make(self, folder: Folder) -> None:
        grouping.move(folder, self.file, self.outing)


class Regroup(Change):
    gap_hours: float
    keep: bool

    def command(self) -> list[str]:
        yes = ["--yes"] if self.keep else []
        return ["outings", "--regroup", "--gap", str(self.gap_hours), *yes]

    def make(self, folder: Folder) -> grouping.Outings | None:
        proposed = grouping.regroup(folder, self.gap_hours, self.keep)
        return None if self.keep else proposed


CHANGES: dict[str, type[Change]] = {
    "rename": Rename,
    "merge": Merge,
    "split": Split,
    "move": Move,
    "regroup": Regroup,
}


async def _change_outings(request: Request) -> Response:
    kind = CHANGES.get(request.path_params["change"])
    if kind is None:
        raise HTTPException(404)
    change = kind.model_validate_json(await request.body())

    def make() -> dict[str, Any]:
        folder = active_folder()
        lock = grouping.outings_step(folder).lock
        with recorded(shlex.join(change.command())), locked(lock):
            if change.version != _version(folder, grouping.load_outings(folder)):
                raise UserError(
                    "The outings changed somewhere else, so nothing was done. "
                    "Check them below, then try again."
                )
            return _show(folder, change.make(folder))

    return JSONResponse(await run_in_threadpool(make))
