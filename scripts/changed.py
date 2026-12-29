import ast
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

FOLDERS = ("pocketmagpie", "scripts", "tests")
Function = ast.FunctionDef | ast.AsyncFunctionDef


def definitions(
    body: list[ast.stmt], owner: str = ""
) -> Iterator[tuple[str, Function]]:
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield from definitions(node.body, f"{owner}{node.name}.")
        elif isinstance(node, Function):
            yield owner + node.name, node


def source(lines: list[str], node: ast.stmt) -> str:
    marks = [mark.lineno for mark in getattr(node, "decorator_list", [])]
    return "\n".join(lines[min([node.lineno, *marks]) - 1 : node.end_lineno])


def functions(code: str) -> Iterator[tuple[str, str]]:
    lines = code.splitlines()
    for name, node in definitions(ast.parse(code).body):
        yield name, source(lines, node)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


def changed(base: str) -> Iterator[tuple[Path, str]]:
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
