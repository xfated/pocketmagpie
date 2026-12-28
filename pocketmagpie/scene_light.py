from pocketmagpie import scopes
from pocketmagpie.assemble import Revision, load_revision
from pocketmagpie.colour import Grade, matching_grade
from pocketmagpie.edit import inset_numbered
from pocketmagpie.presets import presets
from pocketmagpie.scan import clip_video
from pocketmagpie.sheets import ungraded, ungraded_reel
from pocketmagpie.shot_object import Shot, clip_of_inset, shot_numbered, shot_of
from pocketmagpie.state import Folder, State, UserError, frame_at

MOMENTS_OF_A_SHOT = 3


class SceneLight(State):
    inset: int
    clip: str
    over: list[int]
    filmed: scopes.Scope
    scene: scopes.Scope
    grade: Grade


def scene_light(folder: Folder, number: int) -> SceneLight:
    cut = load_revision(folder)
    whole = scopes.size_of_whole_pictures(folder)
    fps = presets(folder).formats[whole.format].fps
    bare = scopes.without_framing(ungraded_reel(cut))

    def picture(shot: Shot, slot: int) -> scopes.Values:
        clip = scopes.without_crop(shot.clip)
        camera = scopes.Camera(folder, bare, whole, shot.file, clip)
        [seen] = camera.pictures([shot.shown((slot + 0.5) / fps - shot.starts)])
        return seen

    laid, seen = moments_over_shots(folder, cut, number)
    own = [picture(laid, slot) for _, slot in seen]
    scene = [picture(shot, slot) for shot, slot in seen]
    return SceneLight(
        inset=number,
        clip=laid.file.clip or "",
        over=sorted({shot.number for shot, _ in seen}),
        filmed=scopes.scope(own),
        scene=scopes.scope(scene),
        grade=matching_grade(own, scene),
    )


def moments_over_shots(
    folder: Folder, cut: Revision, number: int
) -> tuple[Shot, list[tuple[Shot, int]]]:
    inset = inset_numbered(cut.insets, number)
    fps = presets(folder).formats[scopes.size_of_whole_pictures(folder).format].fps
    laid = shot_of(
        folder,
        number,
        ungraded(clip_of_inset(inset)),
        inset.from_,
        "Inset",
        clip_video,
    )
    shots = [
        shot_numbered(folder, cut, each, clip_video)
        for each in range(1, len(cut.clips) + 1)
    ]
    moments = [(shot, slot) for shot in shots for slot in _slots(shot, laid, fps)]
    if not moments:
        raise UserError(
            f"Inset {number} starts at {inset.from_:g} s, after the end of the reel. "
            "Fix: move it with pmag build"
        )
    return laid, moments


def _slots(shot: Shot, laid: Shot, fps: float) -> list[int]:
    first = max(frame_at(shot.starts, fps), frame_at(laid.starts, fps))
    end = min(frame_at(shot.ends, fps), frame_at(laid.ends, fps))
    parts = 2 * MOMENTS_OF_A_SHOT
    middles = range(1, parts, 2)
    shared = max(0, end - first)
    return sorted({first + shared * part // parts for part in middles if shared})
