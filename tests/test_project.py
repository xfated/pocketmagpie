from datetime import datetime, timedelta

import pytest

from pocketmagpie.project import (
    ProjectSettings,
    project_name,
    project_settings,
)
from pocketmagpie.proxies import clips
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.state import open_folder

FACTS = {"rotation": 0, "fps": 30, "nominal_fps": 30, "start": 0, "bit_depth": 8}
NONE = dict.fromkeys(("primaries", "transfer", "matrix"))
VIDEO = Video(width=1920, height=1080, duration=7.5, **FACTS, **NONE)
START = datetime.fromisoformat("2027-03-04T22:00:00-08:00")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def shoot(folder, **hours):
    files = [
        File(
            id=f"f_{name}",
            path=f"{name}.mp4",
            copies=[],
            kind="video",
            video=VIDEO,
            clip=f"c{number:03}",
            camera="phone",
            taken=None if hour is None else START + timedelta(hours=hour),
        )
        for number, (name, hour) in enumerate(hours.items(), 1)
    ]
    Library(files=files).save(folder.state / "library.json")


def test_every_file_of_the_folder_is_a_clip_whatever_the_time(folder):
    shoot(folder, a=0, b=500, c=None, d=24 * 365)
    assert [file.clip for file in clips(folder)] == ["c001", "c002", "c003", "c004"]


def test_a_folder_has_no_project_until_something_is_saved(folder):
    assert project_settings(folder) == ProjectSettings()
    assert not (folder.state / "project").exists()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Ocean Beach", "ocean-beach"),
        ("Café — Día 1", "cafe-dia-1"),
        ("日本", "project"),
        ("x" * 80, "x" * 40),
    ],
)
def test_the_project_is_named_after_its_folder(tmp_path, name, expected):
    (tmp_path / name).mkdir()
    assert project_name(open_folder(tmp_path / name)) == expected
