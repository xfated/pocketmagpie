"""The local server behind the UI. Only its own page, on this Mac, may use it."""

import logging
import os
import shlex
import socket
from itertools import chain
from pathlib import Path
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

from pocketmagpie import outings as grouping
from pocketmagpie.proxies import proxy_path, thumbnail
from pocketmagpie.scan import File, library, scan
from pocketmagpie.state import (
    Folder,
    State,
    UserError,
    active_folder,
    actor,
    config,
    fingerprint,
    locked,
    open_folder,
    recorded,
)
from pocketmagpie.tools import choose_folder

PAGES = Path(__file__).parents[1] / "app"


def listen(port: int) -> socket.socket:
    """Reserve the port, so that the page can be opened before the server runs."""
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


def create(listener: socket.socket) -> uvicorn.Server:
    """The server for this port. Start it with `run(sockets=[listener])`."""
    os.environ["PMAG_ACTOR"] = "you-ui"
    settings = uvicorn.Config(
        _app(address(listener)),
        ws="none",  # The guard doesn't check WebSockets.
        log_level="warning",
        timeout_graceful_shutdown=2,  # Seconds. A paused video keeps its request open.
    )
    server = uvicorn.Server(settings)
    # After Ctrl+C, don't report the requests that it stopped.
    errors = logging.getLogger("uvicorn.error")
    errors.addFilter(lambda _: not server.should_exit)
    return server


def _app(address: str) -> Starlette:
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
            return JSONResponse({"error": error}, 403)
        response = await answer(request)
        policy = "default-src 'self'; frame-ancestors 'none'"
        response.headers["Content-Security-Policy"] = policy
        response.headers["Cache-Control"] = "no-cache"
        return response

    return Starlette(
        routes=[
            Route("/api/folder", _folder),
            Route("/api/folder/choose", _choose_folder, methods=["POST"]),
            Route("/api/scan", _scan, methods=["POST"]),
            Route("/api/outings", _outings),
            Route("/api/outings/{change}", _change_outings, methods=["POST"]),
            Route("/thumbnail/{id}", _thumbnail),
            Route("/video/{id}", _video),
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


def _folder(request: Request) -> Response:
    root = active_folder().root if config().active_folder else None
    return JSONResponse({"folder": root and str(root)})


def _choose_folder(request: Request) -> Response:
    chosen = choose_folder()
    if chosen:
        with recorded(shlex.join(["open", str(chosen)])):
            open_folder(chosen)
    return _folder(request)


def _video(request: Request) -> Response:
    """The proxy of a clip. Browsers can't play every original."""
    folder = active_folder()
    return _send(folder, proxy_path(folder, _clip(folder, request)))


def _thumbnail(request: Request) -> Response:
    folder = active_folder()
    return _send(folder, thumbnail(folder, _clip(folder, request)))


def _clip(folder: Folder, request: Request) -> File:
    for file in library(folder).files:
        if file.id == request.path_params["id"] and file.video:
            return file
    raise HTTPException(404)


def _send(folder: Folder, path: Path) -> Response:
    """Send one of our own files."""
    # A link, or an odd id in a folder from someone else, could lead elsewhere.
    inside = folder.root.resolve() / path.relative_to(folder.root)
    if path.is_file() and path.resolve() == inside:
        return FileResponse(path)
    raise HTTPException(404)


def _scan(request: Request) -> Response:
    """Find new files and put them in outings, which can create the first ones."""
    folder = active_folder()
    with recorded("scan"):
        found = scan(folder)
        grouping.update_outings(folder)
        return JSONResponse(_show(folder) | {"scan": found.model_dump()})


def _outings(request: Request) -> Response:
    return JSONResponse(_show(active_folder()))


def _show(folder: Folder, preview: grouping.Outings | None = None) -> dict[str, Any]:
    """What the outings screen shows: the saved outings, or a preview of new ones."""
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
    """What the page asks for, and the version of the outings that it showed."""

    version: str

    def command(self) -> list[str]:
        """The same change in the terminal."""
        values = self.model_dump(exclude={"version"}).values()
        words = chain(*(v if isinstance(v, list) else [v] for v in values))
        return ["outings", type(self).__name__.lower(), *words]

    def make(self, folder: Folder) -> grouping.Outings | None:
        """Make the change, or return a preview of it."""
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
    keep: bool  # Or only show it.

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
