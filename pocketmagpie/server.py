"""The local server behind the UI. Only its own page, on this Mac, may use it."""

import logging
import os
import socket
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from pocketmagpie.proxies import proxy_path
from pocketmagpie.scan import library
from pocketmagpie.state import UserError, active_folder, config, open_folder
from pocketmagpie.tools import choose_folder

PAGES = Path(__file__).parents[1] / "app"


def listen(port: int) -> socket.socket:
    """Reserve the port, so that the page can be opened before the server runs."""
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
            Route("/video/{id}", _video),
            Mount("/", StaticFiles(directory=PAGES, html=True)),
        ],
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=guard)],
        exception_handlers={UserError: _explain, OSError: _explain},
    )


def _explain(request: Request, error: Exception) -> Response:
    return JSONResponse({"error": str(error)}, 400)


def _folder(request: Request) -> Response:
    root = active_folder().root if config().active_folder else None
    return JSONResponse({"folder": root and str(root)})


def _choose_folder(request: Request) -> Response:
    chosen = choose_folder()
    if chosen:
        open_folder(chosen)
    return _folder(request)


def _video(request: Request) -> Response:
    """The proxy of a clip. Browsers can't play every original."""
    folder = active_folder()
    for file in library(folder).files:
        if file.id == request.path_params["id"] and file.video:
            path = proxy_path(folder, file)
            # A link, or an odd id in a folder from someone else, could lead elsewhere.
            safe = folder.root.resolve() / ".pocketmagpie/proxies" / path.name
            if path.is_file() and path.resolve() == safe:
                return FileResponse(path)
    raise HTTPException(404)
