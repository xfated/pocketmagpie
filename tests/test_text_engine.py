import json
import sys
import types
from pathlib import Path

import pytest
from helpers import script
from typer.testing import CliRunner

from pocketmagpie import localmodel, text_engine
from pocketmagpie.cli import app
from pocketmagpie.layers import text as drawing
from pocketmagpie.state import Config, UserError, config_path

SHELL = ".cache/hyperframes/chrome/chrome-headless-shell/1/mac/chrome-headless-shell"
LAUNCHER = f"""
echo "launcher $*" >> "$SEEN"
env >> "$SEEN"
mkdir -p "$HOME/{Path(SHELL).parent}"
echo '#!/bin/sh' > "$HOME/{SHELL}"
"""
NPM = """
echo "npm $*" >> "$SEEN"
env >> "$SEEN"
ls >> "$SEEN"
mkdir -p node_modules/hyperframes/bin
cp "$FAKE_LAUNCHER" node_modules/hyperframes/bin/hyperframes.mjs
"""


def node_in(folder, version="v24.0.0", npm=NPM):
    folder.mkdir(exist_ok=True)
    script(folder / "npm", npm)
    return script(
        folder / "node",
        f'[ "$1" = --version ] && echo {version} && exit\nexec /bin/sh "$@"',
    )


@pytest.fixture
def seen(tmp_path, monkeypatch):
    log = tmp_path / "seen"
    log.touch()
    launcher = tmp_path / "fake-launcher"
    launcher.write_text(LAUNCHER)
    monkeypatch.setenv("SEEN", str(log))
    monkeypatch.setenv("FAKE_LAUNCHER", str(launcher))
    node_in(tmp_path / "keg")
    monkeypatch.setattr(text_engine, "NODE_BIN", str(tmp_path / "keg"))
    return log


def calls(seen):
    return [
        line
        for line in seen.read_text().splitlines()
        if line.startswith(("npm ", "launcher "))
    ]


def engines():
    return Path.home() / ".pocketmagpie/engines"


def test_a_fetch_gets_both_parts_and_drawing_then_finds_them(tmp_path, seen):
    text_engine.fetch()
    folder = engines() / f"text-{text_engine.VERSION}"
    launcher = folder / "node_modules/hyperframes/bin/hyperframes.mjs"
    assert drawing.tools() == (tmp_path / "keg/node", launcher, Path.home() / SHELL)
    assert calls(seen) == [
        "npm ci --ignore-scripts --no-audit --no-fund",
        "launcher browser ensure --force",
    ]
    assert {"package.json", "package-lock.json"} <= set(seen.read_text().split("\n"))
    assert [each.name for each in engines().iterdir()] == [folder.name]
    assert not (folder / "log.txt").exists()


def test_a_second_fetch_runs_nothing(seen):
    text_engine.fetch()
    seen.write_text("")
    text_engine.fetch()
    assert seen.read_text() == ""


def test_an_engine_folder_without_a_launcher_is_installed_again(seen):
    text_engine.fetch()
    text_engine.fetched_launcher().unlink()
    text_engine.fetch()
    assert text_engine.fetched_launcher().is_file()


def test_a_failed_install_leaves_no_engine(tmp_path, seen):
    half = "mkdir -p node_modules/hyperframes/bin\n"
    half += "touch node_modules/hyperframes/bin/hyperframes.mjs\necho broke; exit 1\n"
    node_in(tmp_path / "keg", npm=half)
    with pytest.raises(UserError, match="could not be installed: broke"):
        text_engine.fetch()
    assert not list(engines().iterdir())


def test_a_browser_download_that_brings_no_browser_is_an_error(tmp_path, seen):
    (tmp_path / "fake-launcher").write_text("")
    with pytest.raises(UserError, match="needs browser.*pmag models fetch text"):
        text_engine.fetch()


def test_a_configured_browser_is_not_downloaded_again(tmp_path, seen):
    browser = script(tmp_path / "browser", "")
    Config(graphics_browser=browser).save(config_path())
    text_engine.fetch()
    assert calls(seen) == ["npm ci --ignore-scripts --no-audit --no-fund"]


def test_an_outside_browser_is_not_named_to_the_engine_while_fetching(
    seen, monkeypatch
):
    for name in text_engine.BROWSER_PATHS:
        monkeypatch.setenv(name, "/opt/chrome")
    text_engine.fetch()
    words = seen.read_text().split("\n")
    assert not [word for word in words if word.endswith("=/opt/chrome")]
    for name, value in text_engine.OFF.items():
        assert words.count(f"{name}={value}") == 2


def test_the_configured_launcher_goes_before_the_fetched_one_and_the_plugin(
    tmp_path, seen
):
    plugin = Path.home() / (
        f".claude/plugins/cache/hyperframes/hyperframes/{text_engine.VERSION}"
        "/hyperframes/scripts/plugin-cli.mjs"
    )
    plugin.parent.mkdir(parents=True)
    plugin.touch()
    (Path.home() / SHELL).parent.mkdir(parents=True)
    script(Path.home() / SHELL, "")
    assert drawing.tools().launcher == plugin
    text_engine.fetch()
    assert drawing.tools().launcher == text_engine.fetched_launcher()
    configured = script(tmp_path / "launcher", "")
    Config(graphics_launcher=configured).save(config_path())
    assert drawing.tools().launcher == configured


def test_the_homebrew_node_goes_before_the_one_on_the_path(tmp_path, seen, monkeypatch):
    node_in(tmp_path / "path")
    monkeypatch.setenv("PATH", f"{tmp_path / 'path'}:/usr/bin:/bin")
    assert text_engine.usable_node() == tmp_path / "keg/node"
    (tmp_path / "keg/node").unlink()
    assert text_engine.usable_node() == tmp_path / "path/node"


def test_an_old_or_missing_node_is_named_and_nothing_is_fetched(
    tmp_path, seen, monkeypatch
):
    node_in(tmp_path / "keg", version="v22.18.9")
    with pytest.raises(UserError, match="Node 22.18 is too old.*Fix: just setup"):
        text_engine.fetch()
    (tmp_path / "keg/node").unlink()
    monkeypatch.setenv("PATH", "")
    with pytest.raises(UserError, match="needs node.*Fix: just setup"):
        text_engine.fetch()
    assert not calls(seen)


def test_a_node_without_its_npm_is_named(tmp_path, seen):
    (tmp_path / "keg/npm").unlink()
    with pytest.raises(UserError, match="npm is missing.*Fix: just setup"):
        text_engine.fetch()


def test_the_fetched_version_is_the_locked_one():
    locked = json.loads((text_engine.LOCKED / "package.json").read_text())
    assert locked["dependencies"] == {"hyperframes": text_engine.VERSION}


@pytest.mark.parametrize("args", [["models", "fetch", "text"], ["models", "fetch"]])
def test_models_fetch_gets_the_text_parts_on_every_computer(monkeypatch, args):
    from pocketmagpie import captions

    fetched = []
    monkeypatch.setattr(text_engine, "fetch", lambda: fetched.append(True))
    weights = types.SimpleNamespace(beat_model=lambda: Path("/x"))
    monkeypatch.setitem(sys.modules, "pocketmagpie.models", weights)
    monkeypatch.setattr(captions, "fetch_model", lambda settings: None)
    monkeypatch.setattr(localmodel, "runs_here", lambda: False)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0
    assert "The parts that draw text are ready." in result.stdout
    assert fetched == [True]
