"""The local server behind the UI. Only its own page, on this Mac, may use it."""

import fcntl
import json
import logging
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from functools import partial
from itertools import zip_longest
from pathlib import Path
from types import FrameType
from typing import Annotated, Any, NamedTuple

import uvicorn
from pydantic import Field, ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from pocketmagpie import (
    by_hand,
    cards,
    chat,
    colour_choices,
    edit,
    effect_page,
    film,
    health,
    pipeline,
    proxies,
    tags,
    talk,
    techniques,
    tools,
    used_songs,
    workflows,
)
from pocketmagpie import songs as song_library
from pocketmagpie.assemble import (
    Head,
    Revision,
    asked_head,
    footage_span,
    load_revision,
    reel_starts,
)
from pocketmagpie.black_bars import finished_video, save_with_bars, shapes_with_bars
from pocketmagpie.cli import logged
from pocketmagpie.comments import (
    add_comment,
    comments,
    keep_comment,
    live_tastes,
    remove_comment,
    reopen_comment,
)
from pocketmagpie.draft_layers import draft_layers
from pocketmagpie.machines import Approval, Job, answer, cancel_render
from pocketmagpie.notes import (
    STORY_LENGTH,
    brief,
    checked_text,
    clip_file,
    cut_changed_at,
    has_a_cut,
    mark_changed_on_page,
    owner_notes,
    remove_note,
    set_brief,
    set_note,
)
from pocketmagpie.picks import (
    mark_dont_use,
    mark_good,
    see_changes,
    tick_scenes,
    undo_changes,
)
from pocketmagpie.pitches import (
    behind,
    choose_pitch,
    earlier_versions,
    newest_versions,
    pitches,
    send_back,
    still_time,
)
from pocketmagpie.presets import FORMAT_NAME, presets
from pocketmagpie.project import SongSettings, clean, project_settings
from pocketmagpie.proxies import (
    make_proxies,
    progress,
    proxy_path,
    proxy_setup,
    still,
    thumbnail,
)
from pocketmagpie.questions import (
    Answer,
    Media,
    Question,
    QuestionMedia,
    answer_question,
    media_path,
    question,
    saved_media,
    wait_lock,
)
from pocketmagpie.questions import questions as asked_questions
from pocketmagpie.reference import (
    add_reference,
    added_reference_file,
    followed_reference,
    free_reference_name,
    is_added,
    reference_path,
    reference_row,
    reference_videos,
)
from pocketmagpie.render import Made, render, rendered
from pocketmagpie.scan import (
    File,
    Video,
    files_without_a_clip,
    library,
    scan,
    scan_step,
)
from pocketmagpie.scenes import clips_without_scenes, find_scenes
from pocketmagpie.sheets import look_pairs
from pocketmagpie.song import (
    analyse_song,
    load_song,
    load_source,
    load_waveform,
    song_path,
    tempo_of,
)
from pocketmagpie.state import (
    CLEANABLE,
    Busy,
    ColourChoice,
    Director,
    Folder,
    Forgiving,
    Moments,
    Notes,
    Reading,
    State,
    UserError,
    active_folder,
    actor,
    config,
    follow_every_switch,
    for_page,
    frame_at,
    is_locked,
    open_folder,
    recorded,
    storage,
    strictly,
)
from pocketmagpie.stories import ShownStory, save_brief, shown_story
from pocketmagpie.taste import (
    about_style,
    add_taste,
    answer_guess,
    edit_taste,
    guesses,
    remove_tastes,
    taste_rows,
)
from pocketmagpie.tools import (
    choose_file,
    choose_folder,
    open_in_finder,
    show_in_finder,
)
from pocketmagpie.variants import pick_variant, variants
from pocketmagpie.vet import vetting_if_readable
from pocketmagpie.watch import ClipResult, failed_clips
from pocketmagpie.wishes import permit_first_draft, shown_wishes, song_names

PAGES = Path(__file__).parents[1] / "app"
SONG_TYPES = ("public.audio", "public.movie")
INSPO_TYPES = ("public.movie",)
LOW_STORAGE_BYTES = 10_000_000_000

_talk = talk.Talk(lambda folder: _unread_answer_messages(folder))


@asynccontextmanager
async def _stopping_claude_at_the_end(app: Starlette) -> AsyncIterator[None]:
    yield
    await run_in_threadpool(_talk.stop, None, talk.SHUTDOWN_STOP_SECONDS)


@contextmanager
def _handling_hangup(handle: Callable[[int, FrameType | None], None]) -> Iterator[None]:
    on_main_thread = threading.current_thread() is threading.main_thread()
    if not on_main_thread or signal.getsignal(signal.SIGHUP) == signal.SIG_IGN:
        yield
        return
    before = signal.signal(signal.SIGHUP, handle)
    try:
        yield
    finally:
        signal.signal(signal.SIGHUP, before)


def refuse_claude_start() -> None:
    if actor() == "claude":
        raise UserError("Claude can't start the app, where it would act as the user.")


def listen(port: int) -> socket.socket:
    refuse_claude_start()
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
        _talk.interrupt()
        for stop in list(_stops.values()):
            stop.set()
        super().handle_exit(sig, frame)

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        with super().capture_signals(), _handling_hangup(self.handle_exit):
            yield


def _follow_the_users_workflow() -> None:
    os.environ.pop("PMAG_WORKFLOW", None)
    follow_every_switch()


def create(listener: socket.socket, key: str) -> uvicorn.Server:
    """Only a page that knows the key can change anything."""
    os.environ["PMAG_ACTOR"] = "you-ui"
    _follow_the_users_workflow()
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
        # example to render a final or comment as the user.
        given = headers.get("pmag-key", "")
        # Opening the page shows the caller no key: the key goes only to the browser.
        needs_key = (
            request.method not in ("GET", "HEAD") and request.url.path != chat.PAGE_PATH
        )
        if needs_key and not secrets.compare_digest(given.encode(), key.encode()):
            error = "This tab can only look. Use the tab that PocketMagpie opened."
            return _with_safety_headers(JSONResponse({"error": error}, 403))
        return _with_safety_headers(await answer(request))

    async def reopen_page(request: Request) -> Response:
        opened = await run_in_threadpool(
            tools.open_page, f"http://{address}/#key={key}"
        )
        return JSONResponse({"opened": opened})

    return Starlette(
        routes=[
            Route(chat.PAGE_PATH, reopen_page, methods=["POST"]),
            Route("/api/folder", _folder),
            Route("/api/folder/choose", _choose_folder, methods=["POST"]),
            _post("/api/folder/open", Open, _open_folder),
            Route("/api/scenes", _scenes),
            _post("/api/picks", Picked, _pick),
            _post("/api/picks/good", MarkedGood, _mark_good),
            _post("/api/picks/dont-use", MarkedDontUse, _mark_dont_use),
            _post("/api/picks/undo", InFolder, _undo_picks),
            _post("/api/picks/seen", InFolder, _see_picks),
            _post("/api/describe", Described, _describe),
            _post("/api/tag", Tagged, _tag),
            Route("/api/talk", _talk_state),
            _post("/api/talk", Said, _say),
            _post("/api/talk/stop", InFolder, _stop_talk),
            _post("/api/talk/bring", InFolder, _bring_talk),
            Route("/api/wishes", _wishes),
            _post("/api/wishes", ChangedWishes, _change_wishes),
            _post("/api/draft/make", InFolder, _make_draft),
            _post("/api/draft/restore", Restored, _restore),
            _post("/api/song/add", InFolder, _add_song),
            _post("/api/song/from-inspo", Named, _song_from_inspo),
            Route("/api/songs/used", _used_songs),
            _post("/api/song/used", UsedSongInFolder, _use_used_song),
            _post("/api/songs/used/rename", RenamedSong, _rename_used_song),
            _post("/api/songs/used/remove", OneUsedSong, _remove_used_song),
            Route("/used-song/{id}", _used_sound),
            _post("/api/inspo/add", InFolder, _add_inspo),
            _post("/api/clips/show", InFolder, _show_clips),
            _post("/api/prepare", InFolder, _prepare),
            _post("/api/scenes/find", InFolder, _find_scenes),
            _post("/api/approve", Answered, _approve),
            _post("/api/clean", InFolder, _clean),
            Route("/api/workflows", _workflow_list),
            _post("/api/workflows/new", NewWorkflow, _new_workflow),
            _post("/api/workflows/switch", OneWorkflow, _switch_workflow),
            _post("/api/workflows/rename", RenamedWorkflow, _rename_workflow),
            _post("/api/workflows/remove", OneWorkflow, _remove_workflow),
            _post("/api/workflows/restore", RestoredWorkflow, _restore_workflow),
            Route("/api/status", _status),
            _post("/api/render", Render, _render),
            _post("/api/reveal", VideoName, _reveal),
            Route("/api/black-bars/{name}", _bars_on_offer),
            _post("/api/black-bars", BlackBars, _save_with_bars),
            Route("/api/by-hand", _changeable_by_hand),
            _post("/api/by-hand", ByHandAsked, _make_by_hand),
            _post("/api/stop", Stop, _stop),
            Route("/api/review", _review),
            Route("/api/look", _look),
            _post("/api/comment", NewComment, _comment),
            _post("/api/comment/remove", Removed, _remove_comment),
            _post("/api/reopen", Reopen, _reopen),
            Route("/api/taste", _taste),
            _post("/api/taste/add", NewTaste, _add_taste),
            _post("/api/taste/answer", GuessAnswer, _answer_guess),
            _post("/api/taste/edit", EditedTaste, _edit_taste),
            _post("/api/taste/remove", RemovedTaste, _remove_taste),
            _post("/api/technique/remove", RemovedTechnique, _remove_technique),
            _post("/api/comment/keep", Keep, _keep),
            Route("/api/pitches", _pitches),
            _post("/api/pitch/choose", Choose, _choose_pitch),
            _post("/api/pitch/back", SendBack, _send_back),
            _post("/api/variant/pick", PickVariant, _pick_variant),
            _post("/api/question/answer", AnswerQuestion, _answer_question),
            _post("/api/story/change", ChangedStory, _change_story),
            Route("/api/questions", _questions),
            Route("/question/{place}/{name}", _question_media),
            Route("/api/project", _project),
            Route("/reference/{name}", _reference),
            Route("/technique/{name}", _technique_example),
            Route("/sheet/{name}", _sheet),
            Route("/thumbnail/{id}", _thumbnail),
            Route("/still/{id}", _still),
            Route("/api/colour-choices", _colour_choices),
            Route("/tinted/{id}", _tinted),
            Route("/video/{id}", _video),
            Route("/made/{name}", _made_video),
            Route("/api/layers", _draft_layers),
            Route("/poster/{name}", _poster),
            Route("/film/{name}/{sheet:int}", _film),
            *effect_page.routes(_post),
            Mount("/", StaticFiles(directory=PAGES, html=True)),
        ],
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=guard)],
        lifespan=_stopping_claude_at_the_end,
        exception_handlers={
            UserError: _explain,
            OSError: _explain,
            ValidationError: _explain,
        },
    )


def _explain(request: Request, error: Exception) -> Response:
    return JSONResponse({"error": for_page(str(error))}, 400)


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
    workflow = None
    with suppress(UserError, OSError, ValidationError):
        workflow = saved.active_folder and workflows.header(active_folder())
    return {
        "folder": saved.active_folder and str(saved.active_folder),
        "workflow": workflow,
        "recent": [str(path) for path in saved.recent_folders],
    }


def _choose_folder(request: Request) -> Response:
    chosen = choose_folder()
    return JSONResponse(_open_folder(Open(path=chosen)) if chosen else _folders())


class Open(State):
    path: Path


def _open_folder(asked: Open) -> dict[str, Any]:
    with recorded(shlex.join(["open", str(asked.path)])):
        opened = open_folder(asked.path)
    _talk.stop_work_elsewhere(opened.root)
    return _folders()


def _health(folder: Folder) -> dict[str, str]:
    return {"pressure": health.now(folder).pressure}


def _page_job(job: Job) -> dict[str, Any]:
    stopped = job.state == "cancelled" or job.reason.startswith("KeyboardInterrupt")
    reason = "" if stopped else for_page(job.reason)
    return job.model_dump(mode="json") | {"reason": reason, "stopped": stopped}


def _status(request: Request) -> Response:
    folder = active_folder()
    found = pipeline.status(folder)
    cut = pipeline.current_cut(folder)
    videos = list(rendered(folder, cut and cut[1]).values())
    project_status = {
        "name": folder.root.name,
        "steps": found.model_dump()["project"],
        "jobs": [_page_job(job) for job in found.jobs],
        "stoppable": folder.artifacts in _stops,
        "clips": progress(folder).model_dump(),
        "scenes": {
            "waiting": len(clips_without_scenes(folder)),
            "working": _finding_place(folder) in _stops,
        },
        "ours": folder.analysis in _stops,
        "videos": [video.model_dump(mode="json") for video in videos],
        "cut": cut and _cut(folder, *cut),
        "unusable": files_without_a_clip(folder)
        if found.steps["scan"].status == "ready"
        else [],
    }
    return JSONResponse(
        {
            **found.model_dump(mode="json", include={"folder", "steps"}),
            "project": project_status,
            "health": _health(folder),
            "claude": chat.is_running(),
            "requests": [
                _request(each) for each in found.approvals if each.state == "pending"
            ],
            "low_storage": _low_storage(folder),
            "workflow": workflows.header(folder),
        }
    )


def _request(asked: Approval) -> dict[str, Any]:
    if asked.command == "sounds get":
        words = f"Claude wants to download the sound {asked.inputs}."
        return {"id": asked.id, "words": words}
    return {
        "id": asked.id,
        "words": "Claude asks to do something that needs your yes",
        "command": f"pmag {asked.command} {asked.inputs}",
    }


def _low_storage(folder: Folder) -> dict[str, int] | None:
    free = shutil.disk_usage(folder.root).free
    if free >= LOW_STORAGE_BYTES:
        return None
    sizes = storage(folder)
    return {"free": free, "can_free": sum(sizes[place] for place in CLEANABLE)}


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
                "at": sum(footage_span(clip)) / 2,
            }
            for clip in cut.clips
        ],
    }


def _review(request: Request) -> Response:
    folder = active_folder()
    try:
        shown = _drafts(folder, request.query_params.get("video"))
    except (UserError, OSError, ValidationError) as error:
        shown = {"error": for_page(str(error))}
    return JSONResponse(shown)


def _pitches(request: Request) -> Response:
    folder = active_folder()
    try:
        shown = _pitch_cards(folder)
    except (UserError, OSError, ValidationError) as error:
        shown = {"error": for_page(str(error))}
    return JSONResponse(shown)


def _clip_ids(folder: Folder) -> dict[str | None, str]:
    try:
        return {file.clip: file.id for file in library(folder).files}
    except (UserError, OSError, ValidationError):
        return {}


def _pitch_cards(folder: Folder) -> dict[str, Any]:
    kept = pitches(folder)
    files = _clip_ids(folder)
    cards = []
    for each in kept:
        if each.state == "revised":
            continue
        card = each.model_dump(mode="json")
        for shot, made in zip(each.storyboard, card["storyboard"], strict=True):
            made["file"] = files.get(shot.clip)
            made["at"] = still_time(shot)
        card["earlier"] = [
            old.model_dump(mode="json", include={"id", "title", "changes", "at"})
            for old in earlier_versions(kept, each.id)
        ]
        card["behind"] = behind(folder, each)
        cards.append(card)
    return {
        "pitches": cards,
        "tracks": _tracks(folder, [card["id"] for card in cards]),
    }


def _unfinished(folder: Folder) -> list[Made]:
    found = pipeline.current_cut(folder)
    videos = rendered(folder, found and found[1]).values()
    return [video for video in videos if not video.final]


def _pitch_of_each(
    folder: Folder, drafts: list[Made]
) -> dict[tuple[str, int], int | None]:
    pitch_of: dict[tuple[str, int], int | None] = {}
    for video in drafts:
        key = (video.alternative, video.revision)
        if key in pitch_of:
            continue
        pitch_of[key] = None
        with suppress(UserError, OSError, ValidationError):
            head = Head.model_validate(
                video.model_dump(include={"alternative", "revision"})
            )
            pitch_of[key] = load_revision(folder, head).pitch
    return pitch_of


def _shown_draft(video: Made) -> dict[str, Any]:
    return video.model_dump(mode="json", exclude={"current"})


def _tracks(folder: Folder, ids: list[int]) -> list[dict[str, Any]]:
    drafts = _unfinished(folder)
    newest_pitch = newest_versions(pitches(folder))
    pitch_of = {
        key: newest_pitch.get(pitch, pitch)
        for key, pitch in _pitch_of_each(folder, drafts).items()
    }
    newest = {(video.alternative, video.revision): video for video in reversed(drafts)}
    compared = [each.model_dump(mode="json") for each in variants(folder)]
    for each in compared:
        for side in each["sides"]:
            draft = newest.get((side["alternative"], side["revision"]))
            side["draft"] = draft and _shown_draft(draft)
    inside = {
        (side["alternative"], side["revision"])
        for each in compared
        for side in each["sides"]
        if side["draft"]
    }
    tracks = []
    for pitch in [*ids, None]:
        mine = [
            _shown_draft(video)
            for video in reversed(drafts)
            if pitch_of[(video.alternative, video.revision)] == pitch
            and (video.alternative, video.revision) not in inside
        ]
        side_by_side = [
            each
            for each in compared
            if newest_pitch.get(each["pitch"], each["pitch"]) == pitch
        ]
        if mine or side_by_side:
            tracks.append({"pitch": pitch, "drafts": mine, "variants": side_by_side})
    return tracks


def _numbered_drafts(folder: Folder, drafts: list[Made]) -> list[dict[str, Any]]:
    numbers = _part(lambda: cards.draft_numbers(folder, drafts))
    found = _part(lambda: comments(folder))
    own = _part(lambda: cards.made_by_hand(folder))
    shown = []
    for video in drafts:
        head = (video.alternative, video.revision)
        facts = video.model_dump(mode="json")
        if head in numbers:
            facts["number"] = numbers[head]
        if isinstance(found, list):
            facts["changed"] = cards.draft_changes(numbers, head, found, own)
            facts["open_notes"] = cards.open_notes(found, head)
        shown.append(facts)
    return shown


def _drafts(folder: Folder, wanted: str | None) -> dict[str, Any]:
    drafts = _unfinished(folder)
    newest = next((v for v in drafts if v.current), drafts[0] if drafts else None)
    shown = next((v for v in drafts if v.name == wanted), newest)
    jobs = pipeline.status(folder).jobs
    errors, timeline, remarks, same_places = [], None, [], []
    try:
        timeline = shown and _timeline(folder, shown)
        if shown:
            head = Head.model_validate(
                shown.model_dump(include={"alternative", "revision"})
            )
            same_places = cards.revisions_with_the_same_places(folder, head)
    except (UserError, OSError, ValidationError) as error:
        errors.append(str(error))
    try:
        remarks = [each.model_dump(mode="json") for each in comments(folder)]
    except (UserError, OSError, ValidationError) as error:
        errors.append(str(error))
    found = vetting_if_readable(folder) if any(v.current for v in drafts) else None
    return {
        "jobs": [_page_job(job) for job in jobs],
        "clips": progress(folder).model_dump(),
        "ours": folder.analysis in _stops,
        "drafts": _numbered_drafts(folder, drafts),
        "shown": shown and shown.name,
        "newest": newest and newest.name,
        "timeline": timeline,
        "comments": remarks,
        "same_places": same_places,
        "reference_facts": _newest_facts(folder, followed_reference(folder)),
        "vetting": found and found.model_dump(),
        **({"error": " ".join(map(for_page, errors))} if errors else {}),
    }


def _newest_facts(folder: Folder, name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    try:
        video = reference_path(folder, name)[1]
    except UserError:
        return None
    return _watched_reference(name, video)


def _watched_reference(name: str, video: Video) -> dict[str, Any]:
    return {
        **reference_row(name, video),
        "fps": round(video.fps, 3),
        "film": film.film_facts(),
    }


def _timeline(folder: Folder, video: Made) -> dict[str, Any]:
    head = Head.model_validate(video.model_dump(include={"alternative", "revision"}))
    cut = load_revision(folder, head)
    length = sum(clip.length for clip in cut.clips)
    has_song = (folder.artifacts / "beats.json").exists()
    found = presets(folder)
    known = found.formats.get(video.format)
    fps = known.fps if known else found.defaults.fps
    framing = project_settings(folder).framing.default_mode
    return {
        "fps": fps,
        "framing": (known and known.mode) or framing,
        "frames": frame_at(length, fps),
        "film": film.film_facts(),
        "length": length,
        "clips": [
            clip.model_dump(by_alias=True)
            | {"start": at, "length": clip.length, "why": cards.plain_why(clip.why)}
            for clip, at in reel_starts(cut.clips)
        ],
        "song": has_song and _heard(folder, cut.settings.song, length),
    }


def _heard(folder: Folder, settings: SongSettings, length: float) -> dict[str, Any]:
    song = load_song(folder)
    wave = load_waveform(folder)
    start, reel_start = settings.start, settings.reel_start
    end = max(start, reel_start + length)
    first, last = (round(time * wave.peaks_per_second) for time in (start, end))
    quiet = min(settings.delay, length)
    silent = round(quiet * wave.peaks_per_second)
    silence = {"band": "silence", "start": 0, "end": quiet}

    def inside(times: list[float]) -> list[float]:
        return [time - reel_start for time in times if start <= time <= end]

    return {
        "peaks": [0.0] * silent + wave.peaks[first:last],
        "peaks_per_second": wave.peaks_per_second,
        "beats": inside(song.beats),
        "downbeats": inside(song.downbeats),
        "bands": ([silence] if settings.delay else [])
        + [
            {
                "band": bar.band,
                "start": max(bar.start, start) - reel_start,
                "end": min(bar.end, end) - reel_start,
            }
            for bar in song.bars
            if min(bar.end, end) > max(bar.start, start)
        ],
    }


class InFolder(State):
    folder: Path
    workflow: str | None = None

    def open(self) -> Folder:
        folder = active_folder()
        if folder.root != self.folder:
            raise UserError("Another folder was opened. Fix: reload the page.")
        if self.workflow is not None and self.workflow != folder.workflow:
            raise UserError("Another workflow was opened. Fix: reload the page.")
        return folder


def _workflow_list(request: Request) -> Response:
    root = active_folder().root
    listed = workflows.listing(root)
    for row in listed["workflows"]:
        row["working"] = _is_claude_working_on(root, row["id"])
    return JSONResponse(listed)


def _is_claude_working_on(root: Path, workflow_id: str) -> bool:
    try:
        folder = Folder(root, workflow_id)
    except UserError:
        return False
    return _talk.is_working_on(folder)


class OneWorkflow(InFolder):
    name: str


class NewWorkflow(OneWorkflow):
    copied: bool = Field(default=False, alias="copy")


class RenamedWorkflow(OneWorkflow):
    to: str


class RestoredWorkflow(OneWorkflow):
    to: str | None = None


def _changed_workflow(
    asked: InFolder, words: list[str], change: Callable[[Path], dict[str, Any]]
) -> dict[str, Any]:
    root = asked.open().root
    with recorded(logged(["workflow", *words])):
        return change(root)


def _new_workflow(asked: NewWorkflow) -> dict[str, Any]:
    words = ["new", asked.name, *(["--copy"] if asked.copied else [])]
    running = chat.is_running_in_a_terminal()
    make = partial(
        workflows.new_workflow, name=asked.name, copy=asked.copied, chat_running=running
    )
    return _changed_workflow(asked, words, make)


def _switch_workflow(asked: OneWorkflow) -> dict[str, Any]:
    running = chat.is_running_in_a_terminal()
    switch = partial(workflows.switch_workflow, asked=asked.name, chat_running=running)
    return _changed_workflow(asked, ["switch", asked.name], switch)


def _rename_workflow(asked: RenamedWorkflow) -> dict[str, Any]:
    rename = partial(workflows.rename_workflow, asked=asked.name, name=asked.to)
    return _changed_workflow(asked, ["rename", asked.name, asked.to], rename)


def _remove_workflow(asked: OneWorkflow) -> dict[str, Any]:
    running = chat.is_running_in_a_terminal()
    remove = partial(workflows.remove_workflow, asked=asked.name, chat_running=running)
    return _changed_workflow(asked, ["remove", asked.name], remove)


def _restore_workflow(asked: RestoredWorkflow) -> dict[str, Any]:
    words = ["restore", asked.name, *(["--as", asked.to] if asked.to else [])]
    restore = partial(workflows.restore_workflow, asked=asked.name, name=asked.to)
    return _changed_workflow(asked, words, restore)


class Choose(InFolder):
    id: int


def _choose_pitch(asked: Choose) -> dict[str, Any]:
    folder = asked.open()
    with recorded(logged(["pitch", "choose", str(asked.id)])):
        choose_pitch(folder, asked.id)
    return {}


class SendBack(InFolder):
    id: int
    why: str


def _send_back(asked: SendBack) -> dict[str, Any]:
    folder = asked.open()
    why = asked.why.strip() or None
    words = ["pitch", "back", str(asked.id), *(["--why", why] if why else [])]
    with recorded(logged(words)):
        send_back(folder, asked.id, why)
    return {}


class PickVariant(InFolder):
    id: int
    side: int
    why: str


def _pick_variant(asked: PickVariant) -> dict[str, Any]:
    folder = asked.open()
    why = asked.why.strip() or None
    words = ["variant", "pick", str(asked.id), str(asked.side)]
    words += ["--why", why] if why else []
    with recorded(logged(words)):
        pick_variant(folder, asked.id, asked.side, why)
    return {}


ANSWERS_SHOWN = 5
NOT_READ = "it stopped before reading. It reads your answer when you next write to it."


def _questions(request: Request) -> Response:
    folder = active_folder()
    telling = _is_telling(folder)
    kept = asked_questions(folder)
    asked = [each for each in kept if not each.story]
    answered = sorted(
        (each for each in asked if each.answer),
        key=lambda each: each.answer.at if each.answer else each.at,
        reverse=True,
    )
    return JSONResponse(
        {
            "open": [
                _question_card(folder, each) for each in asked if each.state == "open"
            ],
            "answered": _answered_cards(folder, answered[:ANSWERS_SHOWN], telling),
            "story": _story_card(folder),
        }
    )


def _is_telling(folder: Folder) -> bool:
    now = _talk.state(folder)
    waiting = any(line.get("waiting") for line in now["lines"])
    return now["working"] or now["terminal_listens"] or waiting


def _answered_cards(
    folder: Folder, answered: list[Question], telling: bool
) -> list[dict[str, Any]]:
    said = talk.conversation(folder).lines
    return [
        _question_card(folder, each)
        | {
            "read": each.read,
            "problem": _telling_problem(said, each)
            if each.unread and not telling
            else None,
        }
        for each in answered
    ]


def _telling_problem(said: list[talk.Line], found: Question) -> str:
    telling = False
    for line in said:
        if line.from_ == "you":
            telling = _tells_of(line, found)
        elif telling and line.from_ == "pmag":
            return line.text
    return NOT_READ


def _question_card(folder: Folder, found: Question) -> dict[str, Any]:
    def shown(media: list[Media]) -> list[dict[str, Any]]:
        return [_question_picture(folder, found.media, each) for each in media]

    card: dict[str, Any] = {
        "id": found.id,
        "key": found.media.folder,
        "ask": found.ask,
        "detail": found.detail,
        "several": found.several,
        "show": shown(found.media.show),
        "options": [
            {
                "number": number,
                "label": option.label,
                "detail": option.detail,
                "show": shown(media),
            }
            for number, (option, media) in enumerate(
                zip(found.options, found.media.options, strict=True), 1
            )
        ],
    }
    if found.answer:
        card["answer"] = found.answer.model_dump(mode="json")
    return card


def _question_picture(
    folder: Folder, media: QuestionMedia, shown: Media
) -> dict[str, Any]:
    there = shown.file is not None and media_path(folder, media, shown.file).is_file()
    return {
        "kind": shown.kind,
        "src": f"/question/{media.folder}/{shown.file}" if there else None,
        "caption": shown.caption,
        "colours": shown.colours,
        "is_effect_example": shown.is_effect_example,
    }


def _question_media(request: Request) -> Response:
    folder = active_folder()
    path = saved_media(folder, **request.path_params)
    if path is None:
        raise HTTPException(404)
    return _send(folder, path)


class AnswerQuestion(InFolder):
    id: int
    key: str
    picked: list[int]
    words: str | None = None
    again: bool = False


ANSWERED_MESSAGE = (
    "I answered question {} on the page. Read it with `pmag questions --json` and "
    "carry on from it."
)
SAVED_FOR_A_TERMINAL = (
    "Your answer is saved. Claude is busy in a terminal window on this Mac, and "
    "reads it when you next write there."
)


def _answer_question(asked: AnswerQuestion) -> dict[str, Any]:
    folder = asked.open()
    words = ["questions", "answer", str(asked.id)]
    words += [part for number in asked.picked for part in ("--pick", str(number))]
    words += ["--words", asked.words] if asked.words else []
    was_waiting = _claude_waits(folder, asked.id)
    with recorded(logged(words)):
        before = question(folder, asked.id)
        after = answer_question(folder, asked.id, asked.picked, asked.words, asked.key)
    if not _is_news_for_claude(folder, before, after, asked.again):
        return {"claude": "saved"}
    return _tell_claude(folder, asked.id, was_waiting)


def _is_news_for_claude(
    folder: Folder, before: Question, after: Question, again: bool
) -> bool:
    if before.answer == after.answer:
        return again and after.unread and not _is_telling(folder)
    worded = bool(after.answer and after.answer.words)
    return before.state == "open" or worded or not has_a_cut(folder)


class ChangedStory(InFolder):
    words: str


ANOTHER_STORY_MESSAGE = "I want another story for this short film: {}"


def _change_story(asked: ChangedStory) -> dict[str, Any]:
    folder = asked.open()
    found = shown_story(folder)
    if not found or found.id:
        raise UserError("The stories have changed meanwhile.")
    words = " ".join(asked.words.split())
    words = checked_text(words, STORY_LENGTH, "What you would like", minimum=1)
    with recorded("Asked Claude for another story"):
        _talk.send(folder, ANOTHER_STORY_MESSAGE.format(words))
        save_brief(folder, {"story": ""})
    return {}


WAITER_PRINTS_SECONDS = 1.0


def _claude_waits(folder: Folder, id_: int) -> bool:
    return is_locked(wait_lock(folder, id_), fcntl.LOCK_EX)


def _read_soon(folder: Folder, id_: int) -> bool:
    end = time.monotonic() + WAITER_PRINTS_SECONDS
    while not question(folder, id_).read:
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def _tell_claude(folder: Folder, id_: int, was_waiting: bool) -> dict[str, str]:
    if _claude_waits(folder, id_) or (was_waiting and _read_soon(folder, id_)):
        return {"claude": "waiting"}
    try:
        _talk.send(folder, ANSWERED_MESSAGE.format(id_))
    except UserError as error:
        busy = str(error) == talk.BUSY_IN_A_TERMINAL
        why = SAVED_FOR_A_TERMINAL if busy else f"Your answer is saved. {error}"
        return {"claude": "later", "why": why}
    return {"claude": "told"}


_stops: dict[Path, threading.Event] = {}


def _stoppable[T](place: Path, work: Callable[[], T]) -> T:
    stop = threading.Event()
    if _stops.setdefault(place, stop) is not stop:
        raise Busy("The app is already working on this.")
    tools.stop.set(stop)
    try:
        return work()
    except KeyboardInterrupt:
        raise UserError("Stopped.") from None
    finally:
        del _stops[place]


class Stop(InFolder):
    clips: bool = False


class Render(InFolder):
    confirmed: str | None  # What the page showed before you chose the final.


def _render(asked: Render) -> dict[str, Any]:
    folder = asked.open()
    final = asked.confirmed is not None

    def work() -> dict[str, Any]:
        kind = "--final" if final else "--draft"
        with recorded(shlex.join(["render", kind])):
            made = render(folder, final=final, confirmed=asked.confirmed)
        return made.model_dump()

    return _stoppable(folder.artifacts, work)


def _made(name: str) -> tuple[Folder, Path]:
    """One of the videos that renders made. Any other file doesn't count."""
    folder = active_folder()
    for path in rendered(folder, None):
        if path.name == name:
            return folder, path
    raise HTTPException(404)


def _bars_on_offer(request: Request) -> Response:
    shapes = shapes_with_bars(*_made(request.path_params["name"]))
    return JSONResponse({"shapes": [shape.model_dump() for shape in shapes]})


class BlackBars(InFolder):
    name: str
    format: str


def _save_with_bars(asked: BlackBars) -> dict[str, Any]:
    folder = asked.open()

    def work() -> dict[str, Any]:
        words = ["black-bars", asked.name, "--formats", asked.format]
        with recorded(logged(words)):
            video = finished_video(folder, asked.name)
            files = save_with_bars(folder, video, [asked.format])
        return {"files": [str(path) for path in files]}

    return _stoppable(folder.artifacts, work)


def _changeable_by_hand(request: Request) -> Response:
    return JSONResponse(by_hand.changeable(active_folder()).model_dump(mode="json"))


class ByHandAsked(InFolder):
    alternative: str
    revision: int
    changes: by_hand.Changes


def _make_by_hand(asked: ByHandAsked) -> dict[str, Any]:
    folder = asked.open()
    head = asked_head(folder, asked.revision, asked.alternative)

    def work() -> dict[str, Any]:
        changes = json.dumps([each.model_dump() for each in asked.changes])
        of = ["--revision", str(asked.revision), "--alternative", asked.alternative]
        with recorded(logged(["by-hand", *of, changes])):
            return by_hand.make_by_hand(folder, head, asked.changes).model_dump()

    return _stoppable(folder.artifacts, work)


def _made_video(request: Request) -> Response:
    return _send(*_made(request.path_params["name"]))


class AskedDraft(NamedTuple):
    folder: Folder
    head: Head
    format: str


def _asked_draft(name: str) -> AskedDraft:
    folder, path = _made(name)
    made = rendered(folder, None)[path]
    head = Head.model_validate(made.model_dump(include={"alternative", "revision"}))
    return AskedDraft(folder, head, made.format)


def _draft_layers(request: Request) -> Response:
    folder, head, _ = _asked_draft(request.query_params.get("video", ""))
    return JSONResponse(draft_layers(folder, head).model_dump(mode="json"))


class VideoName(State):
    name: str


def _reveal(asked: VideoName) -> dict[str, Any]:
    show_in_finder(_made(asked.name)[1])
    return {}


class LookAsked(State):
    video: str
    shot: int


def _look(request: Request) -> Response:
    asked = LookAsked.model_validate(dict(request.query_params))
    folder, head, format_ = _asked_draft(asked.video)
    [pair] = look_pairs(folder, None, head, asked.shot, format_, for_page=True).shots
    return JSONResponse(
        {"without": Path(pair.without).name, "with": Path(pair.drawn_with).name}
    )


class NewSpot(State):
    x: float
    y: float
    format: Annotated[str, Field(pattern=FORMAT_NAME)]


PART_NAME = r"^[a-z0-9_/]{1,40}$"


class NewComment(InFolder):
    text: str
    start: float
    end: float | None
    alternative: str
    revision: int
    spot: NewSpot | None = None
    liked: bool = False
    part: Annotated[str, Field(pattern=PART_NAME)] | None = None
    loved: bool = False
    replaces: int | None = None


def _comment(asked: NewComment) -> dict[str, Any]:
    folder = asked.open()
    part = [] if asked.end is None else ["--to", str(asked.end)]
    of = ["--revision", str(asked.revision), "--alternative", asked.alternative]
    spot = None
    at_spot: list[str] = []
    if asked.spot:
        spot = (asked.spot.x, asked.spot.y, asked.spot.format)
        across, down = round(asked.spot.x, 4) + 0.0, round(asked.spot.y, 4) + 0.0
        at_spot = ["--x", str(across), "--y", str(down)]
        at_spot += ["--format", asked.spot.format]
    words = ["comment", "--at", str(asked.start), *part, *of, *at_spot]
    words += ["--part", asked.part] if asked.part else []
    if asked.loved:
        words += ["--love"]
    elif asked.liked:
        words += ["--like"]
    words += [] if asked.replaces is None else ["--replaces", str(asked.replaces)]
    words += ["--", asked.text]
    with recorded(logged(words)):
        made = add_comment(
            folder,
            asked.text,
            asked.start,
            asked.end,
            asked.revision,
            asked.alternative,
            spot,
            asked.liked,
            asked.part,
            asked.loved,
            asked.replaces,
        )
    return {"id": made.id}


class Reopen(InFolder):
    id: int


def _reopen(asked: Reopen) -> dict[str, Any]:
    folder = asked.open()
    with recorded(logged(["comments", "--reopen", str(asked.id)])):
        reopen_comment(folder, asked.id)
    return {}


class Keep(InFolder):
    id: int
    keep: bool


def _keep(asked: Keep) -> dict[str, Any]:
    folder = asked.open()
    found = next((each for each in comments(folder) if each.id == asked.id), None)
    taught = live_tastes(found.sort.tastes) if found and found.sort else []
    words = ["comments", "--sort", str(asked.id), *(["--keep"] if asked.keep else [])]
    words += [part for each in taught for part in ("--taste", each)]
    with recorded(logged(words)):
        keep_comment(folder, asked.id, asked.keep)
    return {}


def _kept_comments(folder: Folder) -> list[dict[str, Any]]:
    return [
        {
            "id": each.id,
            "text": each.text,
            "start": each.start,
            "end": each.end,
            "done": each.done is not None,
            "tastes": live_tastes(each.sort.tastes) if each.sort else [],
        }
        | ({"liked": True} if each.liked else {})
        for each in comments(folder)
        if each.is_kept
    ]


def _kept_or_none() -> list[dict[str, Any]]:
    try:
        return _kept_comments(active_folder())
    except (UserError, OSError, ValidationError):
        return []


def _taste(request: Request) -> Response:
    rows = taste_rows([])
    kept = _kept_or_none()
    return JSONResponse(
        {
            "taste": rows,
            "kept": kept,
            "techniques": _technique_rows(),
            "about": about_style(),
            "unsure": [each.model_dump() for each in guesses()],
        }
    )


TECHNIQUE_FACTS = {"name", "about", "shots", "length", "by", "at"}


def _technique_rows() -> list[dict[str, Any]]:
    try:
        found = techniques.every()
    except UserError:
        return []
    return [each.model_dump(mode="json", include=TECHNIQUE_FACTS) for each in found]


class NewTaste(State):
    kind: str
    topic: str
    text: str


def _add_taste(asked: NewTaste) -> dict[str, Any]:
    words = [
        "taste",
        "add",
        "--kind",
        asked.kind,
        "--topic",
        asked.topic,
        "--",
        asked.text,
    ]
    with recorded(logged(words)):
        made = add_taste(asked.kind, asked.text, asked.topic).made
    return {"id": made.id}


class EditedTaste(State):
    id: str
    text: str
    kind: str
    topic: str


def _edit_taste(asked: EditedTaste) -> dict[str, Any]:
    words = ["taste", "edit", asked.id, "--kind", asked.kind, "--topic", asked.topic]
    with recorded(logged([*words, "--", asked.text])):
        edit_taste(asked.id, text=asked.text, kind=asked.kind, topic=asked.topic)
    return {}


class RemovedTaste(State):
    id: str


def _remove_taste(asked: RemovedTaste) -> dict[str, Any]:
    with recorded(logged(["taste", "remove", asked.id])):
        remove_tastes([asked.id])
    return {}


class RemovedTechnique(State):
    name: str


def _remove_technique(asked: RemovedTechnique) -> dict[str, Any]:
    with recorded(logged(["technique", "remove", asked.name])):
        techniques.remove(asked.name)
    return {}


def _stop(asked: Stop) -> dict[str, Any]:
    folder = asked.open()
    if stop := _stops.get(folder.analysis if asked.clips else folder.artifacts):
        stop.set()
    if stop or asked.clips:
        return {}
    with recorded("render --cancel"):
        found = cancel_render(folder.artifacts / "stamps")
        if not found.cancelled:
            raise UserError(found.words)
    return {}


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


def _colour_choices(request: Request) -> Response:
    rows = colour_choices.colour_choices(active_folder())
    shown = [
        {"choice": row.choice, "hue": row.hue, "files": [f.id for f in row.files]}
        for row in rows
    ]
    return JSONResponse({"choices": shown})


def _tinted(request: Request) -> Response:
    folder = active_folder()
    query = request.query_params
    choice, hue = query.get("choice", ""), query.get("hue", "")
    if choice not in colour_choices.TINTS or hue not in map(str, range(360)):
        raise HTTPException(404)
    picture = colour_choices.tinted_picture(
        folder, _clip(folder, request), ColourChoice(choice), int(hue)
    )
    return Response(picture, media_type="image/jpeg")


def _part(read: Callable[[], Any]) -> Any:
    try:
        return read()
    except Exception as error:  # noqa: BLE001
        return {"error": for_page(str(error)) or type(error).__name__}


def _project(request: Request) -> Response:
    folder = active_folder()
    cut = _part(lambda: pipeline.current_cut(folder))
    inputs = cut[1] if isinstance(cut, tuple) else None
    return JSONResponse(
        {
            "brief": _part(lambda: _brief(folder)),
            "song": _part(lambda: _song_facts(folder)),
            "clips": _part(lambda: _clip_facts(folder)),
            "references": _part(lambda: _reference_facts(folder)),
            "videos": _part(lambda: _video_facts(folder, inputs)),
            "sheets": _part(lambda: list(_sheet_files(folder))),
        }
    )


def _video_facts(folder: Folder, inputs: str | None) -> list[dict[str, Any]]:
    newest_first = sorted(
        rendered(folder, inputs).values(), key=lambda video: video.at, reverse=True
    )
    return [video.model_dump(mode="json") for video in newest_first]


def _brief(folder: Folder) -> dict[str, Any] | None:
    found = brief(folder)
    return found.model_dump(mode="json") if found.at else None


def _song_facts(folder: Folder) -> dict[str, Any] | None:
    if not song_path(folder).is_file():
        return None
    source = load_source(folder)
    placed = song_library.placed(folder)
    stat = song_path(folder).stat()
    facts: dict[str, Any] = {
        "version": f"{stat.st_mtime_ns:x}-{stat.st_size:x}",
        "kept": source and source.kept,
        "title": placed and placed.record.title,
        "from_reference": source and source.from_reference,
        "tempo": None,
        "length": None,
        "bars": None,
    }
    if (folder.artifacts / "beats.json").exists():
        song = load_song(folder)
        facts |= {
            "tempo": tempo_of(song.beats) if len(song.beats) > 1 else None,
            "length": song.duration,
            "bars": len(song.bars),
        }
    return facts


WATCHED = re.compile(r"(.+?)-(\d+[.]\d{3})-(\d+[.]\d{3})-(.+)[.]json")


def _modified(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _oldest_first(paths: Iterable[Path]) -> list[Path]:
    dated = [(at, path) for path in paths if (at := _modified(path)) is not None]
    return [path for _, path in sorted(dated, key=lambda each: each[0])]


def _watched(folder: Folder) -> dict[str, list[dict[str, Any]]]:
    newest: dict[tuple[str, ...], Path] = {}
    latest: dict[str, str] = {}
    place = folder.analysis / "watch"
    for path in _oldest_first(place.glob("*.json")):
        if found := WATCHED.fullmatch(path.name):
            newest[found.groups()] = path
            latest[found[1]] = found[4]
    results: dict[str, list[dict[str, Any]]] = {}
    for (file, _, _, fingerprint), path in newest.items():
        if fingerprint != latest[file]:
            continue
        try:
            read = ClipResult.load(path)
        except (UserError, OSError, ValidationError):
            continue
        if read.notes:
            part = read.model_dump(mode="json", include={"start", "end", "notes"})
            results.setdefault(file, []).append(part)
    for parts in results.values():
        parts.sort(key=lambda part: part["start"])
    return results


def _loaded[Saved: State](path: Path, model: type[Saved]) -> Saved:
    return model.load(path) if path.exists() else model()


def _clip_facts(folder: Folder, read: Reading = strictly) -> list[dict[str, Any]]:
    notes = read(lambda: _loaded(folder.state / "notes.json", Notes).notes, {})
    moments = read(lambda: _loaded(folder.state / "moments.json", Moments).moments, [])
    watched = _watched(folder)
    left_out = project_settings(folder).exclude_clips
    failed = {clip: for_page(why) for clip, why in failed_clips(folder).items()}
    setup = proxy_setup(folder)
    return [
        {
            "id": file.id,
            "clip": file.clip,
            "kind": file.kind,
            "left_out": file.clip in left_out,
            "watch_failed": failed.get(file.clip or ""),
            "length": file.video and round(file.video.duration, 2),
            "shape": file.video and file.video.width / file.video.height,
            "proxy": proxy_path(folder, file, setup).is_file(),
            "note": notes[file.id].model_dump(
                mode="json", include={"text", "actor", "at"}
            )
            if file.id in notes
            else None,
            "watched": watched.get(file.id, []),
            "moments": [
                moment.model_dump(
                    mode="json", include={"start", "end", "tags", "people", "text"}
                )
                for moment in moments
                if moment.file == file.id
            ],
        }
        for file in proxies.clips(folder)
    ]


def _reference_facts(folder: Folder) -> list[dict[str, Any]]:
    return [_watched_reference(name, video) for name, video in reference_videos(folder)]


def _sheet_files(folder: Folder) -> dict[str, Path]:
    place = folder.artifacts
    found = [*place.glob("pitches/pitch-*.jpg"), *place.glob("sheets/*.jpg")]
    listed: dict[str, Path] = {}
    for path in reversed(_oldest_first(found)):
        listed.setdefault(path.name, path)
    return listed


def _added_reference(folder: Folder, name: str) -> Path:
    if not is_added(folder, name):
        raise HTTPException(404)
    return added_reference_file(folder, name)


def _reference(request: Request) -> Response:
    folder = active_folder()
    return _send(folder, _added_reference(folder, request.path_params["name"]))


def _technique_example(request: Request) -> Response:
    path = techniques.kept_file(request.path_params["name"], ".mp4")
    if path is None:
        raise HTTPException(404)
    return FileResponse(path, media_type="video/mp4")


def _sheet(request: Request) -> Response:
    folder = active_folder()
    path = _sheet_files(folder).get(request.path_params["name"])
    if not path:
        raise HTTPException(404)
    return _send(folder, path)


def _clip(folder: Folder, request: Request) -> File:
    for file in library(folder).files:
        if file.id == request.path_params["id"] and file.video:
            return file
    raise HTTPException(404)


def _send(folder: Folder, path: Path, media_type: str | None = None) -> Response:
    # A link, or an odd id in a folder from someone else, could lead elsewhere.
    inside = folder.root.resolve() / path.relative_to(folder.root)
    if path.is_file() and path.resolve() == inside:
        return FileResponse(path, media_type=media_type)
    raise HTTPException(404)


def _scenes(request: Request) -> Response:
    folder = active_folder()
    read = Forgiving()
    facts = _clip_facts(folder, read)
    found = cards.scene_cards(folder, facts, read)
    shown = {
        "scenes": found,
        **cards.scene_summary(folder, _unfinished(folder), read, found),
    }
    if read.problems:
        shown["error"] = " ".join(dict.fromkeys(read.problems))
    return JSONResponse(shown)


class PickedScene(State):
    clip: str
    start: float
    end: float


class Picked(InFolder):
    scenes: Annotated[list[PickedScene], Field(min_length=1)]
    ticked: bool
    part: tuple[float, float] | None = None


def _part_words(part: tuple[float, float]) -> list[str]:
    return ["--part", "-".join(f"{round(seconds, 3):.10g}" for seconds in part)]


def _pick_commands(
    stretches: dict[str, list[tuple[float, float]]], asked: Picked
) -> str:
    commands = []
    for clip, scenes in stretches.items():
        parts = [word for scene in scenes for word in _part_words(scene)]
        if asked.part:
            commands.append(["picks", "untick", clip, *parts])
            parts = _part_words(asked.part)
        verb = ["tick", clip, "--also"] if asked.ticked else ["untick", clip]
        commands.append(["picks", *verb, *parts])
    return "; ".join(map(logged, commands))


def _pick(asked: Picked) -> dict[str, Any]:
    folder = asked.open()
    stretches: dict[str, list[tuple[float, float]]] = {}
    for scene in asked.scenes:
        stretches.setdefault(scene.clip, []).append((scene.start, scene.end))
    with recorded(_pick_commands(stretches, asked)):
        tick_scenes(folder, stretches, asked.ticked, part=asked.part)
    return {}


class MarkedGood(InFolder):
    clip: str
    start: float
    end: float
    good: bool


def _mark_good(asked: MarkedGood) -> dict[str, Any]:
    folder = asked.open()
    part = (asked.start, asked.end)
    verb = "good" if asked.good else "not-good"
    with recorded(logged(["picks", verb, asked.clip, *_part_words(part)])):
        mark_good(folder, [asked.clip], asked.good, parts=[part])
    return {}


class MarkedDontUse(InFolder):
    clip: str
    start: float
    end: float
    dont_use: bool


def _mark_dont_use(asked: MarkedDontUse) -> dict[str, Any]:
    folder = asked.open()
    part = (asked.start, asked.end)
    back = [] if asked.dont_use else ["--take-back"]
    command = ["picks", "dont-use", asked.clip, *_part_words(part), *back]
    with recorded(logged(command)):
        mark_dont_use(folder, [asked.clip], asked.dont_use, parts=[part])
    return {}


def _undo_picks(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    with recorded("picks undo"):
        undo_changes(folder)
    return {}


def _see_picks(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    with recorded("picks seen"):
        see_changes(folder)
    return {}


class Described(InFolder):
    clip: str
    text: str


def _describe(asked: Described) -> dict[str, Any]:
    folder = asked.open()
    if not asked.text.strip():
        clip_file(folder, asked.clip)
        with recorded(logged(["notes", "remove", asked.clip])):
            if asked.clip in owner_notes(folder):
                remove_note(folder, asked.clip)
        return {}
    with recorded(logged(["notes", "set", asked.clip, "--", asked.text])):
        set_note(folder, asked.clip, asked.text)
    return {}


class Tagged(InFolder):
    clip: str
    tag: str
    on: bool


def _tag(asked: Tagged) -> dict[str, Any]:
    folder = asked.open()
    words = ["tags", "add" if asked.on else "remove", asked.tag, asked.clip]
    with recorded(logged(words)):
        change = tags.add_tags if asked.on else tags.remove_tags
        change(folder, asked.tag, [asked.clip])
    return {}


def _talk_state(request: Request) -> Response:
    folder = active_folder()
    state = _talk.state(folder)
    lines = _with_answers_as_given(folder, state["lines"])
    return JSONResponse(state | {"lines": lines})


def _with_answers_as_given(
    folder: Folder, lines: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    given = _answers_by_their_message(folder)
    return [
        line | {"text": given[line["text"]]}
        if line["from"] == "you" and line["text"] in given
        else line
        for line in lines
    ]


def _answers_by_their_message(folder: Folder) -> dict[str, str]:
    return {
        ANSWERED_MESSAGE.format(each.id): _answer_in_words(each, each.answer)
        for each in asked_questions(folder)
        if each.answer
    }


def _unread_answer_messages(folder: Folder) -> list[str]:
    return [
        ANSWERED_MESSAGE.format(each.id)
        for each in asked_questions(folder)
        if each.unread
    ]


def _answer_in_words(found: Question, answer: Answer) -> str:
    labels = ", ".join(found.options[number - 1].label for number in answer.picked)
    return " · ".join(filter(None, [labels, answer.words]))


class Said(InFolder):
    text: str


def _say(asked: Said) -> dict[str, Any]:
    folder = asked.open()
    with recorded("Sent Claude a message"):
        _talk.send(folder, asked.text)
    return {}


def _stop_talk(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    with recorded("Stopped Claude"):
        dropped = _talk.stop(folder)
    for_claude = _answers_by_their_message(folder)
    return {"dropped": [text for text in dropped if text not in for_claude]}


def _bring_talk(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    with recorded("Brought Claude from the terminal to the page"):
        _talk.bring_from_terminal(folder)
    return {}


def _wishes(request: Request) -> Response:
    folder = active_folder()
    shown = shown_wishes(folder).model_dump(mode="json")
    return JSONResponse(shown | {"story": _story_card(folder)})


def _story_card(folder: Folder) -> dict[str, Any] | None:
    found = shown_story(folder)
    if found is None:
        return None
    said = talk.conversation(folder).lines
    return found.model_dump(mode="json") | {
        "problem": _story_problem(folder, found, said),
        "wanted": _stories_are_wanted(folder, said),
    }


def _stories_are_wanted(folder: Folder, said: list[talk.Line]) -> bool:
    answered_at = [each.at for each in asked_questions(folder) if each.story]
    if drafted := cut_changed_at(folder):
        answered_at.append(drafted)
    return any(
        line.from_ == "you"
        and line.text == talk.NEXT_DRAFT_MESSAGE
        and all(line.at > at for at in answered_at)
        and (after is None or after.from_ != "pmag")
        for line, after in zip_longest(said, said[1:])
    )


def _story_problem(
    folder: Folder, found: ShownStory, said: list[talk.Line]
) -> str | None:
    if found.id is None or found.step not in ("sent", "agreed"):
        return None
    asked = question(folder, found.id)
    if not asked.unread or _is_telling(folder):
        return None
    assert asked.answer
    if found.step == "agreed" and any(
        line.from_ == "you"
        and line.text == talk.NEXT_DRAFT_MESSAGE
        and line.at >= asked.answer.at
        for line in said
    ):
        return None
    saved_for_next_draft = (
        found.step == "agreed"
        and has_a_cut(folder)
        and not any(_tells_of(line, asked) for line in said)
    )
    return None if saved_for_next_draft else _telling_problem(said, asked)


def _tells_of(line: talk.Line, found: Question) -> bool:
    assert found.answer
    message = ANSWERED_MESSAGE.format(found.id)
    return line.from_ == "you" and line.text == message and line.at >= found.answer.at


class ChangedWishes(InFolder):
    mood: str | None = None
    director: Director | None = None
    length: str | None = None
    colours: ColourChoice | None = None
    guiding_light: bool | None = None


def _wish_words(name: str, value: str | bool) -> list[str]:
    flag = name.replace("_", "-")
    if isinstance(value, bool):
        return [f"--{flag}" if value else f"--no-{flag}"]
    return [f"--{flag}", str(value)]


def _change_wishes(asked: ChangedWishes) -> dict[str, Any]:
    folder = asked.open()
    changes = asked.model_dump(exclude={"folder", "workflow"}, exclude_none=True)
    words = [word for change in changes.items() for word in _wish_words(*change)]
    with recorded(logged(["brief", "set", *words])):
        set_brief(folder, changes)
    return {}


def _make_draft(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    with recorded("Asked for the next draft"):
        permit_first_draft(folder)
        _talk.send(folder, talk.NEXT_DRAFT_MESSAGE)
    return {}


class Restored(InFolder):
    alternative: str
    revision: int


def _restore(asked: Restored) -> dict[str, Any]:
    folder = asked.open()
    words = ["edit", "restore", str(asked.revision)]
    with recorded(logged([*words, "--alternative", asked.alternative])):
        edit.restore(folder, asked.revision, asked.alternative)
    return {}


def _use_song(
    folder: Folder, words: list[str], place: Callable[[], object], *, afresh: bool
) -> None:
    with recorded(logged(["song", *words])):
        place()
        known = partial(song_library.known_beats, folder)
        analyse_song(folder, known, afresh=afresh)


def _change_song(
    folder: Folder, words: list[str], place: Callable[[], object], *, afresh: bool
) -> None:
    before = song_names(folder)
    _use_song(folder, words, place, afresh=afresh)
    after = song_names(folder)
    mark_changed_on_page(folder, "song", before and before.kept, after and after.kept)


def _add_song(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    chosen = choose_file("Choose a song, or a video with its sound", SONG_TYPES)
    if chosen:
        asked.open()
        take = partial(song_library.take, folder, chosen, None)
        _change_song(folder, [str(chosen)], take, afresh=True)
    return {"added": bool(chosen)}


class Named(InFolder):
    name: str


def _song_from_inspo(asked: Named) -> dict[str, Any]:
    folder = asked.open()
    source, _ = reference_path(folder, asked.name)
    take = partial(song_library.take_reference, folder, source, asked.name, None)
    _change_song(folder, ["--reference", asked.name], take, afresh=False)
    return {"added": True}


class OneUsedSong(State):
    id: str


class RenamedSong(OneUsedSong):
    name: str


class UsedSongInFolder(InFolder):
    id: str


def _used_songs(request: Request) -> Response:
    return JSONResponse({"songs": used_songs.list_used()})


def _use_used_song(asked: UsedSongInFolder) -> dict[str, Any]:
    folder = asked.open()
    take = partial(used_songs.take_used, folder, asked.id)
    _change_song(folder, ["--used", asked.id], take, afresh=False)
    return {"added": True}


def _rename_used_song(asked: RenamedSong) -> dict[str, Any]:
    with recorded(logged(["songs", "used", "rename", asked.id, asked.name])):
        used_songs.rename_used(asked.id, asked.name)
    return {}


def _remove_used_song(asked: OneUsedSong) -> dict[str, Any]:
    with recorded(logged(["songs", "used", "remove", asked.id])):
        used_songs.remove_used(asked.id)
    return {}


def _used_sound(request: Request) -> Response:
    try:
        path = used_songs.used_sound(request.path_params["id"])
    except UserError:
        raise HTTPException(404) from None
    return FileResponse(path, media_type="audio/flac")


def _add_inspo(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    chosen = choose_file("Choose a video you like", INSPO_TYPES)
    if chosen:
        asked.open()
        name = free_reference_name(folder, chosen)
        words = ["reference", "add", str(chosen), "--name", name]
        before = followed_reference(folder)
        with recorded(logged(words)):
            add_reference(folder, chosen, name)
        mark_changed_on_page(folder, "inspo", before, name)
    return {"added": bool(chosen)}


def _show_clips(asked: InFolder) -> dict[str, Any]:
    open_in_finder(asked.open().root)
    return {}


def _prepare(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()

    def work() -> dict[str, Any]:
        if scan_step(folder).status(needs={}).status != "ready":
            with recorded("scan"):
                scan(folder)
        with recorded("proxies"):
            return make_proxies(folder).model_dump()

    return _stoppable(folder.analysis, work)


def _finding_place(folder: Folder) -> Path:
    return folder.state / "cache/scenes"


def _find_scenes(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()

    def work() -> dict[str, Any]:
        return {"failed": find_scenes(folder)}

    return _stoppable(_finding_place(folder), work)


class Removed(InFolder):
    id: int


def _remove_comment(asked: Removed) -> dict[str, Any]:
    folder = asked.open()
    with recorded(logged(["comments", "--remove", str(asked.id)])):
        remove_comment(folder, asked.id)
    return {}


class Answered(InFolder):
    id: str
    yes: bool


def _approve(asked: Answered) -> dict[str, Any]:
    folder = asked.open()
    words = ["approve", asked.id, *([] if asked.yes else ["--decline"])]
    with recorded(logged(words)):
        answer(folder, asked.id, approve=asked.yes)
    return {}


def _clean(asked: InFolder) -> dict[str, Any]:
    folder = asked.open()
    with recorded("clean"):
        return {"freed": clean(folder, [], False)}


class GuessAnswer(State):
    id: str
    yes: bool


def _answer_guess(asked: GuessAnswer) -> dict[str, Any]:
    said = "--yes" if asked.yes else "--no"
    with recorded(logged(["taste", "unsure", "answer", asked.id, said])):
        note = answer_guess(asked.id, asked.yes)
    return {"note": note}


def _source_video(request: Request) -> tuple[Folder, Path]:
    name = request.path_params["name"]
    if request.query_params.get("kind") != "inspo":
        return _made(name)
    folder = active_folder()
    return folder, _added_reference(folder, name)


def _poster(request: Request) -> Response:
    folder, source = _source_video(request)
    return _send(folder, film.poster(folder, source))


def _film(request: Request) -> Response:
    folder, source = _source_video(request)
    path = film.frame_sheet(folder, source, request.path_params["sheet"])
    if not path:
        raise HTTPException(404)
    return _send(folder, path)
