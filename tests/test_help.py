import json

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.effects import EFFECTS
from pocketmagpie.mattes import MATTES
from pocketmagpie.transitions import TRANSITIONS


def shown(*args):
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("command", "kind", "tools"),
    [
        ("effects", "effects", EFFECTS),
        ("transitions", "transitions", TRANSITIONS),
        ("transitions", "mattes", MATTES),
    ],
)
def test_every_setting_is_explained_by_its_tool_or_once_by_the_list(
    command, kind, tools
):
    explained_once = shown(command).get("shared_settings", {}).get(kind, {})
    for name, tool in tools.items():
        facts = shown(command, name)
        assert "left_out" not in facts
        assert explained_once.keys() >= set(facts["shared_settings"])
        named = {*facts["settings"], *facts["shared_settings"]}
        assert named == {
            field.alias or key for key, field in tool.settings.model_fields.items()
        }


def test_a_setting_that_differs_from_the_shared_one_is_explained_by_its_tool():
    shared = shown("effects")["shared_settings"]["effects"]
    assert {"mask", "blend", "under_insets", "object"} <= shared.keys()
    lens = shown("effects", "lens")
    assert lens["shared_settings"] == ["mask", "blend", "under_insets", "object"]
    assert lens["shared_settings_explained_by"] == "pmag effects --json"
    assert shown("effects", "erase")["settings"]["object"] != shared["object"]


def test_the_plain_list_and_tool_say_where_shared_settings_are_explained():
    run = CliRunner()
    assert "\n  blend: {" in run.invoke(app, ["effects"]).stdout
    lens = run.invoke(app, ["effects", "lens"]).stdout
    assert (
        "also takes mask, blend, under_insets, object, explained by pmag effects"
        in lens
    )


def test_help_that_is_read_by_a_program_is_whole_and_not_padded():
    build = CliRunner().invoke(app, ["build", "--help"]).stdout
    assert "[from, to] to move evenly" in build
    assert not any(line.endswith("  ") for line in build.splitlines())
    commands = CliRunner().invoke(app, ["--help"]).stdout
    assert "say what to run next. Only a person can do this." in commands
    luts = CliRunner().invoke(app, ["luts", "--help"]).stdout
    assert "Only a person can do this." in luts
