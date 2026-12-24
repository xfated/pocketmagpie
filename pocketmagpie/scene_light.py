from pocketmagpie import scopes
from pocketmagpie.assemble import load_revision
from pocketmagpie.colour import Grade, matching_grade
from pocketmagpie.edit import inset_numbered
from pocketmagpie.presets import presets
from pocketmagpie.scan import File, Video
from pocketmagpie.sheets import ungraded_reel
from pocketmagpie.shot_object import Shot, clip_of_inset, shot_of, shot_shown_at
from pocketmagpie.state import Folder, State, UserError
from pocketmagpie.zones import Filmed, missing_cut_outs

MOMENTS = 3


class SceneLight(State):
    inset: int
    clip: str
    over: list[int]
    filmed: scopes.Scope
    scene: scopes.Scope
    grade: Grade


def scene_light(folder: Folder, number: int) -> SceneLight:
    cut = load_revision(folder)
    inset = inset_numbered(cut.insets, number)
    whole = scopes.size_of_whole_pictures(folder)
    fps = presets(folder).formats[whole.format].fps
    bare = scopes.without_framing(ungraded_reel(cut))
    laid = shot_of(
        folder, number, clip_of_inset(inset), inset.from_, "Inset", _video_or_photo
    )
    length = inset.to - inset.from_
    moments = [inset.from_ + (each + 0.5) * length / MOMENTS for each in range(MOMENTS)]
    under = [shot_shown_at(folder, cut, at, fps, _video_or_photo) for at in moments]
    for shot in under:
        filmed = Filmed.of(folder, shot.file, shot.clip)
        if refusals := missing_cut_outs(filmed, shot.clip.zones):
            raise UserError("\n".join(refusals))

    def picture(shot: Shot, at: float) -> scopes.Values:
        clip = scopes.without_crop(shot.clip)
        camera = scopes.Camera(folder, bare, whole, shot.file, clip)
        [seen] = camera.pictures([shot.shown(at - shot.starts)])
        return seen

    own = [picture(laid, at) for at in moments]
    scene = [picture(shot, at) for shot, at in zip(under, moments, strict=True)]
    return SceneLight(
        inset=number,
        clip=laid.file.clip or "",
        over=sorted({shot.number for shot in under}),
        filmed=scopes.scope(own),
        scene=scopes.scope(scene),
        grade=matching_grade(own, scene),
    )


def _video_or_photo(file: File) -> Video:
    assert file.video
    return file.video
