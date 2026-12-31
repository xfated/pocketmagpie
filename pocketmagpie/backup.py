import hashlib
import io
import os
import re
import shutil
import stat
import tempfile
import time
import unicodedata
import zipfile
import zlib
from collections import defaultdict
from collections.abc import Collection, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from importlib.metadata import version as package_version
from pathlib import Path, PurePosixPath
from typing import IO, Literal

from pydantic import AwareDatetime, Field, ValidationError

from pocketmagpie.chat import installed_kit, loaded_by_claude_code, running_chat
from pocketmagpie.machines import APPROVALS_FILE
from pocketmagpie.project import project_name
from pocketmagpie.state import (
    CLEANABLE,
    MAX_STATE_FILE_BYTES,
    PORTABLE_SETTINGS,
    SCRATCH_PREFIXES,
    Appeared,
    Config,
    Folder,
    State,
    UserError,
    Workflows,
    active_folder,
    active_root,
    add_own_file,
    cleaned_folders,
    config,
    config_path,
    file_sha256,
    locked,
    refuse_devices,
    tilde,
    workflows_path,
    write_atomically,
    write_new,
)
from pocketmagpie.workflows import (
    add_workflows,
    adds_workflows,
    checked_workflow_name,
    holds_work,
)

MANIFEST_NAME = "pocketmagpie-export.json"
CONFIG_NAME = "home/config.json"
PARTS = ("home", "chat", "project")
NEVER_EXPORTED = (
    "editor",
    "engines",
    "backups",
    "models",
    "fonts",
    "samples",
    "effect-examples",
    "app.log",
    "shell.log",
    "app-start.json",
    "chat.json",
)
PROJECT_NEVER_EXPORTED = ("activity.jsonl", APPROVALS_FILE)
CHAT_SUFFIX = ".jsonl"
STATE_FOLDER = ".pocketmagpie"
WORKFLOWS_NAME = "project/workflows.json"
DEFLATED_SUFFIXES = {".json", ".jsonl", ".txt", ".md", ".cube", ".srt", ".lrc"}
CHUNK_BYTES = 1 << 20
FORMAT_BEFORE_WORKFLOWS = 1
FILE_MODE = 0o644

Source = Path | bytes
Status = Literal["new", "same", "differs"]


class Entry(State):
    bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Manifest(State):
    format: Literal[1, 2]
    made: AwareDatetime
    pmag: str
    everything: bool
    project: str | None
    files: dict[str, Entry]


@dataclass
class Exported:
    zip: Path
    files: int
    bytes: int
    skipped_links: list[str]


@dataclass
class Imported:
    added: list[str] = field(default_factory=list)
    same: int = 0
    differs: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    backup: Path | None = None
    project_files_left_out: list[str] = field(default_factory=list)


def home_root() -> Path:
    return config_path().parent


def chat_folder() -> Path:
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    # Claude Code keeps a folder's chats under its path with every other character as "-".
    return claude / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(installed_kit()))


def is_scratch(name: str) -> bool:
    return name.endswith(".lock") or name.startswith(SCRATCH_PREFIXES)


def as_the_disk_sees(name: str) -> str:
    # A Mac's disk ignores case and Unicode form in names, so "Editor" is the editor folder.
    return unicodedata.normalize("NFC", name).casefold()


def portable_config(settings: Config) -> bytes:
    kept = settings.model_dump_json(
        indent=2, include=set(PORTABLE_SETTINGS), exclude_defaults=True
    )
    return kept.encode() + b"\n"


def skipped(name: str, *, top: bool, skip_tops: tuple[str, ...]) -> bool:
    return (
        (top and name in skip_tops)
        or is_scratch(name)
        or loaded_by_claude_code(Path(name))
    )


def walked(
    root: Path, skip_tops: tuple[str, ...], left_out: Collection[Path]
) -> tuple[dict[str, Path], list[str]]:
    found: dict[str, Path] = {}
    links: list[str] = []
    for parent, folders, files in root.walk():
        top = parent == root
        for name in [*folders, *files]:
            path = parent / name
            if path in left_out or skipped(name, top=top, skip_tops=skip_tops):
                continue
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                links.append(relative)
            elif path.is_file():
                found[relative] = path
        folders[:] = [
            name
            for name in folders
            if not (parent / name).is_symlink()
            and parent / name not in left_out
            and not skipped(name, top=top, skip_tops=skip_tops)
        ]
    return found, links


def chosen(
    part: str,
    root: Path,
    skip_tops: tuple[str, ...],
    suffix: str = "",
    left_out: Collection[Path] = (),
) -> tuple[dict[str, Source], list[str]]:
    found, links = walked(root, skip_tops, left_out) if root.is_dir() else ({}, [])
    return (
        {
            f"{part}/{name}": path
            for name, path in found.items()
            if name.endswith(suffix)
        },
        [f"{part}/{name}" for name in links],
    )


def stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d-%H%M%S")


def add_member(archive: zipfile.ZipFile, name: str, source: Source) -> Entry:
    if isinstance(source, bytes):
        info = zipfile.ZipInfo(name, time.localtime()[:6])
        info.external_attr = (stat.S_IFREG | FILE_MODE) << 16
        reader: IO[bytes] = io.BytesIO(source)
    else:
        info = zipfile.ZipInfo.from_file(source, name)
        reader = source.open("rb")
    deflate = Path(name).suffix in DEFLATED_SUFFIXES
    info.compress_type = zipfile.ZIP_DEFLATED if deflate else zipfile.ZIP_STORED
    digest = hashlib.sha256()
    size = 0
    with reader, archive.open(info, "w", force_zip64=True) as out:
        while chunk := reader.read(CHUNK_BYTES):
            out.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    return Entry(bytes=size, sha256=digest.hexdigest())


def export_all(target: Path | None, *, project: bool, everything: bool) -> Exported:
    if everything and not project:
        raise UserError(
            "--everything adds the project's small copies, and no project is named. "
            "Fix: add --project."
        )
    target = target or Path.home() / "Downloads" / f"pocketmagpie-{stamp()}.zip"
    if target.exists():
        raise UserError(
            f"{tilde(target)} already exists. Fix: choose another name, or move it away."
        )
    sources, links = chosen("home", home_root(), (*NEVER_EXPORTED, "config.json"))
    if config_path().exists():
        sources[CONFIG_NAME] = portable_config(config())
    chats, chat_links = chosen("chat", chat_folder(), (), CHAT_SUFFIX)
    sources |= chats
    links += chat_links
    project_label: str | None = None
    if project:
        folder = active_folder()
        remade = {each for name in CLEANABLE for each in cleaned_folders(folder, name)}
        files, project_links = chosen(
            "project",
            folder.state,
            PROJECT_NEVER_EXPORTED,
            left_out=() if everything else remade,
        )
        sources |= files
        links += project_links
        project_label = project_name(folder)
    entries = write_zip(target, sources, everything, project_label)
    return Exported(
        zip=target,
        files=len(entries),
        bytes=sum(entry.bytes for entry in entries.values()),
        skipped_links=links,
    )


def write_zip(
    target: Path, sources: dict[str, Source], everything: bool, project: str | None
) -> dict[str, Entry]:
    refuse_link(target)
    refuse_link(target.parent)
    entries: dict[str, Entry] = {}

    def write(file: IO[bytes]) -> None:
        with zipfile.ZipFile(file, "w") as archive:
            for name, source in sorted(sources.items()):
                entries[name] = add_member(archive, name, source)
            manifest = Manifest(
                format=2,
                made=datetime.now().astimezone(),
                pmag=package_version("pocketmagpie"),
                everything=everything,
                project=project,
                files=entries,
            )
            archive.writestr(MANIFEST_NAME, manifest.model_dump_json(indent=2))

    try:
        write_new(target, write)
    except Appeared:
        raise UserError(
            f"{tilde(target)} already exists. Fix: choose another name, or move it away."
        ) from None
    return entries


def refuse_zip(why: str) -> UserError:
    return UserError(f"{why}. Fix: make the zip again with pmag export.")


def refuse_repeats(archive: zipfile.ZipFile) -> None:
    names = [as_the_disk_sees(info.filename) for info in archive.infolist()]
    if len(names) != len(set(names)):
        raise refuse_zip("The zip names one file twice")


def read_manifest(archive: zipfile.ZipFile) -> Manifest:
    try:
        info = archive.getinfo(MANIFEST_NAME)
    except KeyError:
        raise refuse_zip("The zip has no pocketmagpie-export.json") from None
    if info.file_size > MAX_STATE_FILE_BYTES:
        raise refuse_zip("The zip's manifest is too big")
    try:
        return Manifest.model_validate_json(archive.read(info))
    except ValidationError:
        raise refuse_zip("The zip's manifest is broken or from a newer pmag") from None


def refuse_unsafe_name(name: str) -> None:
    parts = name.split("/")
    unsafe = (
        name.startswith("/")
        or "\\" in name
        or "\0" in name
        or len(parts) < 2
        or parts[0] not in PARTS
        or any(part in ("", ".", "..") for part in parts)
    )
    if unsafe:
        raise refuse_zip(f"The zip has a name pmag never writes: {name!r}")
    seen = [as_the_disk_sees(part) for part in parts]
    never_written = (
        (seen[0] == "home" and seen[1] in NEVER_EXPORTED)
        or (seen[0] == "project" and seen[1] in PROJECT_NEVER_EXPORTED)
        or (seen[0] == "chat" and not seen[-1].endswith(CHAT_SUFFIX))
        or (seen == ["home", "config.json"] and name != CONFIG_NAME)
        or any(map(is_scratch, seen[1:]))
        or STATE_FOLDER in seen[1:]
        or loaded_by_claude_code(Path(*seen))
    )
    if never_written:
        raise refuse_zip(f"The zip has a name pmag never writes: {name!r}")


def checked_names(archive: zipfile.ZipFile, manifest: Manifest) -> None:
    members = set()
    for info in archive.infolist():
        if info.is_dir():
            if info.file_size:
                raise refuse_zip(f"The zip has a folder with data: {info.filename!r}")
        elif info.filename != MANIFEST_NAME:
            refuse_unsafe_name(info.filename)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise refuse_zip(f"The zip has a link: {info.filename!r}")
            members.add(info.filename)
    if members != set(manifest.files):
        odd = min(members ^ set(manifest.files))
        raise refuse_zip(f"The zip and its manifest disagree about {odd!r}")
    if manifest.project is None and any(
        name.startswith("project/") for name in members
    ):
        raise refuse_zip("The zip has project files and names no project")
    disk = {as_the_disk_sees(name) for name in members}
    for name in disk:
        if any(str(folder) in disk for folder in PurePosixPath(name).parents):
            raise refuse_zip(f"The zip has {name!r} as both a file and a folder")


def verified_copy(
    archive: zipfile.ZipFile, name: str, entry: Entry, out: IO[bytes]
) -> None:
    digest = hashlib.sha256()
    size = 0
    try:
        with archive.open(name) as source:
            while chunk := source.read(CHUNK_BYTES):
                size += len(chunk)
                if size > entry.bytes:
                    raise refuse_zip(f"{name!r} is bigger than the manifest says")
                digest.update(chunk)
                out.write(chunk)
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise refuse_zip(f"{name!r} is damaged") from None
    if size != entry.bytes or digest.hexdigest() != entry.sha256:
        raise refuse_zip(f"{name!r} does not match the manifest")


def root_of(name: str) -> Path:
    part = name.partition("/")[0]
    if part == "home":
        return home_root()
    return chat_folder() if part == "chat" else active_folder().state


def zipped_config(archive: zipfile.ZipFile, entry: Entry) -> Config:
    if entry.bytes > MAX_STATE_FILE_BYTES:
        raise refuse_zip("The zip's config is too big")
    try:
        return Config.model_validate_json(archive.read(CONFIG_NAME))
    except ValidationError:
        raise refuse_zip("The zip's settings are broken") from None


def status_of(
    archive: zipfile.ZipFile, name: str, entry: Entry, target: Path
) -> Status:
    refuse_link(target)
    refuse_devices(target)
    if not target.exists():
        return "new"
    if name == CONFIG_NAME:
        same = portable_config(zipped_config(archive, entry)) == portable_config(
            config()
        )
    else:
        same = file_sha256(target) == entry.sha256
    return "same" if same else "differs"


def refuse_other_project(manifest: Manifest) -> None:
    here = project_name(active_folder())
    if manifest.project not in (None, here):
        raise UserError(
            f"The zip's project is {manifest.project!r} and the open folder is {here!r}. "
            f"Fix: open the folder of {manifest.project!r} with pmag open, then import again."
        )


def refuse_link(path: Path) -> None:
    if path.is_symlink():
        raise UserError(f"{tilde(path)} is a link. Fix: remove the link.")


def refuse_full_disks(needs: list[tuple[Path, int]]) -> None:
    needed: defaultdict[int, int] = defaultdict(int)
    places: dict[int, Path] = {}
    for root, size in needs:
        place = root
        while not place.exists():
            place = place.parent
        disk = place.stat().st_dev
        places[disk] = place
        needed[disk] += size
    for disk, need in needed.items():
        free = shutil.disk_usage(places[disk]).free
        if need > free:
            raise UserError(
                f"The zip needs {need // 10**6} MB and {free // 10**6} MB are free. "
                "Fix: free some space."
            )


def refuse_links_between(root: Path, target: Path) -> None:
    folder = target.parent
    while folder != root:
        refuse_link(folder)
        if folder.exists() and not folder.is_dir():
            raise UserError(
                f"{tilde(folder)} is a file, and the zip needs a folder there. "
                "Fix: move the file away."
            )
        folder = folder.parent


def planned(
    archive: zipfile.ZipFile, manifest: Manifest, with_project: bool
) -> tuple[dict[str, Status], dict[str, Path], list[str]]:
    statuses: dict[str, Status] = {}
    targets: dict[str, Path] = {}
    left_out: list[str] = []
    for name, entry in manifest.files.items():
        if name.startswith("project/") and not with_project:
            left_out.append(name)
            continue
        root = root_of(name)
        target = root / name.partition("/")[2]
        refuse_links_between(root, target)
        targets[name] = target
        statuses[name] = status_of(archive, name, entry, target)
    return statuses, targets, left_out


def lock_of(name: str) -> Path | None:
    parts = name.split("/")
    return home_root() / f"{Path(parts[1]).stem}.lock" if parts[0] == "home" else None


def locks_of(manifest: Manifest, with_project: bool) -> list[Path]:
    locks = {lock for name in manifest.files if (lock := lock_of(name))}
    if with_project and any(name.startswith("project/") for name in manifest.files):
        locks |= set(active_folder().state.rglob("*.lock"))
    return sorted(locks)


def stopped_for_a_changed_file(
    target: Path, written: list[str], backup: Path | None
) -> UserError:
    return UserError(
        f"{tilde(target)} appeared or changed after it was judged, so it was kept. "
        f"The import stopped. Already written: {', '.join(written) or 'nothing'}."
        f"{backed_up(backup)} Fix: run pmag import again."
    )


def backed_up(backup: Path | None) -> str:
    return f" The old files are in {tilde(backup)}." if backup else ""


def write_member(
    archive: zipfile.ZipFile, name: str, entry: Entry, target: Path, *, new: bool
) -> None:
    if name == CONFIG_NAME:
        merged = config().model_copy(
            update={
                key: getattr(zipped_config(archive, entry), key)
                for key in PORTABLE_SETTINGS
            }
        )
        if new:
            write_new(target, lambda file: file.write(merged.file_bytes()))
        else:
            merged.save(target)
        return
    write = write_new if new else write_atomically
    write(target, lambda file: verified_copy(archive, name, entry, file), root_of(name))


def _more_workflows(
    archive: zipfile.ZipFile,
    manifest: Manifest,
    statuses: dict[str, Status],
    starts_empty: bool,
) -> Workflows | None:
    if statuses.get(WORKFLOWS_NAME) not in ("new", "differs"):
        return None
    if manifest.files[WORKFLOWS_NAME].bytes > MAX_STATE_FILE_BYTES:
        raise refuse_zip("The zip's list of workflows is too big")
    try:
        theirs = Workflows.model_validate_json(archive.read(WORKFLOWS_NAME))
        for workflow in theirs.workflows:
            checked_workflow_name(workflow.name)
    except (ValidationError, UserError):
        raise refuse_zip("The zip's list of workflows is broken") from None
    if not starts_empty and not adds_workflows(active_root(), theirs):
        statuses[WORKFLOWS_NAME] = "same"
        return None
    theirs.claude = None
    del statuses[WORKFLOWS_NAME]
    return theirs


@contextmanager
def in_this_layout(
    archive: zipfile.ZipFile, manifest: Manifest
) -> Iterator[tuple[zipfile.ZipFile, Manifest]]:
    with tempfile.TemporaryDirectory() as made:
        scratch = Path(made).resolve()
        size = sum(entry.bytes for entry in manifest.files.values())
        refuse_full_disks([(scratch, 2 * size)])
        roots = {part: scratch / part / STATE_FOLDER for part in PARTS}
        for name, entry in manifest.files.items():
            part, _, rest = name.partition("/")
            copy = partial(verified_copy, archive, name, entry)
            write_new(roots[part] / rest, copy)
        try:
            if roots["project"].exists():
                Folder(roots["project"].parent)
        except (UserError, OSError):
            raise refuse_zip("The zip's project can't be read") from None
        sources: dict[str, Source] = {}
        for part, root in roots.items():
            sources |= chosen(part, root, ())[0]
        moved = scratch / "moved.zip"
        write_zip(moved, sources, manifest.everything, manifest.project)
        with zipfile.ZipFile(moved) as now:
            yield now, read_manifest(now)


def import_all(
    zip_path: Path, *, with_project: bool, replace: bool, dry_run: bool
) -> Imported:
    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise UserError(
            f"{tilde(zip_path)} can't be read as a zip. Fix: check the path."
        ) from None
    with archive, ExitStack() as stack:
        refuse_repeats(archive)
        manifest = read_manifest(archive)
        if with_project:
            refuse_other_project(manifest)
        checked_names(archive, manifest)
        if with_project and manifest.format == FORMAT_BEFORE_WORKFLOWS:
            archive, manifest = stack.enter_context(in_this_layout(archive, manifest))
        with open(os.devnull, "wb") as discard:
            for name, entry in manifest.files.items():
                verified_copy(archive, name, entry, discard)
        if not dry_run:
            for lock in locks_of(manifest, with_project):
                stack.enter_context(locked(lock))
        statuses, targets, left_out = planned(archive, manifest, with_project)
        starts_empty = with_project and not holds_work(Folder(active_root()))
        more_workflows = _more_workflows(archive, manifest, statuses, starts_empty)
        result = Imported(project_files_left_out=left_out)
        result.added = [name for name, kind in statuses.items() if kind == "new"]
        result.same = list(statuses.values()).count("same")
        changed = [name for name, kind in statuses.items() if kind == "differs"]
        seen: dict[str, str] = {}
        if replace:
            result.replaced = changed
            seen = {name: file_sha256(targets[name]) for name in changed}
        else:
            result.differs = changed
        writing = [*result.added, *result.replaced]
        if any(name.startswith("chat/") for name in writing) and running_chat():
            raise UserError(
                "The editor chat is running and would not see the imported chats. "
                "Fix: quit the chat first, then run pmag import again."
            )
        refuse_full_disks(
            [(root_of(name), manifest.files[name].bytes) for name in writing]
            + [(home_root(), targets[name].stat().st_size) for name in result.replaced]
        )
        if more_workflows:
            result.added.append(WORKFLOWS_NAME)
        if dry_run:
            return result
        backup = home_root() / "backups" / f"import-{stamp()}"
        if result.replaced:
            result.backup = backup
        written: list[str] = []
        try:
            for name in writing:
                target = targets[name]
                new = name in result.added
                if new and (target.exists() or target.is_symlink()):
                    raise stopped_for_a_changed_file(target, written, result.backup)
                if not new:
                    if file_sha256(target) != seen[name]:
                        raise stopped_for_a_changed_file(target, written, result.backup)
                    add_own_file(target, backup / name)
                write_member(archive, name, manifest.files[name], target, new=new)
                written.append(name)
        except Appeared:
            raise stopped_for_a_changed_file(target, written, result.backup) from None
        except OSError as error:
            raise UserError(
                f"Writing stopped: {error.strerror or error}. "
                f"Already written: {', '.join(written) or 'nothing'}."
                f"{backed_up(result.backup)} "
                "Fix: deal with that, then run pmag import again."
            ) from error
        if more_workflows:
            if starts_empty:
                more_workflows.save(workflows_path(active_root()))
            else:
                add_workflows(active_root(), more_workflows)
        return result
