import os
import shutil
import tempfile
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.localmodel import SETUP_SECONDS
from pocketmagpie.state import UserError, config
from pocketmagpie.tools import homebrew_bin, node_version, run_program

VERSION = "0.10.46"  # The one that was measured. Updates are reviewed first.
NODE_FROM = (22, 19)
# Homebrew keeps node@24 off the PATH, so that it never replaces the person's Node.
NODE_BIN = homebrew_bin("node@24")
# Chrome itself calls Google while it runs, so only the headless shell is used.
BROWSERS = ".cache/hyperframes/chrome/chrome-headless-shell/*/*/chrome-headless-shell"
REPORTS_AND_UPDATES_OFF = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "HYPERFRAMES_NO_AUTO_INSTALL": "1",
}
# Any browser path makes `browser ensure` skip its download, even with `--force`, and a
# named cache folder would take the download where it is not looked for.
HIDDEN_FROM_FETCH = (
    "HYPERFRAMES_BROWSER_PATH",
    "PRODUCER_HEADLESS_SHELL_PATH",
    "PUPPETEER_EXECUTABLE_PATH",
    "HYPERFRAMES_CACHE_DIR",
)
LOCKED = Path(__file__).with_name("engines") / "text"
LAUNCHER = "node_modules/hyperframes/bin/hyperframes.mjs"
FIX_FETCH = "pmag models fetch text"
FIX_SETUP = "just setup"


class Tools(NamedTuple):
    node: Path
    launcher: Path
    browser: Path


def tools() -> Tools:
    launcher = _required_part("launcher", _found_launcher(), FIX_FETCH)
    node = usable_node()
    browser = _required_part("browser", _found_browser(), FIX_FETCH)
    return Tools(node=node, launcher=launcher, browser=browser)


def _folder() -> Path:
    return Path.home() / f".pocketmagpie/engines/text-{VERSION}"


def fetched_launcher() -> Path:
    return _folder() / LAUNCHER


# Node runs the compiled code it finds here without checking it against the source, so it
# is never kept in a project's folder, which may come from someone else.
def compiled_code_folder() -> Path:
    return Path.home() / ".pocketmagpie/engines/text-compiled"


def _found_launcher() -> Path:
    if configured := config().graphics_launcher:
        return configured
    if (fetched := fetched_launcher()).is_file():
        return fetched
    plugins = Path.home() / ".claude/plugins/cache/hyperframes/hyperframes"
    return plugins / VERSION / "hyperframes/scripts/plugin-cli.mjs"


def _found_browser() -> Path | None:
    downloaded = sorted(Path.home().glob(BROWSERS))
    return config().graphics_browser or (downloaded[-1] if downloaded else None)


def _required_part(name: str, path: Path | None, fix: str) -> Path:
    if path is not None and path.is_file():
        return path
    if getattr(config(), f"graphics_{name}"):
        raise UserError(
            f"Drawing text needs {name}, and graphics_{name} in "
            "~/.pocketmagpie/config.json points at a missing file. "
            "Fix: correct or remove that key"
        )
    raise UserError(
        f"Drawing text needs {name}, which is missing. Fix: {fix}, or put its "
        f"path as graphics_{name} in ~/.pocketmagpie/config.json"
    )


def _nodes_found() -> list[Path]:
    found = (shutil.which("node", path=NODE_BIN), shutil.which("node"))
    return [Path(node) for node in found if node]


def _check_version(node: Path, fix: str) -> None:
    if (now := node_version(node)) < NODE_FROM:
        raise UserError(
            f"Node {now[0]}.{now[1]} is too old for drawing text, which needs "
            f"{NODE_FROM[0]}.{NODE_FROM[1]} or newer. Fix: {fix}"
        )


def usable_node() -> Path:
    configured = config().graphics_node
    found = configured or next(iter(_nodes_found()), None)
    node = _required_part("node", found, FIX_SETUP)
    fix = (
        "correct or remove graphics_node in ~/.pocketmagpie/config.json"
        if configured
        else f"{FIX_SETUP}, or put a newer one as graphics_node in "
        "~/.pocketmagpie/config.json"
    )
    _check_version(node, fix)
    return node


def _installing_node() -> Path:
    found = _nodes_found()
    node = next((each for each in found if each.with_name("npm").is_file()), None)
    if node is None:
        missing = (
            f"npm is missing beside {found[0]}"
            if found
            else "Drawing text needs node, which is missing"
        )
        raise UserError(f"{missing}. Fix: {FIX_SETUP}")
    _check_version(node, FIX_SETUP)
    return node


def _check_configured_parts() -> None:
    settings = config()
    if settings.graphics_launcher:
        _required_part("launcher", settings.graphics_launcher, FIX_FETCH)
    if settings.graphics_node:
        usable_node()
    if settings.graphics_browser:
        _required_part("browser", settings.graphics_browser, FIX_FETCH)


def fetch() -> None:
    _check_configured_parts()
    if not fetched_launcher().is_file():
        _install(_installing_node())
    if _found_browser() is None:
        _download_browser(usable_node())
    tools()


def _install(node: Path) -> None:
    folder = _folder()
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder.parent) as made:
        partial = Path(made, folder.name)
        shutil.copytree(LOCKED, partial)
        # npm's own first line would pick whichever Node is on the PATH.
        npm = node.with_name("npm")
        # No package's own code runs while it is installed.
        _run_online(
            [node, npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            partial,
            "setup",
            "could not be installed",
        )
        (partial / "log.txt").unlink()
        shutil.rmtree(folder, ignore_errors=True)
        partial.replace(folder)


def _download_browser(node: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="pmag-fetch-") as scratch:
        # Without `--force` an installed Google Chrome is taken, which pmag must not use.
        _run_online(
            [node, fetched_launcher(), "browser", "ensure", "--force"],
            Path(scratch),
            "browser download",
            "could not be downloaded",
        )


def _run_online(command: list[str | Path], cwd: Path, step: str, failure: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in HIDDEN_FROM_FETCH}
    run_program(
        command,
        env=env | REPORTS_AND_UPDATES_OFF,
        cwd=cwd,
        timeout=SETUP_SECONDS,
        what=f"text {step}",
        failure=failure,
        online=True,
    )
