import hashlib
import io
import os
import re
import shutil
import stat
import time
import unicodedata
import zipfile
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import IO, Literal

from pydantic import AwareDatetime, Field, ValidationError

from pocketmagpie.chat import installed_kit
from pocketmagpie.project import project_name
from pocketmagpie.state import (
    CLEANABLE,
    MAX_STATE_FILE_BYTES,
    PORTABLE_SETTINGS,
    SCRATCH_PREFIXES,
    Config,
    State,
    UserError,
    active_folder,
    add_own_file,
    config,
    config_path,
    file_sha256,
    is_locked,
    locked,
    refuse_devices,
    tilde,
    write_atomically,
)

MANIFEST_NAME = "pocketmagpie-export.json"
CONFIG_NAME = "home/config.json"
PARTS = ("home", "chat", "project")
NEVER_EXPORTED = ("editor", "backups", "app.log", "app-start.json", "chat.json")
OPTIONAL_HOME = "models"
DEFLATED_SUFFIXES = {".json", ".jsonl", ".txt", ".md", ".cube", ".srt", ".lrc"}
CHUNK_BYTES = 1 << 20
FILE_MODE = 0o644

Source = Path | bytes


class Entry(State):
    bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Manifest(State):
    format: Literal[1]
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
    parts: list[str]
    skipped_links: list[str]


@dataclass
class Imported:
    added: list[str] = field(default_factory=list)
    same: int = 0
    differs: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    backup: Path | None = None
    left_out: list[str] = field(default_factory=list)


def home_root() -> Path:
    return Path.home() / ".pocketmagpie"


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


def walked(root: Path, skip_tops: tuple[str, ...]) -> tuple[dict[str, Path], list[str]]:
    found: dict[str, Path] = {}
    links: list[str] = []
    for parent, folders, files in root.walk():
        top = parent == root
        for name in [*folders, *files]:
            path = parent / name
            if (top and name in skip_tops) or is_scratch(name):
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
            and not is_scratch(name)
            and not (top and name in skip_tops)
        ]
    return found, links


def chosen_home_files(everything: bool) -> tuple[dict[str, Source], list[str]]:
    skip = (*NEVER_EXPORTED, "config.json", *(() if everything else (OPTIONAL_HOME,)))
    found, links = walked(home_root(), skip)
    sources: dict[str, Source] = {f"home/{name}": path for name, path in found.items()}
    if config_path().exists():
        sources[CONFIG_NAME] = portable_config(config())
    return sources, [f"home/{name}" for name in links]


def chosen(
    part: str, root: Path, skip_tops: tuple[str, ...]
) -> tuple[dict[str, Source], list[str]]:
    found, links = walked(root, skip_tops) if root.is_dir() else ({}, [])
    return (
        {f"{part}/{name}": path for name, path in found.items()},
        [f"{part}/{name}" for name in links],
    )


def default_zip() -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    return Path.home() / "Downloads" / f"pocketmagpie-{stamp}.zip"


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
    target = target or default_zip()
    if target.exists():
        raise UserError(
            f"{tilde(target)} already exists. Fix: choose another name, or move it away."
        )
    sources, links = chosen_home_files(everything)
    parts = ["home"]
    chats, chat_links = chosen("chat", chat_folder(), ())
    if chats:
        parts.append("chat")
    sources |= chats
    links += chat_links
    project_label: str | None = None
    if project:
        folder = active_folder()
        skip = () if everything else CLEANABLE
        files, project_links = chosen("project", folder.state, skip)
        sources |= files
        links += project_links
        parts.append("project")
        project_label = project_name(folder)
    entries = write_zip(target, sources, everything, project_label)
    return Exported(
        zip=target,
        files=len(entries),
        bytes=sum(entry.bytes for entry in entries.values()),
        parts=parts,
        skipped_links=links,
    )


def write_zip(
    target: Path, sources: dict[str, Source], everything: bool, project: str | None
) -> dict[str, Entry]:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".partial-{target.name}")
    try:
        with zipfile.ZipFile(partial, "w") as archive:
            entries = {
                name: add_member(archive, name, source)
                for name, source in sorted(sources.items())
            }
            manifest = Manifest(
                format=1,
                made=datetime.now().astimezone(),
                pmag=package_version("pocketmagpie"),
                everything=everything,
                project=project,
                files=entries,
            )
            archive.writestr(MANIFEST_NAME, manifest.model_dump_json(indent=2))
        os.replace(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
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
    seen = [as_the_disk_sees(part) for part in parts]
    never_written = seen[0] == "home" and (
        seen[1] in NEVER_EXPORTED or any(map(is_scratch, seen[1:]))
    )
    if unsafe or never_written:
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
    for name in manifest.files:
        refuse_unsafe_name(name)
    if members != set(manifest.files):
        odd = min(members ^ set(manifest.files))
        raise refuse_zip(f"The zip and its manifest disagree about {odd!r}")


def verified_copy(
    archive: zipfile.ZipFile, name: str, entry: Entry, out: IO[bytes] | None
) -> None:
    digest = hashlib.sha256()
    size = 0
    with archive.open(name) as source:
        while chunk := source.read(CHUNK_BYTES):
            size += len(chunk)
            if size > entry.bytes:
                raise refuse_zip(f"{name!r} is bigger than the manifest says")
            digest.update(chunk)
            if out:
                out.write(chunk)
    if size != entry.bytes or digest.hexdigest() != entry.sha256:
        raise refuse_zip(f"{name!r} does not match the manifest")


def verified(archive: zipfile.ZipFile, manifest: Manifest) -> None:
    for name, entry in manifest.files.items():
        verified_copy(archive, name, entry, None)


def target_of(name: str, with_project: bool) -> Path | None:
    part, _, rest = name.partition("/")
    if part == "home":
        return home_root() / rest
    if part == "chat":
        return chat_folder() / rest
    return active_folder().state / rest if with_project else None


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
) -> Literal["new", "same", "differs"]:
    if target.is_symlink():
        raise UserError(f"{tilde(target)} is a link. Fix: remove the link.")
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


def refuse_held_project() -> None:
    state = active_folder().state
    if any(is_locked(path) for path in state.rglob("*.lock")):
        raise UserError(
            "A command is working on this folder. Fix: try again when it is done."
        )


def refuse_full_disk(need: int) -> None:
    free = shutil.disk_usage(Path.home()).free
    if need > free:
        raise UserError(
            f"The zip needs {need // 10**6} MB and {free // 10**6} MB are free. "
            "Fix: free some space."
        )


def planned(
    archive: zipfile.ZipFile, manifest: Manifest, with_project: bool
) -> tuple[dict[str, str], dict[str, Path], list[str]]:
    statuses: dict[str, str] = {}
    targets: dict[str, Path] = {}
    left_out: list[str] = []
    for name, entry in manifest.files.items():
        target = target_of(name, with_project)
        if target is None:
            left_out.append(name)
            continue
        if (root := root_of(name)).is_symlink():
            raise UserError(f"{tilde(root)} is a link. Fix: remove the link.")
        targets[name] = target
        statuses[name] = status_of(archive, name, entry, target)
    if any(name.startswith("project/") for name in targets):
        refuse_held_project()
    return statuses, targets, left_out


def lock_of(name: str) -> Path | None:
    parts = name.split("/")
    return home_root() / f"{Path(parts[1]).stem}.lock" if parts[0] == "home" else None


def write_member(
    archive: zipfile.ZipFile, name: str, entry: Entry, target: Path
) -> None:
    if name == CONFIG_NAME:
        merged = config().model_copy(
            update={
                key: getattr(zipped_config(archive, entry), key)
                for key in PORTABLE_SETTINGS
            }
        )
        merged.save(config_path())
        return
    write_atomically(
        target,
        lambda file: verified_copy(archive, name, entry, file),
        root_of(name),
        FILE_MODE,
    )


def import_all(
    zip_path: Path, *, with_project: bool, replace: bool, dry_run: bool
) -> Imported:
    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise UserError(
            f"{tilde(zip_path)} can't be read as a zip. Fix: check the path."
        ) from None
    with archive:
        refuse_repeats(archive)
        manifest = read_manifest(archive)
        checked_names(archive, manifest)
        verified(archive, manifest)
        statuses, targets, left_out = planned(archive, manifest, with_project)
        result = Imported(left_out=left_out)
        result.added = [name for name, kind in statuses.items() if kind == "new"]
        result.same = list(statuses.values()).count("same")
        changed = [name for name, kind in statuses.items() if kind == "differs"]
        if replace:
            result.replaced = changed
        else:
            result.differs = changed
        writing = [*result.added, *result.replaced]
        refuse_full_disk(sum(manifest.files[name].bytes for name in writing))
        if dry_run or not writing:
            return result
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        backup = home_root() / "backups" / f"import-{stamp}"
        with ExitStack() as stack:
            for lock in sorted({lock for name in writing if (lock := lock_of(name))}):
                stack.enter_context(locked(lock))
            for name in writing:
                if name in result.replaced:
                    existing = config_path() if name == CONFIG_NAME else targets[name]
                    add_own_file(existing, backup / name)
                    result.backup = backup
                write_member(archive, name, manifest.files[name], targets[name])
        return result
