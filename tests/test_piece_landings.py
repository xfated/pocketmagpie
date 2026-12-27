import json
import shutil

import cv2
import numpy as np
import pytest
from helpers import CLICKS, ffmpeg, pmag, save_fake_cutouts

from pocketmagpie import piece_landings, sheets
from pocketmagpie.assemble import Clip, Revision, load_revision
from pocketmagpie.cutouts import Of
from pocketmagpie.effects.base import Mask
from pocketmagpie.health import ShortOfMemory
from pocketmagpie.insets import Flash, InsetBox
from pocketmagpie.project import ProjectSettings
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import PlannedSize
from pocketmagpie.scan import scan
from pocketmagpie.state import CheckSettings, FolderSettings, open_folder
from pocketmagpie.to_fix import optional_notes

FPS = 30
LONG_EDGE = 320
RED, SCROLLING, SCROLLING_24 = "c001", "c002", "c003"
CUT_AT = 0.5
SCROLL_PIXELS_A_FRAME = 3
DRAFT_PIXELS_A_SOURCE_PIXEL = LONG_EDGE / 240


def scrolling(path, still, fps=FPS):
    noise = np.random.default_rng(1).integers(0, 255, (60, 260), np.uint8)
    texture = cv2.resize(noise, (1040, 240), interpolation=cv2.INTER_CUBIC)
    cv2.imwrite(str(still), texture)
    ffmpeg(
        *("-loop", "1", "-framerate", fps, "-i", still, "-t", "3"),
        *("-vf", f"crop=320:240:{SCROLL_PIXELS_A_FRAME}*n:0,format=yuv420p"),
        *("-crf", "8", path),
    )


@pytest.fixture(scope="module")
def trip(shared_template, tmp_path_factory):
    def build(made):
        ffmpeg(
            *("-f", "lavfi", "-i", f"color=c=red:s=320x240:r={FPS}:d=3"),
            *("-pix_fmt", "yuv420p", made / "a_red.mp4"),
        )
        still = tmp_path_factory.mktemp("still") / "n.png"
        scrolling(made / "b_scrolling.mp4", still)
        scrolling(made / "c_scrolling_24.mp4", still, fps=24)
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": LONG_EDGE}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.chdir(made)
            pmag("song", CLICKS)
            pmag("analyse")

    return shared_template("piece-landings", build)


@pytest.fixture
def folder(tmp_path, trip, monkeypatch):
    made = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    monkeypatch.chdir(made.root)
    return made


def window(clip=SCROLLING, start=1 - (CUT_AT - 0.2), **more):
    box = {"x": 0.5, "y": 0.35, "width": 0.6, "height": 0.3}
    return {
        "clip": clip,
        "in": start,
        "from": 0.2,
        "to": CUT_AT,
        "box": box,
        "window": True,
        **more,
    }


def build(inset, second=SCROLLING, first=RED):
    shots = [
        {"clip": first, "in": 1, "until": CUT_AT},
        {"clip": second, "in": 1, "until": 1.1},
    ]
    pmag("build", json.dumps({"clips": shots, "insets": [inset]}))


def arrival():
    [found] = pmag("landings")["arrivals"]
    return found


def test_a_window_on_the_next_shot_lands_is_seen_and_arrives_without_a_jump(folder):
    build(window())

    found = pmag("landings")

    [landing] = found["landings"]
    assert (landing["at"], landing["inset"], landing["pieces"]) == (0.2, 1, 1)
    assert landing["seen"] is True
    assert landing["off_by"] == pytest.approx(landing["at"] - landing["hit"], abs=1e-3)
    [arrived] = found["arrivals"]
    assert (arrived["at"], arrived["shot"], arrived["inset"]) == (CUT_AT, 2, 1)
    assert arrived["same_picture"] is True
    assert arrived["jump"] <= 1
    assert arrived["rest"] == pytest.approx(0.6, abs=0.05)


def test_a_wrong_clip_time_moves_by_the_scroll_and_the_draft_check_names_it(folder):
    late = 3
    build(window(start=1 - (CUT_AT - 0.2) + late / FPS))
    moved = late * SCROLL_PIXELS_A_FRAME * DRAFT_PIXELS_A_SOURCE_PIXEL

    found = arrival()

    assert found["dx"] == pytest.approx(moved, abs=1)
    assert found["dy"] == 0
    assert found["share"] == pytest.approx(moved / LONG_EDGE, abs=0.005)
    [entry] = [
        each for each in pmag("review-pack")["to_fix"] if each["what"] == "piece_jumps"
    ]
    assert f"Inset 1 moves {found['jump']:g} px right" in entry["detail"]
    assert "pmag edit join 1" in entry["detail"]


@pytest.mark.parametrize(
    ("clip", "speed"), [(SCROLLING_24, 1), (SCROLLING, 1.5)], ids=["24fps", "speed"]
)
@pytest.mark.parametrize("ends_frame", range(17, 22))
def test_a_clip_whose_frames_do_not_advance_evenly_arrives_without_a_jump(
    folder, clip, speed, ends_frame
):
    lands = 6 / FPS
    shots = [
        {"clip": RED, "in": 1, "until": CUT_AT},
        {"clip": clip, "in": 1, "until": CUT_AT + 0.6, "speed": speed},
    ]
    start = 1 - (CUT_AT - lands) * speed
    over_the_cut = {"from": lands, "to": ends_frame / FPS, "speed": speed}
    inset = window(clip, start=start) | over_the_cut
    pmag("build", json.dumps({"clips": shots, "insets": [inset]}))

    found = arrival()

    assert found["same_picture"] is True
    assert found["jump"] <= 1.5


def test_a_wrong_clip_time_is_still_a_jump_in_a_clip_of_uneven_steps(folder):
    late = 6
    build(window(SCROLLING_24, start=1 - (CUT_AT - 0.2) + late / FPS), SCROLLING_24)

    assert arrival()["dx"] >= 3 * SCROLL_PIXELS_A_FRAME


def test_a_shifted_crop_moves_by_the_shift(folder):
    build(window(crops={"reels_vertical": {"x": 0.53}}))
    moved = 0.03 * 320 * DRAFT_PIXELS_A_SOURCE_PIXEL

    found = arrival()

    assert found["dx"] == pytest.approx(moved, abs=2)


def test_another_moment_of_the_clip_is_not_the_same_picture(folder):
    build(window(start=2.2))

    found = arrival()

    assert (found["same_picture"], found["jump"]) == (False, None)


def test_flat_pictures_cannot_be_measured_or_seen_to_change(folder):
    build(window(RED, start=0), second=RED)

    found = pmag("landings")

    assert found["landings"][0]["seen"] is False
    assert "no detail" in found["arrivals"][0]["unmeasured"]
    names = [each["what"] for each in pmag("review-pack")["to_fix"]]
    assert "piece_unseen" in names


def test_an_edit_without_pieces_neither_renders_nor_decodes(folder, monkeypatch):
    build(window(window=False))
    monkeypatch.setattr(sheets, "render", None)
    monkeypatch.setattr(piece_landings, "decoded_stills", None)

    assert pmag("landings") == {"landings": [], "arrivals": []}


def test_a_measure_short_of_memory_is_a_warning_of_the_draft_check(folder, monkeypatch):
    build(window())

    def short(*_):
        raise ShortOfMemory("Fix: close something")

    monkeypatch.setattr(piece_landings, "measure", short)

    warnings = pmag("review-pack")["warnings"]

    assert any("landings of the draft were not measured" in each for each in warnings)


def drawn_size():
    return PlannedSize(
        format="reels_vertical", width=180, height=320, mode="fill", upscale=None
    )


def bounds(mask):
    rows, columns = np.nonzero(mask)
    return columns.min(), rows.min(), columns.max() + 1, rows.max() + 1


def test_a_box_piece_is_its_part_of_the_insets_box_from_when_it_lands(folder):
    build(window())
    inset = load_revision(folder).insets[0]
    boxes = [{"x": 0.25, "y": 0.5, "width": 0.5, "height": 1, "lands": 0.3}]
    matte = Mask.model_construct(matte="boxes", settings={"boxes": boxes})
    boxed = inset.model_copy(update={"window": False, "matte": matte})
    cut = load_revision(folder).model_copy(update={"insets": [boxed]})

    [piece] = piece_landings._pieces(folder, cut, drawn_size(), FPS, 33)

    assert piece.lands == 9
    assert bounds(piece.region(9)) == (36, 64, 90, 160)


def test_a_subject_piece_is_its_saved_cut_out_on_the_frame(folder):
    def left_half(_):
        matte = np.zeros((240, 320), np.uint8)
        matte[60:180, 100:160] = 255
        return matte

    save_fake_cutouts(
        folder, SCROLLING, 0.8, 1.0, Of("things"), (0.5, 0.5), (240, 320), left_half
    )
    piece = {"at": [0.5, 0.5], "lands": 0.3}
    whole = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
    build(
        window(window=False, box=whole, matte=subject_matte([piece])),
    )

    [found] = piece_landings._pieces(
        folder, load_revision(folder), drawn_size(), FPS, 33
    )

    assert found.lands == 9
    left, top, right, bottom = bounds(found.region(9))
    assert (top, bottom) == pytest.approx((80, 240), abs=3)
    assert right - left == pytest.approx(80, abs=3)


def subject_matte(pieces):
    return {"matte": "subject", "settings": {"pieces": pieces}}


def group(frame, inset=1):
    return piece_landings._Group(frame, inset, [])


def test_only_the_last_landing_of_a_fast_run_is_judged():
    groups = [group(30), group(32), group(34), group(60)]
    handover = piece_landings._Handover(62, 2, 1, 61, 62, [])

    judged = piece_landings._judged(groups, [handover], FPS)

    assert judged == {(34, 1, False), (62, 1, True)}


def test_a_judged_landing_off_the_hit_is_an_optional_note():
    landing = piece_landings.Landing(
        at=1.0, inset=2, pieces=1, hit=1.12, off_by=-0.12, judged=True, seen=True
    )
    found = piece_landings.Landings(
        landings=[landing, landing.model_copy(update={"judged": False})]
    )
    shot = Clip(slot=1, shot="s1", file="f1", **{"in": 0}, out=2, why="")
    cut = Revision(
        alternative="a",
        revision=1,
        parent=None,
        command="assemble",
        settings=ProjectSettings(),
        clips=[shot],
    )

    notes = [
        each
        for each in optional_notes(
            cut,
            FPS,
            {},
            CheckSettings(),
            song_parts=[],
            unused_moments=[],
            landings=found,
        )
        if each.what == "piece_off_hit"
    ]

    [note] = notes
    assert note.detail.startswith("Inset 2 lands 0.12 s before the hit. Fix:")
    assert "1.12 s" in note.detail


def test_a_piece_that_has_gone_before_the_cut_does_not_arrive(folder):
    build(window())
    cut = load_revision(folder)
    gone = piece_landings.Piece(1, 9, 12, lambda frame: None)

    found = list(piece_landings._handovers(cut, [gone], [0, 15, 33], FPS))

    assert found == []


def textured(seed):
    noise = np.random.default_rng(seed).integers(40, 215, (50, 30), np.uint8)
    return cv2.resize(noise, (180, 320), interpolation=cv2.INTER_CUBIC)


def busy(picture, seed):
    grain = np.random.default_rng(seed).normal(0, 17, picture.shape)
    return cv2.cvtColor(np.uint8(np.clip(picture + grain, 0, 255)), cv2.COLOR_GRAY2BGR)


@pytest.mark.parametrize(("after", "same"), [(1, True), (2, False)])
def test_a_busy_picture_is_judged_against_how_well_it_matches_itself(after, same):
    mask = np.zeros((320, 180), bool)
    mask[60:260, 30:150] = True
    handover = piece_landings._Handover(10, 2, 1, 9, 10, [])
    reel = piece_landings._Reel(FPS, [0, 10, 20], {0, 10, 20})
    pictures = {frame: busy(textured(1), frame) for frame in range(4, 10)}
    pictures |= {frame: busy(textured(after), frame) for frame in range(10, 16)}

    found = piece_landings._measured_jump(reel, handover, pictures, mask)

    assert found["same_picture"] is same
    assert found.get("jump", 0) == 0
    cut_match = piece_landings._best_match(
        piece_landings._template(pictures[9], mask, 16), pictures[10], 16
    )
    assert not cut_match.is_same_picture


def block(left, top, right, bottom, soft_edged=False):
    mask = np.zeros((1280, 720), bool)
    mask[top:bottom, left:right] = True
    return piece_landings.Piece(1, 9, None, lambda frame: mask, soft_edged)


def arriving(folder, pieces, later=(), flash=None):
    build(window())
    cut = load_revision(folder)
    pieces_inset = cut.insets[0].model_copy(update={"flash": flash})
    cut = cut.model_copy(update={"insets": [pieces_inset, *later]})
    size = drawn_size().model_copy(update={"width": 720, "height": 1280})
    reel = piece_landings._Reel(FPS, [0, 15, 33], set())
    drawn = piece_landings._Drawn(cut, pieces, size, reel)
    handover = piece_landings._Handover(15, 2, 1, 14, 15, pieces)
    return piece_landings._arriving_region(drawn, handover)


def test_a_cut_out_loses_its_blended_edge_unless_nothing_would_be_left(folder):
    thick = arriving(folder, [block(100, 100, 200, 200, soft_edged=True)])
    thin = arriving(folder, [block(100, 100, 105, 200, soft_edged=True)])
    hard = arriving(folder, [block(100, 100, 200, 200)])

    assert bounds(thick) == (103, 103, 197, 197)
    assert bounds(thin) == (100, 100, 105, 200)
    assert bounds(hard) == (100, 100, 200, 200)


def test_pieces_that_still_flash_at_the_hand_over_are_not_measured(folder):
    steady = block(100, 100, 200, 200)
    flashing = block(300, 300, 400, 400)._replace(lands=14)
    flash = Flash(seconds=0.04)

    assert bounds(arriving(folder, [steady, flashing], flash=flash)) == (
        (100, 100, 200, 200)
    )
    assert "still flashes" in arriving(folder, [flashing], flash=flash)


def test_what_later_insets_cover_is_not_measured(folder):
    build(window())
    over = load_revision(folder).insets[0].model_copy(update={"window": False})
    left_half = over.model_copy(
        update={"box": InsetBox(x=0.25, y=0.5, width=0.5, height=1)}
    )
    everything = over.model_copy(
        update={"box": InsetBox(x=0.5, y=0.5, width=1, height=1)}
    )
    piece = [block(300, 100, 500, 200)]

    assert bounds(arriving(folder, piece, later=[left_half])) == (360, 100, 500, 200)
    assert "cover all" in arriving(folder, piece, later=[everything])


def test_the_first_pieces_of_a_window_on_its_own_shot_are_not_asked_to_be_seen(
    folder,
):
    halves = [
        {"x": x, "y": 0.5, "width": 0.5, "height": 1, "lands": lands}
        for x, lands in ((0.25, 0.2), (0.75, 0.3))
    ]
    whole = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
    matte = {"matte": "boxes", "settings": {"boxes": halves}}
    build(window(start=1.2, box=whole, matte=matte), second=RED, first=SCROLLING)

    first, second = pmag("landings")["landings"]

    assert first["seen"] is None
    assert second["seen"] is not None
