"""Print what `just mutate` needs: the changed functions, then the new and changed tests."""

import ast
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path


def changed_lines(base: str) -> dict[str, list[tuple[int, int]]]:
    """For each changed file, the ranges of lines that differ from `base`."""
    diff = ["git", "diff", "-U0", "--no-ext-diff", "--merge-base", base, "--", "*.py"]
    text = subprocess.run(diff, check=True, capture_output=True, text=True).stdout
    files: dict[str, list[tuple[int, int]]] = {}
    for line in text.splitlines():
        if line.startswith("+++ b/"):
            ranges = files.setdefault(line.removeprefix("+++ b/"), [])
        elif hunk := re.match(r"@@ \S+ \+(\d+)(?:,(\d+))? @@", line):
            first, count = int(hunk[1]), int(hunk[2] or 1)
            # A removal has no lines of its own: it sits between two lines.
            ranges.append((first, first + count - 1) if count else (first + 1, first))
    return files


def functions(path: Path) -> Iterator[tuple[str, int, int]]:
    """The name, first line (with decorators) and last line of each function."""
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.FunctionDef):
            starts = [node.lineno, *(mark.lineno for mark in node.decorator_list)]
            yield node.name, min(starts), node.end_lineno or node.lineno


def pick(base: str, only: str = ".") -> tuple[str, str]:
    """The mutmut patterns of changed functions, and a `-k` for the changed tests."""
    changes = changed_lines(base)

    def changed(path: Path, start: int, end: int) -> bool:
        ranges = changes.get(str(path), [])
        return any(first <= end and last >= start for first, last in ranges)

    patterns: set[str] = set()
    new: set[str] = set()
    old: set[str] = set()
    for folder in ("pocketmagpie", "scripts"):
        for path in Path(folder).rglob("*.py"):
            parts = path.with_suffix("").parts
            module = ".".join(parts).removesuffix(".__init__")
            for name, start, end in functions(path):
                if changed(path, start, end) and re.search(only, f"{module} {name}"):
                    patterns.add(f"{module}.x*{name}__mutmut_*")
    for path in Path("tests").rglob("*.py"):
        for name, start, end in functions(path):
            if name.startswith("test_"):
                (new if changed(path, start, end) else old).add(name)
    tests = " or ".join(sorted(new))
    # `-k` finds parts of names too, so it would also run old tests with longer names.
    if longer := sorted(name for name in old - new if any(n in name for n in new)):
        tests = f"({tests}) and not ({' or '.join(longer)})"
    return " ".join(sorted(patterns)), tests


if __name__ == "__main__":
    print(*pick(*sys.argv[1:]), sep="\n")
