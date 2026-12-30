import json
import sys
import types
from pathlib import Path

import pytest
from helpers import configure_text_parts, script
from typer.testing import CliRunner

from pocketmagpie import (
    captions,
    eyes,
    localmodel,
    sam,
    song_stems,
    subjects,
    text_engine,
)
from pocketmagpie.cli import app
from pocketmagpie.sound import voice_check, yamnet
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
        f'[ "$1" = --version ] && echo {version} && exit\n'
        'echo "$0 runs $1" >> "$SEEN"\nexec /bin/sh "$@"',
    )


@pytest.fixture
def seen(tmp_path, monkeypatch):
    log = tmp_path / "seen"
    log.touch()
    launcher = tmp_path / "fake-launcher"
    launcher.write_text(LAUNCHER)
    monkeypatch.setenv("SEEN", str(log))
    monkeypatch.setenv("FAKE_LAUNCHER", str(launcher))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    node_in(tmp_path / "keg")
    monkeypatch.setattr(text_engine, "NODE_BIN", str(tmp_path / "keg"))
    return log


def calls(seen):
    return [
        line
        for line in seen.read_text().splitlines()
        if line.startswith(("npm ", "launcher "))
    ]


def npm_runners(seen):
    return [
        line.split(" runs ")[0]
        for line in seen.read_text().splitlines()
        if line.endswith("/npm")
    ]


def engines():
    return Path.home() / ".pocketmagpie/engines"


def test_a_fetch_gets_both_parts_and_drawing_then_finds_them(tmp_path, seen):
    text_engine.fetch()
    folder = engines() / f"text-{text_engine.VERSION}"
    launcher = folder / "node_modules/hyperframes/bin/hyperframes.mjs"
    assert text_engine.tools() == (tmp_path / "keg/node", launcher, Path.home() / SHELL)
    assert calls(seen) == [
        "npm ci --ignore-scripts --no-audit --no-fund",
        "launcher browser ensure --force",
    ]
    assert {"package.json", "package-lock.json"} <= set(seen.read_text().split("\n"))
    assert [each.name for each in engines().iterdir()] == [folder.name]
    assert not (folder / "log.txt").exists()


def test_every_part_is_fetched_online(seen, monkeypatch):
    online = []
    run = text_engine.run_program

    def noted(command, **how):
        online.append(how["online"])
        run(command, **how)

    monkeypatch.setattr(text_engine, "run_program", noted)
    text_engine.fetch()
    assert online == [True, True]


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
    for name in (
        "HYPERFRAMES_BROWSER_PATH",
        "PRODUCER_HEADLESS_SHELL_PATH",
        "PUPPETEER_EXECUTABLE_PATH",
        "HYPERFRAMES_CACHE_DIR",
    ):
        monkeypatch.setenv(name, "/opt/chrome")
    text_engine.fetch()
    words = seen.read_text().split("\n")
    assert not [word for word in words if word.endswith("=/opt/chrome")]
    for name, value in text_engine.REPORTS_AND_UPDATES_OFF.items():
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
    assert text_engine.tools().launcher == plugin
    text_engine.fetch()
    assert text_engine.tools().launcher == text_engine.fetched_launcher()
    configured = script(tmp_path / "launcher", "")
    Config(graphics_launcher=configured).save(config_path())
    assert text_engine.tools().launcher == configured


def test_the_homebrew_node_goes_before_the_one_on_the_path(tmp_path, seen, monkeypatch):
    node_in(tmp_path / "path")
    monkeypatch.setenv("PATH", f"{tmp_path / 'path'}:/usr/bin:/bin")
    assert text_engine.usable_node() == tmp_path / "keg/node"
    (tmp_path / "keg/node").unlink()
    assert text_engine.usable_node() == tmp_path / "path/node"


def test_npm_is_run_by_the_node_beside_it(tmp_path, seen):
    mine = node_in(tmp_path / "mine")
    (tmp_path / "mine/npm").unlink()
    Config(graphics_node=mine).save(config_path())
    text_engine.fetch()
    assert npm_runners(seen) == [str(tmp_path / "keg/node")]


def test_a_path_node_with_npm_installs_when_the_homebrew_one_has_none(
    tmp_path, seen, monkeypatch
):
    node_in(tmp_path / "path")
    monkeypatch.setenv("PATH", f"{tmp_path / 'path'}:/usr/bin:/bin")
    (tmp_path / "keg/npm").unlink()
    text_engine.fetch()
    assert npm_runners(seen) == [str(tmp_path / "path/node")]


@pytest.mark.parametrize("part", ["launcher", "node", "browser"])
def test_a_configured_part_that_is_missing_stops_the_fetch_at_once(
    tmp_path, seen, part
):
    Config(**{f"graphics_{part}": tmp_path / "gone"}).save(config_path())
    fix = f"graphics_{part} in ~/.pocketmagpie/config.json.*Fix: correct or remove"
    with pytest.raises(UserError, match=fix) as raised:
        text_engine.fetch()
    assert "models fetch" not in str(raised.value)
    assert not calls(seen)


def test_an_old_configured_node_is_named_by_its_key_and_nothing_is_fetched(
    tmp_path, seen
):
    Config(graphics_node=node_in(tmp_path / "old", version="v22.18.9")).save(
        config_path()
    )
    fix = "Node 22.18 is too old.*Fix: correct or remove graphics_node"
    with pytest.raises(UserError, match=fix):
        text_engine.fetch()
    assert not calls(seen)


def test_a_fetch_that_leaves_drawing_without_a_launcher_is_an_error(tmp_path, seen):
    node_in(tmp_path / "keg", npm="")
    Config(graphics_browser=script(tmp_path / "browser", "")).save(config_path())
    with pytest.raises(UserError, match="needs launcher"):
        text_engine.fetch()


def test_a_fetch_is_not_ready_while_drawing_would_get_an_old_node(
    tmp_path, seen, monkeypatch
):
    node_in(tmp_path / "keg", version="v22.18.9")
    (tmp_path / "keg/npm").unlink()
    node_in(tmp_path / "path")
    monkeypatch.setenv("PATH", f"{tmp_path / 'path'}:/usr/bin:/bin")
    with pytest.raises(UserError, match="Node 22.18 is too old"):
        text_engine.fetch()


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
    asked = json.loads((text_engine.LOCKED / "package.json").read_text())
    assert asked["dependencies"] == {"hyperframes": text_engine.VERSION}
    locked = json.loads((text_engine.LOCKED / "package-lock.json").read_text())
    engine = locked["packages"]["node_modules/hyperframes"]
    assert engine["version"] == text_engine.VERSION


@pytest.mark.parametrize("args", [["models", "fetch", "text"], ["models", "fetch"]])
def test_models_fetch_gets_the_text_parts_on_every_computer(monkeypatch, args):
    fetched = []
    monkeypatch.setattr(text_engine, "fetch", lambda: fetched.append(True))
    weights = types.SimpleNamespace(beat_model=lambda: Path("/x"))
    monkeypatch.setitem(sys.modules, "pocketmagpie.models", weights)
    monkeypatch.setattr(captions, "fetch_model", lambda settings: None)
    monkeypatch.setattr(localmodel, "on_apple_silicon", lambda: False)
    monkeypatch.setattr(sam, "fetch_model", lambda: None)
    monkeypatch.setattr(song_stems, "fetch_deepfilter", lambda: None)
    monkeypatch.setattr(yamnet, "fetch_model", lambda: None)
    monkeypatch.setattr(voice_check, "fetch_model", lambda: None)
    monkeypatch.setattr(subjects, "fetch_model", lambda: None)
    monkeypatch.setattr(eyes, "fetch_llama_model", lambda settings: None)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0
    assert "The parts that draw text are ready." in result.stdout
    assert fetched == [True]


def test_the_parts_for_drawing_are_found_or_named(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(
        UserError, match="needs launcher.*pmag models fetch text.*graphics_launcher"
    ):
        text_engine.tools()
    found = configure_text_parts(tmp_path)
    assert text_engine.tools() == (found["node"], found["launcher"], found["browser"])
    old = script(tmp_path / "old", "echo v22.18.9")
    configure_text_parts(tmp_path, node=old)
    with pytest.raises(UserError, match="Node 22.18 is too old.*22.19.*graphics_node"):
        text_engine.tools()
    configure_text_parts(tmp_path, browser=tmp_path / "missing")
    with pytest.raises(
        UserError, match="needs browser.*graphics_browser.*Fix: correct or remove"
    ):
        text_engine.tools()


def test_the_parts_are_found_where_they_usually_are(tmp_path, monkeypatch):
    home = tmp_path / "home"
    plugin = (
        home / f".claude/plugins/cache/hyperframes/hyperframes/{text_engine.VERSION}"
    )
    shell = home / ".cache/hyperframes/chrome/chrome-headless-shell/1/mac"
    paths = [
        plugin / "hyperframes/scripts/plugin-cli.mjs",
        shell / "chrome-headless-shell",
        tmp_path / "bin/node",
    ]
    for path in paths:
        path.parent.mkdir(parents=True)
        script(path, "echo v22.19.0")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    node, launcher, browser = text_engine.tools()
    assert (launcher, browser, node) == tuple(paths)
