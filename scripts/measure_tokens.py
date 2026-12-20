import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pocketmagpie import chat
from pocketmagpie.state import (
    RECENT_FOLDERS_LIMIT,
    Folder,
    config,
    config_lock,
    config_path,
    locked,
    replace_file,
)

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
TOKEN_FIELDS = (
    "inputTokens",
    "cacheCreationInputTokens",
    "cacheReadInputTokens",
    "outputTokens",
)


def scenario_command(text: str, cap: float, model: str | None) -> list[str]:
    flags = ["-p", "--output-format", "json", "--no-session-persistence"]
    flags += ["--max-budget-usd", str(cap)]
    if model:
        flags += ["--model", model]
    return [*chat.COMMAND[:-2], *flags, "--", text]


def last_lines(text: str) -> str:
    return " | ".join(text.strip().splitlines()[-3:])


def pmag(args: Sequence[str], cwd: Path) -> str:
    env = os.environ | {"PMAG_ACTOR": "you-terminal"}
    command = [sys.executable, "-m", "pocketmagpie", *args]
    done = subprocess.run(
        command, cwd=cwd, env=env, check=False, capture_output=True, text=True
    )
    if done.returncode:
        raise SystemExit(
            f"pmag {' '.join(args)} failed: {last_lines(done.stderr or done.stdout)}"
        )
    return done.stdout


def prepare(folder: Path) -> None:
    clips = sorted([*SYNTHETIC.glob("*.mp4"), *SYNTHETIC.glob("*.mov")])
    for clip in clips:
        shutil.copy(clip, folder)
    shutil.copy(SYNTHETIC / SONG, folder)
    pmag(["open", str(folder)], folder)
    scan = json.loads(pmag(["scan", "--json"], folder))
    scanned = scan["videos"]
    proxies = json.loads(pmag(["proxies", "--json"], folder))
    ready = proxies["ready"]
    if scanned != len(clips) or ready != len(clips):
        unreadable = sorted(set(scan.get("unreadable", {}).values()))
        warnings = sorted({str(warning) for warning in proxies.get("warnings", [])})
        details = [
            f"{label}: {'; '.join(found)}."
            for label, found in (("Unreadable", unreadable), ("Warnings", warnings))
            if found
        ]
        raise SystemExit(
            f"Setup skipped clips: copied {len(clips)}, scanned {scanned}, proxies {ready}. "
            + " ".join(details)
        )
    pmag(["song", SONG], folder)


def row_from(name: str, result: dict[str, Any]) -> dict[str, Any]:
    row = {
        "scenario": name,
        "total_cost_usd": result.get("total_cost_usd"),
        "num_turns": result.get("num_turns"),
        "duration_ms": result.get("duration_ms"),
        "is_error": result.get("is_error"),
        "subtype": result.get("subtype"),
        "permission_denials": len(result.get("permission_denials", [])),
        "modelUsage": result.get("modelUsage", {}),
    }
    if result.get("is_error"):
        row["error"] = " ".join(str(result.get("result") or "").split())[:200]
    return row


def error_row(name: str, error: str) -> dict[str, Any]:
    return {"scenario": name, "error": error}


def run_scenario(name: str, cap: float, model: str | None) -> dict[str, Any]:
    done = subprocess.run(
        scenario_command(SCENARIOS[name], cap, model),
        cwd=chat.installed_kit(),
        env=chat.session_env(),
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        return row_from(name, json.loads(done.stdout))
    except json.JSONDecodeError:
        return error_row(
            name,
            f"claude gave no JSON (exit {done.returncode}): {last_lines(done.stderr)}",
        )


def blocker(row: dict[str, Any]) -> str | None:
    if "budget" in (row.get("subtype") or ""):
        return "stopped at the budget"
    if row.get("is_error"):
        return "ended with an error"
    if row.get("error"):
        return "failed"
    if row["permission_denials"]:
        return "was refused pmag"
    return None


def token_totals(row: dict[str, Any]) -> dict[str, int]:
    totals = dict.fromkeys(TOKEN_FIELDS, 0)
    for usage in row["modelUsage"].values():
        for field in TOKEN_FIELDS:
            totals[field] += usage.get(field, 0)
    return totals


def version() -> str:
    done = subprocess.run(
        ["claude", "--version"], check=False, capture_output=True, text=True
    )
    return done.stdout.strip()


def table(rows: list[dict[str, Any]]) -> str:
    head = f"{'scenario':<8} {'input':>7} {'cache write':>12} {'cache read':>11} {'output':>7} {'total':>8} {'cost $':>8} {'turns':>5} {'sec':>6}  notes"
    lines = [head]
    for row in rows:
        if "modelUsage" not in row:
            lines.append(f"{row['scenario']:<8} {row['error']}")
            continue
        tokens = token_totals(row)
        notes = [row["subtype"] or ""]
        if row.get("error"):
            notes.append(row["error"])
        if row["permission_denials"]:
            notes.append(f"DENIED x{row['permission_denials']}: pmag was refused")
        seconds = (row["duration_ms"] or 0) / 1000
        lines.append(
            f"{row['scenario']:<8} {tokens['inputTokens']:>7} "
            f"{tokens['cacheCreationInputTokens']:>12} {tokens['cacheReadInputTokens']:>11} "
            f"{tokens['outputTokens']:>7} {sum(tokens.values()):>8} "
            f"{row['total_cost_usd'] or 0:>8.4f} {row['num_turns'] or 0:>5} "
            f"{seconds:>6.1f}  {' '.join(notes).strip()}"
        )
    return "\n".join(lines)


def sheets_folder() -> Path:
    return chat.installed_kit() / chat.SHEETS


def sheet_names() -> set[str]:
    sheets = sheets_folder()
    return {sheet.name for sheet in sheets.iterdir()} if sheets.is_dir() else set()


def remove_new_sheets(before: set[str], temporary: Path) -> None:
    prefix = chat.sheet_prefix(Folder(temporary))
    for name in sheet_names() - before:
        if name.startswith(prefix):
            (sheets_folder() / name).unlink()


def restore_config(active: Path | None, recent: list[Path], temporary: Path) -> None:
    with locked(config_lock()):
        current = config()
        if current.active_folder == temporary:
            current.active_folder = active
        kept = [folder for folder in current.recent_folders if folder != temporary]
        fallen_off = [folder for folder in recent if folder not in kept]
        current.recent_folders = [*kept, *fallen_off][:RECENT_FOLDERS_LIMIT]
        current.save(config_path())


def measure(
    cap: float, model: str | None, record: Callable[[list[dict[str, Any]]], None]
) -> list[dict[str, Any]]:
    before = config()
    chat.install_kit()
    sheets_before = sheet_names()
    rows: list[dict[str, Any]] = []
    temporary = Path(tempfile.mkdtemp()).resolve()
    try:
        prepare(temporary)
        for name in SCENARIOS:
            reason = blocker(rows[-1]) if rows else None
            if reason:
                rows.append(
                    error_row(name, f"skipped: {rows[-1]['scenario']} {reason}")
                )
            else:
                rows.append(run_scenario(name, cap, model))
            record(rows)
        return rows
    finally:
        restore_config(before.active_folder, before.recent_folders, temporary)
        remove_new_sheets(sheets_before, temporary)
        shutil.rmtree(temporary, ignore_errors=True)


def save(path: Path, summary: dict[str, Any]) -> None:
    replace_file(path, json.dumps(summary, indent=2).encode())


def confirm(cap: float, runs: int) -> None:
    print(
        f"This can cost about ${cap * runs:.2f} in total; each run stops once it passes "
        f"${cap:.2f}, so the last call can go a little over.\n"
        "While it runs, the active folder is a temporary one: don't use pmag, "
        "pmag chat or the app until it ends.",
        flush=True,
    )
    if not sys.stdin.isatty():
        raise SystemExit("Not a terminal: pass --yes to run without asking.")
    if input("Run it? [y/N] ").strip().lower() != "y":
        raise SystemExit("Stopped.")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Run the editor session on two fixed scenarios and print the tokens used. Costs money."
    )
    parser.add_argument("cap", type=float, help="Most dollars one run may cost.")
    parser.add_argument("--model")
    parser.add_argument("--yes", action="store_true", help="Don't ask first.")
    args = parser.parse_args(argv)
    if os.environ.get("CI"):
        raise SystemExit("Run by hand, never in CI.")
    if not shutil.which("claude"):
        raise SystemExit(chat.CLAUDE_MISSING)
    if not args.yes:
        confirm(args.cap, len(SCENARIOS))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = Path.home() / f".pocketmagpie/measurements/tokens-{stamp}.json"
    claude_version = version()
    summary: dict[str, Any] = {"claude_version": claude_version, "cap_usd": args.cap}

    def record(rows: list[dict[str, Any]]) -> None:
        save(path, summary | {"rows": rows})

    rows = measure(args.cap, args.model, record)
    print(f"Claude Code {claude_version}")
    print(table(rows))
    print(f"Saved to {path.name} in {path.parent}")


if __name__ == "__main__":
    main()
