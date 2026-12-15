import hashlib
import runpy
import shutil
from pathlib import Path

import numpy as np
import pytest

from scripts import fetch_luts

LOOKS = Path(__file__).parents[1] / "luts/looks"


@pytest.mark.parametrize("name", ["muted_film", "warm_film"])
def test_look_keeps_greys_in_order_and_nearly_neutral(name):
    table = np.loadtxt(LOOKS / f"{name}.cube", skiprows=1)
    greys = table.reshape(17, 17, 17, 3)[range(17), range(17), range(17)]
    assert (np.diff(greys, axis=0) > 0).all()
    assert np.ptp(greys, axis=1).max() < 0.1
    # The file format lists red fastest, then green, then blue.
    assert (table[[16, 272, 4624]].argmax(axis=1) == [0, 1, 2]).all()


def test_looks_match_the_script_that_makes_them(tmp_path):
    script = shutil.copy(LOOKS / "make.py", tmp_path)
    runpy.run_path(script, run_name="__main__")
    for look in LOOKS.glob("*.cube"):
        made = np.loadtxt(tmp_path / look.name, skiprows=1)
        np.testing.assert_allclose(np.loadtxt(look, skiprows=1), made, atol=2e-5)


def test_fetch_saves_only_the_luts_we_tested(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source.cube"
    source.write_bytes(b"tested")
    sha256 = hashlib.sha256(b"tested").hexdigest()
    monkeypatch.setattr(fetch_luts, "LUTS", {"a.cube": (source.as_uri(), sha256)})
    monkeypatch.setattr(fetch_luts, "FOLDER", tmp_path / "luts/dji")
    assert fetch_luts.main() == 0
    assert (tmp_path / "luts/dji/a.cube").read_bytes() == b"tested"

    source.write_bytes(b"changed")
    assert fetch_luts.main() == 1
    assert (tmp_path / "luts/dji/a.cube").read_bytes() == b"tested"
    assert "not the file we tested" in capsys.readouterr().err

    source.unlink()
    assert fetch_luts.main() == 1
    assert "could not be downloaded" in capsys.readouterr().err
