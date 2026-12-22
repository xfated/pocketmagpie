import hashlib
import io
import json
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from pocketmagpie import effects, fonts, recipes
from pocketmagpie.cli import app
from pocketmagpie.layers import text as drawing
from pocketmagpie.state import UserError

TITLE = {"words": "Hi", "size": 0.1, "colour": "white"}
BIG = fonts.LARGE_BYTES + 1
BODIES = {
    "Loop": b"loop",
    "Loop Black": b"loop black",
    "Han": b"h" * BIG,
}


def style(name):
    body = BODIES[name]
    return fonts.Style(
        f"https://fonts.gstatic.com/{name}",
        hashlib.sha256(body).hexdigest(),
        len(body),
        "Black" in name,
    )


def family(kind, mood, language, paid, styles):
    return fonts.Family(
        kind, [mood], "titles", "OFL 1.1", [language], [], [paid], styles
    )


SET = {
    "Loop": family(
        "cursive",
        "romantic",
        "English",
        "Snell Roundhand",
        {"Regular": style("Loop"), "Black": style("Loop Black")},
    ),
    "Han": family(
        "sans", "neutral", "Japanese", "Hiragino Sans", {"Regular": style("Han")}
    ),
}


@pytest.fixture
def asked(monkeypatch):
    bodies = {style(name).url: body for name, body in BODIES.items()}
    found = []

    def urlopen(url, timeout):
        found.append(url)
        return io.BytesIO(bodies[url])

    monkeypatch.setattr(fonts, "catalogue", lambda: SET)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return found


@pytest.fixture
def none_installed(monkeypatch):
    def installed(name):
        raise UserError(f"{name!r} is not an installed font. Fix: pmag fonts")

    monkeypatch.setattr(drawing, "installed_font", installed)


def kept_files():
    return sorted(path.name for path in fonts.folder().rglob("*"))


def files_of(*names):
    return sorted(fonts.path_of(style(name)).name for name in names)


def test_fetch_leaves_large_fonts_out_and_skips_what_is_there(asked):
    assert fonts.fetch() == (["Loop", "Loop Black"], ["Han"])
    assert kept_files() == files_of("Loop", "Loop Black")
    assert fonts.fetch() == ([], ["Han"])
    assert len(asked) == 2
    assert fonts.fetch("neutral") == ([], ["Han"])
    assert fonts.fetch("japanese") == (["Han"], [])
    assert fonts.fetch() == ([], [])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"sha256": "0" * 64}, "not the pinned file"),
        ({"bytes": 5}, "not the pinned file"),
        ({"bytes": 3}, "longer than the pinned file"),
    ],
)
def test_fetch_keeps_nothing_of_a_wrong_file(asked, monkeypatch, change, message):
    wrong = SET["Loop"]._replace(styles={"Regular": style("Loop")._replace(**change)})
    monkeypatch.setattr(fonts, "catalogue", lambda: {"Loop": wrong})
    with pytest.raises(UserError, match=message):
        fonts.fetch()
    assert kept_files() == []


def test_a_failed_download_says_how_to_go_on(asked, monkeypatch):
    def offline(url, timeout):
        raise OSError("no network")

    monkeypatch.setattr("urllib.request.urlopen", offline)
    with pytest.raises(UserError, match="could not be downloaded.*pmag fetch-fonts"):
        fonts.fetch()
    assert kept_files() == []


def test_fetch_refuses_a_link_and_a_word_nothing_matches(asked, tmp_path):
    with pytest.raises(UserError, match="No font in the set.*pmag fonts"):
        fonts.fetch("gothic")
    fonts.folder().parent.mkdir(parents=True)
    fonts.folder().symlink_to(tmp_path)
    with pytest.raises(UserError, match="is a link"):
        fonts.fetch()
    assert not asked


def test_find_matches_name_kind_mood_language_and_paid_name(asked):
    for find in ("loo", "CURSIVE", "romantic", "engli", "snell"):
        assert list(fonts.matching(find)) == ["Loop"], find
    assert list(fonts.matching("")) == ["Loop", "Han"]


def test_a_set_font_is_drawn_from_its_file_beside_the_page(
    asked, drawn, none_installed, monkeypatch, tmp_path
):
    fonts.fetch()
    seen = {}
    draw = drawing._render

    def look(work, fps, engine):
        seen.update({each.name: each.read_bytes() for each in work.iterdir()})
        draw(work, fps, engine)

    monkeypatch.setattr(drawing, "_render", look)
    settings = effects.check("text", {**TITLE, "font": "loop black"})
    drawing.layer(settings, (16, 16), 30, 3, tmp_path)
    [name] = files_of("Loop Black")
    assert seen[name] == b"loop black"
    assert f'src: url("{name}")' in seen["index.html"].decode()


def test_a_set_font_that_is_not_downloaded_names_the_command(asked, none_installed):
    with pytest.raises(UserError, match="not downloaded. Fix: pmag fetch-fonts$"):
        drawing.font_face_source("Loop")
    with pytest.raises(UserError, match='Fix: pmag fetch-fonts "Han"'):
        drawing.font_face_source("Han")
    with pytest.raises(ValueError, match="not an installed font"):
        effects.check("text", {**TITLE, "font": "Nope"})


def test_fonts_lists_the_set_and_the_installed_ones(asked, monkeypatch):
    monkeypatch.setattr(drawing, "font_names", lambda find: ["Loopy"])
    fonts.fetch("Loop")
    out = CliRunner().invoke(app, ["fonts", "cursive", "--json"])
    shown = json.loads(out.stdout)
    assert shown["fonts"] == ["Loopy"]
    [loop] = shown["set"]
    assert loop["family"] == "Loop" and loop["nearest_to"] == ["Snell Roundhand"]
    assert loop["fonts"][1] == {"name": "Loop Black", "thick": True, "fetched": True}
    text = CliRunner().invoke(app, ["fonts"]).stdout
    assert "cursive\n  Loop (Regular, Black)" in text
    assert "Han (Regular)" in text and "not fetched" in text and "Loopy" in text


def test_fetch_fonts_answers_with_what_it_fetched(asked):
    out = CliRunner().invoke(app, ["fetch-fonts", "--json"])
    assert json.loads(out.stdout) == {
        "fetched": ["Loop", "Loop Black"],
        "left_out": ["Han"],
        "folder": "~/.pocketmagpie/fonts",
    }


def test_the_catalogue_is_sound():
    found = fonts.catalogue()
    names = list(fonts.styles())
    assert len(names) == len({name.lower() for name in names})
    assert len(names) == sum(len(each.styles) for each in found.values())
    for each in found.values():
        assert set(each.pairs) <= set(names)
        assert each.licence in ("OFL 1.1", "Apache 2.0")
        for one in each.styles.values():
            assert one.url.startswith("https://fonts.gstatic.com/")
            assert len(one.sha256) == 64 and one.bytes > 0


def test_only_fonts_outside_the_set_make_a_recipe_not_exact():
    def cut(font, *more):
        settings = {"font": font, "fonts": list(more)}
        use = SimpleNamespace(effect="text", settings=settings)
        return SimpleNamespace(effects=[use])

    where = SimpleNamespace(encoder="libx264")
    assert recipes.not_exact(cut("Inter Black", "Allura"), where) == []
    assert recipes.not_exact(cut("Helvetica"), where)
    assert recipes.not_exact(cut("Inter", "Didot"), where)
