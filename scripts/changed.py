"""Print what `just mutate` needs: the new and changed functions, then the tests."""

import ast
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

FOLDERS = ("pocketmagpie", "scripts", "tests")


def functions(code: str) -> Iterator[tuple[str, str]]:
    """The name of each function, or class and name of a method, and its source."""
    lines = code.splitlines()
    for node in ast.parse(code).body:
        owner = f"{node.name}." if isinstance(node, ast.ClassDef) else ""
        for item in node.body if isinstance(node, ast.ClassDef) else [node]:
            if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                marks = [mark.lineno for mark in item.decorator_list]
                source = lines[min([item.lineno, *marks]) - 1 : item.end_lineno]
                yield owner + item.name, "\n".join(source)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


def changed(base: str) -> Iterator[tuple[Path, str]]:
    """The functions that the branch's start didn't have, so moving one is no change."""
    start = git("merge-base", base, "HEAD").strip()
    paths = git("ls-tree", "-rz", "--name-only", start, *FOLDERS).split("\0")
    old = {
        function
        for path in paths
        if path.endswith(".py")
        for function in functions(git("show", f"{start}:{path}"))
    }
    for folder in FOLDERS:
        for file in sorted(Path(folder).rglob("*.py")):
            for name, source in functions(file.read_text()):
                if (name, source) not in old:
                    yield file, name


def pick(base: str) -> tuple[list[str], list[str]]:
    """mutmut's names of the functions, and pytest's of the tests."""
    found, tests = [], []
    for file, name in changed(base):
        owner, _, method = name.rpartition(".")
        if file.parts[0] != "tests":
            module = ".".join(file.with_suffix("").parts).removesuffix(".__init__")
            mangled = f"xǁ{owner}ǁ{method}" if owner else f"x_{name}"
            found.append(f"{module}.{mangled}__mutmut_*")
        elif method.startswith("test_"):
            tests.append(f"{file}::{name.replace('.', '::')}")
    return found, tests


if __name__ == "__main__":
    for names in pick(sys.argv[1]):
        print(*names)
