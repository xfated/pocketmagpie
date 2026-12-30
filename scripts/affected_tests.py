import ast
import json
import re
import subprocess
import sys
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from scripts.changed import Function, definitions, git, source

EVERY_TEST = (
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "justfile",
    ".github/workflows/ci.yml",
    ".github/actions/media-tools/action.yml",
    "scripts/record_uses.py",
    "scripts/affected_tests.py",
)
# Tests that read the whole program or go through a whole registry. A new or changed
# entry of one changes what they check, and no recording of an earlier run shows that.
ALWAYS_RUN = re.compile(
    r"tests/(test_(docs|help|cli|hygiene|security|effect_speed|editor\w*)\.py::"
    r"|contracts/test_\w+\.py::test_\w+_(is_listed_and_described|are_valid_and_)"
    r"|test_factory\.py::test_each_kind_finds"
    r"|test_samples\.py::test_no_name_is_both"
    r"|test_claude_skill\.py::test_every_command"
    r"|test_reel_frames\.py::test_a_frame_drawn_alone_with_any_effect)"
)
BARE_STATEMENT = "<statement>"

Refers = str | tuple[str, str]


class EveryTest(Exception):
    pass


@dataclass
class Unit:
    text: str = ""
    refers: set[Refers] = field(default_factory=set)
    mentions: set[str] = field(default_factory=set)

    def add(self, text: str, nodes: Iterable[ast.AST]) -> None:
        self.text += text + "\n"
        for node in (inner for outer in nodes for inner in ast.walk(outer)):
            if isinstance(node, ast.Name):
                self.refers.add(node.id)
            elif isinstance(node, ast.Attribute):
                self.mentions.add(node.attr)
                if isinstance(node.value, ast.Name):
                    self.refers.add((node.value.id, node.attr))
                elif isinstance(node.value, ast.Attribute):
                    self.refers.add((node.value.attr, node.attr))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                self.mentions.add(node.value.rpartition(".")[2])


@dataclass
class Module:
    functions: dict[str, Unit] = field(default_factory=dict)
    names: dict[str, Unit] = field(default_factory=dict)
    imports: dict[str, tuple[str, str]] = field(default_factory=dict)


def imported(node: ast.AST) -> Iterator[tuple[str, str, str]]:
    if isinstance(node, ast.Import):
        for alias in node.names:
            module = alias.name.rpartition(".")[2]
            yield alias.asname or alias.name.split(".")[0], "", module
    elif isinstance(node, ast.ImportFrom):
        module = (node.module or "").rpartition(".")[2]
        for alias in node.names:
            yield alias.asname or alias.name, module, alias.name


def defined(statement: ast.stmt) -> set[str]:
    names = set()
    for node in ast.walk(statement):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, Function | ast.ClassDef):
            names.add(node.name)
        names.update(name for name, _, _ in imported(node))
    return names or {BARE_STATEMENT}


def add_class(module: Module, lines: list[str], node: ast.ClassDef) -> None:
    header = [*node.decorator_list, *node.bases, *node.keywords]
    text = node.name + "".join(map(ast.dump, header))
    unit = module.names.setdefault(node.name, Unit())
    unit.add(text, header)
    for item in node.body:
        if not isinstance(item, Function):
            unit.add(source(lines, item), [item])


@cache
def parse(code: str) -> Module:
    tree, lines, module = ast.parse(code), code.splitlines(), Module()
    for name, node in definitions(tree.body):
        module.functions.setdefault(name, Unit()).add(source(lines, node), [node])
    for statement in tree.body:
        if isinstance(statement, ast.ClassDef):
            add_class(module, lines, statement)
        elif isinstance(statement, ast.Import | ast.ImportFrom):
            for name, origin, original in imported(statement):
                unit = module.names.setdefault(name, Unit())
                unit.add(f"{origin}.{original}", [])
        elif not isinstance(statement, Function) and not is_docstring(statement):
            for name in defined(statement):
                unit = module.names.setdefault(name, Unit())
                unit.add(source(lines, statement), [statement])
    for inner in ast.walk(tree):
        for name, origin, original in imported(inner):
            module.imports[name] = origin, original
    return module


def is_docstring(statement: ast.stmt) -> bool:
    return isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)


# One git for all files: a start of git for each took 30 s for the whole program.
def contents(blobs: list[str]) -> Iterator[str]:
    command = ["git", "cat-file", "--batch"]
    asked = "".join(f"{blob}\n" for blob in blobs).encode()
    answer = subprocess.run(command, input=asked, capture_output=True, check=True)
    rest = answer.stdout
    for _ in blobs:
        header, _, rest = rest.partition(b"\n")
        size = int(header.split()[2])
        yield rest[:size].decode()
        rest = rest[size + 1 :]


def files_at(commit: str) -> dict[str, str]:
    entries = git("ls-tree", "-rz", "--full-tree", commit).split("\0")
    return {
        path: entry.split()[2]
        for entry, _, path in (line.partition("\t") for line in entries if line)
    }


def module_name(path: str) -> str:
    file = Path(path)
    return file.parent.name if file.stem == "__init__" else file.stem


Place = tuple[str, str]
Referrer = tuple[str, bool, str]


class Index:
    def __init__(self, tree: dict[str, Module]) -> None:
        self.referrers_in_file: defaultdict[tuple[str, Refers], list[Referrer]]
        self.referrers_in_file = defaultdict(list)
        self.referrers_anywhere: defaultdict[Refers, list[Referrer]]
        self.referrers_anywhere = defaultdict(list)
        self.importers: defaultdict[Place, list[Place]] = defaultdict(list)
        self.reexporters: defaultdict[Place, list[Place]] = defaultdict(list)
        self.aliases: defaultdict[str, list[Place]] = defaultdict(list)
        self.kept_attributes: set[Refers] = set()
        for path, module in tree.items():
            for is_function, units in ((True, module.functions), (False, module.names)):
                for name, unit in units.items():
                    for refers in unit.refers:
                        self.referrers_in_file[path, refers].append(
                            (path, is_function, name)
                        )
                        self.referrers_anywhere[refers].append(
                            (path, is_function, name)
                        )
                    if not is_function:
                        self.kept_attributes |= unit.refers
            for alias, (origin, original) in module.imports.items():
                self.aliases[original].append((path, alias))
                self.importers[origin, original].append((path, alias))
                if alias in module.names:
                    self.reexporters[origin, original].append((path, alias))

    def known_as(self, path: str, name: str) -> list[Place]:
        found = [(path, name)]
        for where, known in found:
            again = self.reexporters.get((module_name(where), known), [])
            found += [place for place in again if place not in found]
        return found

    def referrers(self, path: str, name: str) -> set[Referrer]:
        module = module_name(path)
        found = {*self.referrers_in_file.get((path, name), [])}
        found.update(self.referrers_anywhere.get((module, name), []))
        for other, alias in self.aliases.get(module, []):
            found.update(self.referrers_in_file.get((other, (alias, name)), []))
        for other, alias in self.importers.get((module, name), []):
            found.update(self.referrers_in_file.get((other, alias), []))
        return {each for each in found if (each[0], each[2]) != (path, name)}

    def kept_at_module_level(self, path: str, function: str) -> bool:
        owner, _, name = function.rpartition(".")
        if owner:
            return (owner, name) in self.kept_attributes
        return any(
            not is_function
            for place in self.known_as(path, function)
            for _, is_function, _ in self.referrers(*place)
        )


def methods_of(module: Module, path: str, class_name: str) -> set[str]:
    return {
        f"{path}::{function}"
        for function in module.functions
        if function.startswith(f"{class_name}.")
    }


@dataclass
class Changed:
    functions: set[str] = field(default_factory=set)
    whole_files: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    listed_folders: set[str] = field(default_factory=set)
    folders_around: set[str] = field(default_factory=set)
    python: bool = False

    def touches(self, use: str) -> bool:
        kind, _, path = use.partition(" ")
        if use == "another python":
            return self.python
        if kind == "file":
            return path in self.files
        if kind == "folder":
            return path in self.listed_folders
        if kind == "beside":
            return path in self.files or str(Path(path).parent) in self.folders_around
        file, _, function = use.partition("::")
        function = function.split(".<locals>")[0]
        return file in self.whole_files or f"{file}::{function}" in self.functions


def changed_names(
    old: dict[str, Module],
    new: dict[str, Module],
    paths: Iterable[str],
    at_import: set[str],
    changed: Changed,
) -> None:
    index = Index(old)
    kept: deque[Place] = deque()
    gone: set[str] = set()

    def keep_name(path: str, name: str) -> None:
        changed.functions |= methods_of(old[path], path, name)
        kept.append((path, name))

    for path in paths:
        before, after = old.get(path, Module()), new.get(path, Module())
        for name in before.functions.keys() | after.functions.keys():
            was, now = before.functions.get(name), after.functions.get(name)
            if was and now and was.text == now.text:
                continue
            function = f"{path}::{name}"
            changed.functions.add(function)
            owner = name.rpartition(".")[0]
            if not now:
                gone.add(name.rpartition(".")[2])
            if not was:
                if owner in before.names:
                    keep_name(path, owner)
            elif function in at_import or index.kept_at_module_level(path, name):
                kept.append((path, name.split(".")[0]))
        if before.names.get(BARE_STATEMENT) != after.names.get(BARE_STATEMENT):
            kept.append((path, BARE_STATEMENT))
        for name in before.names.keys() - {BARE_STATEMENT}:
            later = after.names.get(name)
            if later and later.text == before.names[name].text:
                continue
            if not later:
                gone.add(name)
            keep_name(path, name)
            changed.functions.add(f"{path}::{name}")

    for path, module in old.items():
        for name, unit in module.functions.items():
            if gone & unit.mentions:
                changed.functions.add(f"{path}::{name}")
        for name, unit in module.names.items():
            if gone & unit.mentions:
                kept.append((path, name))

    seen: set[Place] = set()
    while kept:
        path, name = kept.popleft()
        if (path, name) in seen:
            continue
        seen.add((path, name))
        if name == BARE_STATEMENT:
            changed.whole_files.add(path)
            continue
        kept.extend(index.known_as(path, name))
        for other, is_function, referrer in index.referrers(path, name):
            if referrer == BARE_STATEMENT and f"{path}::{name}" in at_import:
                raise EveryTest(f"{path}::{name} changed, which a module calls")
            if not is_function:
                kept.append((other, referrer))
                continue
            function = f"{other}::{referrer}"
            changed.functions.add(function)
            if function in at_import:
                kept.append((other, referrer.split(".")[0]))


def folders_of(path: str) -> list[str]:
    return [str(folder) for folder in Path(path).parents]


def in_program(folder: str) -> bool:
    return Path(folder).parts[:1] == ("pocketmagpie",)


def compare(commit: str, at_import: set[str]) -> Changed:
    before, after = files_at(commit), files_at("HEAD")
    paths = {
        path
        for path in before.keys() | after.keys()
        if before.get(path) != after.get(path)
    }
    kept_folders = {
        folder for path in before.keys() & after.keys() for folder in folders_of(path)
    }
    changed = Changed(files=paths)
    for path in sorted(paths):
        if path in EVERY_TEST or Path(path).name == "conftest.py":
            raise EveryTest(f"{path} changed")
        if f"file {path}" in at_import and not path.endswith(".py"):
            raise EveryTest(f"{path} changed, which is read at import")
        changed.folders_around.update(
            folder for folder in folders_of(path) if in_program(folder)
        )
        changed.python |= path.endswith(".py") or path.startswith("pocketmagpie/")
        if path.endswith(".py") or (path in before) == (path in after):
            continue
        for folder in folders_of(path):
            if in_program(folder) and f"folder {folder}" in at_import:
                raise EveryTest(f"{path} came or went in a folder listed at import")
            changed.listed_folders.add(folder)
            if folder in kept_folders:
                break

    def parsed(files: dict[str, str], wanted: Iterable[str]) -> dict[str, Module]:
        python = [path for path in wanted if path.endswith(".py") and path in files]
        codes = contents([files[path] for path in python])
        return dict(zip(python, map(parse, codes), strict=True))

    old, new = parsed(before, before), parsed(after, paths)
    changed_names(old, new, [p for p in paths if p.endswith(".py")], at_import, changed)
    return changed


@dataclass
class Recorded:
    uses: set[str]
    shared: list[str]
    template: bool


@dataclass
class Saved:
    tests: dict[str, Recorded] = field(default_factory=dict)
    fixtures: dict[str, set[str]] = field(default_factory=dict)
    at_import: set[str] = field(default_factory=set)
    commit: str = ""

    @classmethod
    def read(cls, path: Path) -> "Saved":
        data = json.loads(path.read_text())
        names = data["names"]

        def named(numbers: list[int]) -> set[str]:
            return {names[number] for number in numbers}

        return cls(
            {
                test: Recorded(named(found["uses"]), found["shared"], found["template"])
                for test, found in data["tests"].items()
            },
            {name: named(uses) for name, uses in data["fixtures"].items()},
            named(data["at_import"]),
            data.get("commit", ""),
        )

    def write(self, path: Path) -> None:
        numbers: dict[str, int] = {}

        def numbered(uses: set[str]) -> list[int]:
            return sorted(numbers.setdefault(use, len(numbers)) for use in sorted(uses))

        data: dict[str, Any] = {
            "commit": self.commit,
            "tests": {
                test: {
                    "uses": numbered(found.uses),
                    "shared": found.shared,
                    "template": found.template,
                }
                for test, found in self.tests.items()
            },
            "fixtures": {name: numbered(uses) for name, uses in self.fixtures.items()},
            "at_import": numbered(self.at_import),
        }
        path.write_text(json.dumps({**data, "names": [*numbers]}))

    def everything_used(self) -> Iterator[tuple[str, set[str]]]:
        of_templates: dict[str, set[str]] = {}
        all_of = {}
        for test, found in self.tests.items():
            uses = found.uses | {test.split("[")[0]}
            file = test.partition("::")[0]
            for fixture in found.shared:
                uses |= self.fixtures.get(fixture, set())
            if found.template:
                of_templates.setdefault(file, set()).update(uses)
            all_of[test] = uses
        for test, uses in all_of.items():
            if self.tests[test].template:
                uses |= of_templates[test.partition("::")[0]]
            yield test, uses


def unaffected(saved: Saved) -> list[str]:
    changed = compare(saved.commit, saved.at_import)
    return [
        test
        for test, uses in saved.everything_used()
        if not ALWAYS_RUN.match(test) and not any(map(changed.touches, uses))
    ]


def read_unaffected(uses: Path) -> tuple[Saved, list[str]] | None:
    try:
        saved = Saved.read(uses)
        return saved, unaffected(saved)
    except (
        EveryTest,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        SyntaxError,
        subprocess.CalledProcessError,
    ) as why:
        print(f"All tests run: {why!r}", file=sys.stderr)
        return None


def skip(uses: Path) -> None:
    if found := read_unaffected(uses):
        saved, tests = found
        print(
            f"Skips {len(tests)} of {len(saved.tests)} recorded tests.", file=sys.stderr
        )
        for test in tests:
            print(test)


def join(uses: Path, folder: Path) -> None:
    joined, skipped = read_unaffected(uses) or (Saved(), [])
    joined.tests = {test: joined.tests[test] for test in skipped}
    new = Saved()
    for file in sorted(folder.rglob("*.json")):
        part = Saved.read(file)
        new.tests |= part.tests
        for name, found in part.fixtures.items():
            new.fixtures.setdefault(name, set()).update(found)
        new.at_import |= part.at_import
    joined.tests |= new.tests
    joined.fixtures |= new.fixtures
    joined.at_import = new.at_import or joined.at_import
    joined.commit = git("rev-parse", "HEAD").strip()
    joined.write(uses)


if __name__ == "__main__":
    command, uses, *folder = sys.argv[1:]
    if command == "skip":
        skip(Path(uses))
    elif command == "join" and folder:
        join(Path(uses), Path(folder[0]))
    else:
        sys.exit("Use: affected_tests skip <uses.json> | join <uses.json> <folder>")
