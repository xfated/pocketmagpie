from pathlib import Path

import pytest
from helpers import make_trip

from pocketmagpie.state import open_folder


@pytest.fixture(scope="module")
def opened_in_module(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 64)
    open_folder(made)
    return Path.home()


def test_module_fixtures_do_not_see_the_real_home(opened_in_module, session_home):
    assert opened_in_module != session_home.parents[1]
    assert (opened_in_module / ".pocketmagpie/config.json").exists()


def test_each_test_has_its_own_home(tmp_path):
    assert Path.home() == tmp_path / "home"
