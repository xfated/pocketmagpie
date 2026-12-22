import os
import shutil
import tempfile
from pathlib import Path

from pocketmagpie.localmodel import SETUP_SECONDS
from pocketmagpie.state import UserError, config
from pocketmagpie.tools import node_version, run_program

VERSION = "0.10.46"  # The one that was measured. Updates are reviewed first.
NODE_FROM = (22, 19)
# Homebrew keeps node@24 off the PATH, so that it never replaces the person's Node.
NODE_BIN = "/opt/homebrew/opt/node@24/bin"
# Chrome itself calls Google while it runs, so only the headless shell is used.
BROWSERS = ".cache/hyperframes/chrome/chrome-headless-shell/*/*/chrome-headless-shell"
OFF = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "HYPERFRAMES_NO_AUTO_INSTALL": "1",
}
# Any of these makes `browser ensure` skip its download, even with `--force`.
BROWSER_PATHS = (
    "HYPERFRAMES_BROWSER_PATH",
    "PRODUCER_HEADLESS_SHELL_PATH",
    "PUPPETEER_EXECUTABLE_PATH",
)
LOCKED = Path(__file__).with_name("engines") / "text"
LOCK_FILES = ("package.json", "package-lock.json")
LAUNCHER = "node_modules/hyperframes/bin/hyperframes.mjs"
FIX_FETCH = "pmag models fetch text"
FIX_SETUP = "just setup"


def _folder() -> Path:
    return Path.home() / f".pocketmagpie/engines/text-{VERSION}"


def fetched_launcher() -> Path:
    return _folder() / LAUNCHER


def found_browser() -> Path | None:
    downloaded = sorted(Path.home().glob(BROWSERS))
    return config().graphics_browser or (downloaded[-1] if downloaded else None)


def required_part(name: str, path: Path | None, fix: str) -> Path:
    if path is None or not path.is_file():
        raise UserError(
            f"Drawing text needs {name}, which is missing. Fix: {fix}, or put its "
            f"path as graphics_{name} in ~/.pocketmagpie/config.json"
        )
    return path


def _found_node() -> Path | None:
    found = shutil.which("node", path=NODE_BIN) or shutil.which("node")
    return config().graphics_node or (Path(found) if found else None)


def usable_node() -> Path:
    node = required_part("node", _found_node(), FIX_SETUP)
    if (now := node_version(node)) < NODE_FROM:
        raise UserError(
            f"Node {now[0]}.{now[1]} is too old for drawing text, which needs "
            f"{NODE_FROM[0]}.{NODE_FROM[1]} or newer. Fix: {FIX_SETUP}, or put a "
            "newer one as graphics_node in ~/.pocketmagpie/config.json"
        )
    return node


def fetch() -> None:
    if not fetched_launcher().is_file():
        _install(usable_node())
    browser = found_browser()
    if browser is None or not browser.is_file():
        _download_browser(usable_node())


def _install(node: Path) -> None:
    # npm's own first line would pick whichever Node is on the PATH.
    npm = node.with_name("npm")
    if not npm.is_file():
        raise UserError(f"npm is missing beside {node}. Fix: {FIX_SETUP}")
    folder = _folder()
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder.parent) as made:
        partial = Path(made, folder.name)
        partial.mkdir()
        for name in LOCK_FILES:
            shutil.copyfile(LOCKED / name, partial / name)
        # No package's own code runs while it is installed.
        install = ["ci", "--ignore-scripts", "--no-audit", "--no-fund"]
        _run_online([node, npm, *install], partial, "setup", "could not be installed")
        (partial / "log.txt").unlink()
        shutil.rmtree(folder, ignore_errors=True)
        partial.replace(folder)


def _download_browser(node: Path) -> None:
    # Without `--force` an installed Google Chrome is taken, which pmag must not use.
    ensure: list[str | Path] = [
        node,
        fetched_launcher(),
        "browser",
        "ensure",
        "--force",
    ]
    with tempfile.TemporaryDirectory(prefix="pmag-fetch-") as scratch:
        _run_online(
            ensure, Path(scratch), "browser download", "could not be downloaded"
        )
    required_part("browser", found_browser(), FIX_FETCH)


def _run_online(command: list[str | Path], cwd: Path, step: str, failure: str) -> None:
    kept = {k: v for k, v in os.environ.items() if k not in BROWSER_PATHS}
    run_program(
        command,
        env=kept | OFF,
        cwd=cwd,
        timeout=SETUP_SECONDS,
        what=f"text {step}",
        failure=failure,
        online=True,
    )
