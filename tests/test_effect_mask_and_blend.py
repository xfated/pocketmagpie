import numpy as np
import pytest
import test_transitions
from contracts import checks
from contracts.checks import EDGE, run_effect

from pocketmagpie import effects, mattes
from pocketmagpie.assemble import load_revision
from pocketmagpie.effects.base import BLEND_MODES, Use
from pocketmagpie.insets import Inset
from pocketmagpie.render import render_inputs

trip = test_transitions.trip
folder = test_transitions.folder
two_shots = test_transitions.two_shots

HALF = EDGE // 2
FLAT = {"colour": "white", "opacity": 1}


@pytest.fixture
def canvas(library):
    return checks.effect_canvas(library)


def drawn(canvas, **settings) -> np.ndarray:
    tool = effects.EFFECTS["flat"]
    return run_effect(
        tool.make(canvas, **dict(tool.settings.model_validate(FLAT | settings)))
    )


def first_middle_last_frames(canvas):
    covered = effects.covered_frames(canvas)
    return covered[0], covered[len(covered) // 2], covered[-1]


def test_no_mask_and_normal_blend_change_nothing(canvas):
    plain = drawn(canvas)
    same = drawn(canvas, mask=None, blend="normal")
    assert np.array_equal(plain, same)


def test_a_wipe_mask_shows_the_effect_only_where_the_wipe_has_opened(canvas):
    before = run_effect("null")
    frames = drawn(canvas, mask={"matte": "wipe"})
    first, middle, last = first_middle_last_frames(canvas)
    assert np.abs(frames[first] - before[first]).max() <= 3
    shown = np.abs(frames[middle] - before[middle]).max(axis=2) > 3
    assert shown[:, : HALF // 2].mean() > 0.9
    assert shown[:, -HALF // 2 :].mean() < 0.1
    assert (frames[last] > 250).all()


def test_an_inverted_mask_shows_the_effect_where_the_matte_is_black(canvas):
    before = run_effect("null")
    frames = drawn(canvas, mask={"matte": "wipe", "invert": True})
    _, middle, _ = first_middle_last_frames(canvas)
    shown = np.abs(frames[middle] - before[middle]).max(axis=2) > 3
    assert shown[:, : HALF // 2].mean() < 0.1
    assert shown[:, -HALF // 2 :].mean() > 0.9


@pytest.mark.parametrize(
    ("blend", "colour", "expected"),
    [
        ("add", "#404040", lambda shot: np.minimum(shot + 64, 255)),
        ("screen", "#404040", lambda shot: 255 - (255 - shot) * (255 - 64) / 255),
        ("multiply", "#808080", lambda shot: shot * 128 / 255),
        ("lighten", "#808080", lambda shot: np.maximum(shot, 128)),
        ("darken", "#808080", lambda shot: np.minimum(shot, 128)),
        ("difference", "#808080", lambda shot: np.abs(shot - 128)),
        (
            "overlay",
            "#c0c0c0",
            lambda shot: np.where(
                shot < 128,
                2 * shot * 192 / 255,
                255 - 2 * (255 - shot) * (255 - 192) / 255,
            ),
        ),
    ],
)
def test_a_blend_joins_what_the_effect_draws_to_the_shot(
    canvas, blend, colour, expected
):
    before = run_effect("null")
    frames = drawn(canvas, colour=colour, blend=blend)
    _, middle, _ = first_middle_last_frames(canvas)
    assert np.abs(frames[middle] - expected(before[middle])).max() <= 4


@pytest.mark.parametrize("blend", sorted(BLEND_MODES))
def test_a_blend_leaves_the_shot_where_nothing_is_drawn_and_changes_it_where_something_is(
    canvas, blend
):
    before = run_effect("null")
    frames = drawn(canvas, colour="#e04020", width=0.5, height=0.5, blend=blend)
    _, middle, _ = first_middle_last_frames(canvas)
    change = np.abs(frames[middle] - before[middle])
    inside = change[HALF // 2 + 2 : -HALF // 2 - 2, HALF // 2 + 2 : -HALF // 2 - 2]
    outside = np.concatenate([change[: HALF // 2 - 2], change[-HALF // 2 + 2 :]])
    assert outside.max() == 0
    assert inside.max(axis=2).mean() > 20


@pytest.mark.parametrize("masked", [{}, {"mask": {"matte": "wipe"}}])
def test_a_half_covered_pixel_in_difference_is_half_inverted_not_dark(canvas, masked):
    before = run_effect("null")
    frames = drawn(canvas, colour="#808080", opacity=0.5, blend="difference", **masked)
    last = effects.covered_frames(canvas)[-1]
    expected = (before[last] + np.abs(before[last] - 128)) / 2
    assert np.abs(frames[last] - expected).max() <= 3


def wipe_edge_levels(canvas, **mask) -> np.ndarray:
    frames = drawn(canvas, colour="black", mask={"matte": "wipe"} | mask)
    _, middle, _ = first_middle_last_frames(canvas)
    before = run_effect("null")[middle]
    return frames[middle].mean(axis=(0, 2)) / before.mean(axis=(0, 2))


def test_a_soft_mask_fades_its_edge_where_a_hard_one_steps(canvas):
    hard = wipe_edge_levels(canvas)
    soft = wipe_edge_levels(canvas, soft=0.3)
    between = (soft > 0.1) & (soft < 0.9)
    assert ((hard > 0.1) & (hard < 0.9)).sum() <= 1
    assert between.sum() >= 8
    assert soft[0] < 0.1 and soft[-1] > 0.9


@pytest.mark.parametrize(
    "settings",
    [
        {"mask": {"matte": "shape", "settings": {"shape": "box"}}},
        {"colour": "#404040", "blend": "add"},
    ],
)
def test_the_frames_outside_the_effect_are_untouched(canvas, settings):
    before = run_effect("null")
    frames = drawn(canvas, **settings)
    covered = set(effects.covered_frames(canvas))
    outside = [n for n in range(len(frames)) if n not in covered]
    assert np.abs(frames[outside] - before[outside]).max() <= 3


def test_a_mask_and_a_blend_work_together(canvas):
    before = run_effect("null")
    frames = drawn(canvas, colour="#404040", blend="add", mask={"matte": "wipe"})
    _, middle, _ = first_middle_last_frames(canvas)
    added = np.minimum(before[middle] + 64, 255)
    shown = np.abs(frames[middle] - added).max(axis=2) <= 4
    untouched = np.abs(frames[middle] - before[middle]).max(axis=2) <= 3
    assert shown[:, : HALF // 2].mean() > 0.9
    assert untouched[:, -HALF // 2 :].mean() > 0.9


def test_the_settings_that_are_left_out_are_not_saved():
    saved = effects.check("flat", {"colour": "white"})
    assert "mask" not in saved
    assert "blend" not in saved
    masked = effects.check("flat", {"mask": {"matte": "wipe", "soft": 0}})
    assert "soft" not in masked["mask"]
    kept = effects.check("flat", {"colour": "white", "blend": "add"})
    assert kept["blend"] == "add"


def test_a_mask_names_a_matte_that_exists():
    with pytest.raises(ValueError, match="no matte"):
        effects.check("flat", {"mask": {"matte": "nope"}})


def test_a_masked_use_names_the_version_of_its_matte():
    use = effects.Use(
        effect="flat", **{"from": 0, "to": 1}, settings={"mask": {"matte": "wipe"}}
    )
    hashes = effects.used_hashes([use])
    assert hashes["mattes/wipe"] == str(mattes.find("wipe").version)


def test_a_one_frame_masked_effect_shows_on_its_frame(canvas):
    one = canvas._replace(end=canvas.start + 1 / canvas.fps)
    before = run_effect("null")
    frames = drawn(one, mask={"matte": "wipe"})
    (frame,) = effects.covered_frames(one)
    assert (frames[frame] > 250).all()
    assert np.abs(frames[frame + 1] - before[frame + 1]).max() <= 3


def test_the_matte_settings_shape_the_mask(canvas):
    before = run_effect("null")
    frames = drawn(canvas, mask={"matte": "wipe", "settings": {"angle": 180}})
    _, middle, _ = first_middle_last_frames(canvas)
    shown = np.abs(frames[middle] - before[middle]).max(axis=2) > 3
    assert shown[:, : HALF // 2].mean() < 0.1
    assert shown[:, -HALF // 2 :].mean() > 0.9


def test_a_mask_follows_a_shot_that_starts_later_in_the_reel(library):
    shot_first = 5
    canvas = checks.effect_canvas(library)._replace(
        shot_first_frame=shot_first, shot_frames=checks.CLIP_FRAMES - shot_first
    )

    def run(chain: str) -> np.ndarray:
        timed = f"fps={checks.FPS},format=gbrp,setpts=PTS+{shot_first}/{checks.FPS}/TB"
        return checks.decode(
            [
                *checks.source("a", checks.CLIP_FRAMES - shot_first),
                "-vf",
                f"{timed},{chain},setpts=PTS-STARTPTS",
            ]
        )

    tool = effects.EFFECTS["flat"]
    settings = FLAT | {"opacity": 0.5, "mask": {"matte": "wipe"}}
    frames = run(tool.make(canvas, **dict(tool.settings.model_validate(settings))))
    before = run("null")
    _, middle, _ = first_middle_last_frames(canvas)
    index = middle - shot_first
    half_white = (before[index] + 255) / 2
    assert np.abs(frames[index] - half_white)[:, : HALF // 2].max() <= 4
    assert np.abs(frames[index] - before[index])[:, -HALF // 2 :].max() <= 3


def a_difference_effect(cut):
    use = {"effect": "flat", "from": 0, "to": 1}
    settings = FLAT | {"blend": "difference"}
    return {"effects": [Use.model_validate(use | {"settings": settings})]}


def a_difference_inset(cut):
    clip = cut.clips[0]
    box = {"x": 0, "y": 0, "width": 0.5, "height": 0.5}
    inset = {"shot": clip.shot, "file": clip.file, "in": 0, "out": 1, "from": 0}
    given = inset | {"to": 1, "box": box, "blend": "difference"}
    return {"insets": [Inset.model_validate(given)]}


@pytest.mark.usefixtures("drawn")
@pytest.mark.parametrize("change", [a_difference_effect, a_difference_inset])
def test_a_draft_that_draws_with_difference_renders_again_when_it_changes(
    folder, monkeypatch, change
):
    two_shots(folder, monkeypatch, {"transition": "cut"})
    cut = load_revision(folder)

    drawn_so = cut.model_copy(update=change(cut))

    assert "blend" not in render_inputs(folder, cut)
    assert "blend" in render_inputs(folder, drawn_so)
