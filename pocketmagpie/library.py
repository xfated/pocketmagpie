import hashlib
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from functools import cache, wraps
from pathlib import Path

from pocketmagpie.state import (
    State,
    UserError,
    add_own_file,
    file_hash,
    locked,
    refuse_claude_import,
    refuse_devices,
    tilde,
)

MISSING = "missing"
MOST_NAME_LENGTH = 40


def name_rule(characters: str) -> str:
    return rf"^[{characters}]{{1,{MOST_NAME_LENGTH}}}$"


def digest(content: bytes) -> str:
    return hashlib.blake2b(content).hexdigest()[:32]


@dataclass(frozen=True)
class Library[Facts]:
    kind: str
    folder_name: str
    suffixes: Collection[str]
    most_bytes: int
    name_rule: str
    name_help: str
    read_facts: Callable[[Path], Facts]
    store: Callable[[Path, Path], None] = add_own_file
    stored_suffix: str | None = None

    @property
    def folder(self) -> Path:
        return Path.home() / ".pocketmagpie" / self.folder_name

    def refuse_linked(self) -> None:
        # A linked folder would let a kept file, or its record, be read from or
        # written to wherever the link leads.
        if self.folder.is_symlink():
            raise UserError(f"{tilde(self.folder)} is a link. Fix: remove the link")

    @property
    def lock(self) -> Path:
        return self.folder.parent / f"{self.folder_name}.lock"

    @property
    def _listed_suffixes(self) -> Collection[str]:
        return {self.stored_suffix} if self.stored_suffix else self.suffixes

    def _found(self) -> dict[str, Path]:
        found: dict[str, Path] = {}
        for path in sorted(self.folder.glob("*.*")):
            if path.suffix.lower() in self._listed_suffixes:
                found.setdefault(path.stem, path)
        return found

    def path(self, name: str) -> Path | None:
        return self._found().get(name)

    def names(self) -> list[str]:
        return sorted(self._found())

    def check(self, name: str) -> Path:
        found = self.path(name)
        if found is None:
            raise UserError(
                f"There is no {self.kind} called {name}. Fix: choose from "
                f"{', '.join(self.names()) or 'none yet'} (pmag {self.folder_name} "
                f"list), or pmag {self.folder_name} add <file>"
            )
        self.read_facts(found)
        return found

    def entries(self) -> list[tuple[str, Path, Facts]]:
        rows = []
        for name, path in self._found().items():
            try:
                rows.append((name, path, self.read_facts(path)))
            except UserError:
                continue
        return rows

    def default_name(self, source: Path) -> str:
        letters = (
            c if re.fullmatch(self.name_rule, c) else "_" for c in source.stem.lower()
        )
        return "".join(letters)[:MOST_NAME_LENGTH]

    def check_source(self, source: Path) -> str:
        if not source.is_file():
            raise UserError(
                f"{source.name} is not a file. Fix: give the path of a {self.kind}"
            )
        refuse_devices(source)
        suffix = source.suffix.lower()
        if suffix not in self.suffixes:
            raise UserError(
                f"{source.name} is not a {self.kind} file. Fix: use one of "
                f"{', '.join(sorted(self.suffixes))}"
            )
        if source.stat().st_size > self.most_bytes:
            raise UserError(
                f"{source.name} is too large (over {self.most_bytes // 2**20} MB) "
                f"for a {self.kind}"
            )
        return suffix

    def check_name(self, name: str) -> None:
        if not re.fullmatch(self.name_rule, name):
            raise UserError(
                f"The name {name!r} is not allowed. Fix: --name with 1 to "
                f"{MOST_NAME_LENGTH} {self.name_help}"
            )

    def check_free(self, name: str) -> None:
        self.check_name(name)
        if self.path(name):
            self._refuse(name)

    def _refuse(self, name: str) -> None:
        raise UserError(f"The name {name} is already used. Fix: choose another --name")

    def _taken(self, name: str) -> bool:
        return self.path(name) is not None or (self.folder / f"{name}.json").exists()

    def refuse_taken(self, name: str) -> None:
        if self._taken(name):
            self._refuse(name)

    def free_name(self, wanted: str | None, source: Path) -> str:
        if wanted is not None:
            self.refuse_taken(wanted)
            return wanted
        base = self.default_name(source)
        if not re.search("[a-z0-9]", base):
            base = self.kind
        name, number = base, 1
        while self._taken(name):
            number += 1
            ending = f"_{number}"
            name = base[: MOST_NAME_LENGTH - len(ending)] + ending
        return name

    def add(self, source: Path, name: str | None) -> Path:
        refuse_claude_import(self.folder_name)
        name = name or self.default_name(source)
        suffix = self.check_source(source)
        self.check_name(name)
        self.read_facts(source)
        target = self.folder / f"{name}{self.stored_suffix or suffix}"
        with locked(self.lock):
            self.check_free(name)
            self.store(source, target)
        return target

    def hashes(self, names: set[str]) -> dict[str, str]:
        found = {}
        for name in sorted(names):
            path = self.path(name)
            found[f"{self.folder_name}/{name}"] = hash_of(path) if path else MISSING
        return found


def record_file(path: Path) -> Path:
    return path.with_suffix(".json")


def odd_record(path: Path) -> bool:
    record = record_file(path)
    return record.is_symlink() or (record.exists() and not record.is_file())


def plain_record(path: Path) -> Path | None:
    record = record_file(path)
    return None if odd_record(path) or not record.is_file() else record


def write_with_record(
    target: Path, record: State, write: Callable[[Path], object]
) -> None:
    file = record_file(target)
    record.save(file)
    try:
        write(target)
    except BaseException:
        file.unlink(missing_ok=True)
        raise


def read_once_until_changed[Found](
    read: Callable[[Path], Found],
) -> Callable[[Path], Found]:
    @cache
    def read_at(path: Path, modified_ns: int, size_bytes: int) -> Found:
        return read(path)

    @wraps(read)
    def reading(path: Path) -> Found:
        if not path.exists():
            return read(path)
        found = path.stat()
        return read_at(path, found.st_mtime_ns, found.st_size)

    return reading


hash_of = read_once_until_changed(file_hash)
