import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pocketmagpie import chat
from pocketmagpie.state import config_path, replace_file

SYNTHETIC = Path(__file__).parents[1] / "tests/synthetic"
SONG = "clicks.flac"
SCENARIOS = {
    "brief": (
        f"{chat.FIRST_MESSAGE} My answers, so you need not ask: a 20 second vertical reel "
        "of these clips, calm, no text. Save it with pmag brief set, then stop without "
        "pitching."
    ),
    "study": (
        "The brief is saved. Study the clips for it, save notes and moments as the skills "
        "say, then stop."
    ),
}
SETUP = [["scan"], ["proxies"], ["song", SONG]]


def scenario_command(text: str, cap: float, model: str | None) -> list[str]:
    flags = ["-p", "--output-format", "json", "--no-session-persistence"]
    flags += ["--max-budget-usd", str(cap)]
    if model:
        flags += ["--model", model]
    return [*chat.COMMAND[:-2], *flags, "--", text]


def pmag(args: Sequence[str], cwd: Path) -> None:
    env = {key: value for key, value in os.environ.items() if key != "PMAG_ACTOR"}
    command = [sys.executable, "-m", "pocketmagpie", *args]
    subprocess.run(command, cwd=cwd, env=env, check=True)


def prepare(folder: Path) -> None:
    for name in (*sorted(SYNTHETIC.glob("*.mp4")), *SYNTHETIC.glob("*.mov")):
        shutil.copy(name, folder)
    shutil.copy(SYNTHETIC / SONG, folder)
    pmag(["open", str(folder)], folder)
    for step in SETUP:
        pmag(step, folder)


def row_from(name: str, result: dict[str, Any]) -> dict[str, Any]:
    usage = result.get("usage", {})
    return {
        "scenario": name,
        "input_tokens": usage.get("input_tokens", 0),
        "cache_creation_input_tokens": usage.get("cache_creation_input_tokens", 0),
        "cache_read_input_tokens": usage.get("cache_read_input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "total_cost_usd": result.get("total_cost_usd"),
        "num_turns": result.get("num_turns"),
        "duration_ms": result.get("duration_ms"),
        "is_error": result.get("is_error"),
        "subtype": result.get("subtype"),
        "models": sorted(result.get("modelUsage", {})),
        "permission_denials": len(result.get("permission_denials", [])),
    }


def run_scenario(name: str, cap: float, model: str | None) -> dict[str, Any]:
    env = dict(os.environ) | {"PMAG_ACTOR": "claude"}
    done = subprocess.run(
        scenario_command(SCENARIOS[name], cap, model),
        cwd=chat.installed_kit(),
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        return row_from(name, json.loads(done.stdout))
    except json.JSONDecodeError:
        raise SystemExit(f"claude gave no JSON for {name} (exit {done.returncode}).")


def version() -> str:
    done = subprocess.run(
        ["claude", "--version"], check=False, capture_output=True, text=True
    )
    return done.stdout.strip()


def table(rows: list[dict[str, Any]]) -> str:
    head = f"{'scenario':<8} {'input':>7} {'cache write':>12} {'cache read':>11} {'output':>7} {'cost $':>8} {'turns':>5} {'sec':>6}  notes"
    lines = [head]
    for row in rows:
        notes = [row["subtype"] or ""]
        if row["permission_denials"]:
            notes.append(f"DENIED x{row['permission_denials']}: pmag was refused")
        seconds = (row["duration_ms"] or 0) / 1000
        lines.append(
            f"{row['scenario']:<8} {row['input_tokens']:>7} "
            f"{row['cache_creation_input_tokens']:>12} {row['cache_read_input_tokens']:>11} "
            f"{row['output_tokens']:>7} {row['total_cost_usd'] or 0:>8.4f} "
            f"{row['num_turns'] or 0:>5} {seconds:>6.1f}  {' '.join(notes).strip()}"
        )
    return "\n".join(lines)


def measure(cap: float, model: str | None) -> list[dict[str, Any]]:
    before = config_path().read_bytes() if config_path().exists() else None
    chat.install_kit()
    try:
        with tempfile.TemporaryDirectory() as temporary:
            prepare(Path(temporary).resolve())
            return [run_scenario(name, cap, model) for name in SCENARIOS]
    finally:
        if before is None:
            config_path().unlink(missing_ok=True)
        else:
            replace_file(config_path(), before)


def save(summary: dict[str, Any]) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = Path.home() / f".pocketmagpie/measurements/tokens-{stamp}.json"
    replace_file(path, json.dumps(summary, indent=2).encode())
    return path


def confirm(total: float) -> None:
    print(f"This can cost up to ${total:.2f} in total.", flush=True)
    if sys.stdin.isatty() and input("Run it? [y/N] ").strip().lower() != "y":
        raise SystemExit("Stopped.")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Run the editor session on two fixed scenarios and print the tokens used. Costs money."
    )
    parser.add_argument("cap", type=float, help="Most dollars one run may cost.")
    parser.add_argument("--model")
    parser.add_argument("--yes", action="store_true", help="Don't ask first.")
    parser.add_argument("--json", action="store_true", help="Print the saved object.")
    args = parser.parse_args(argv)
    if os.environ.get("CI"):
        raise SystemExit("Run by hand, never in CI.")
    if not shutil.which("claude"):
        raise SystemExit(chat.CLAUDE_MISSING)
    if not args.yes:
        confirm(args.cap * len(SCENARIOS))
    rows = measure(args.cap, args.model)
    summary = {"claude_version": version(), "cap_usd": args.cap, "rows": rows}
    path = save(summary)
    if args.json:
        print(json.dumps(summary, indent=2))
        return
    print(f"Claude Code {summary['claude_version']}")
    print(table(rows))
    print(f"Saved to {path.name} in {path.parent}")


if __name__ == "__main__":
    main()
