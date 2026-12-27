import math
from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import compose
from pocketmagpie.assemble import Revision
from pocketmagpie.beat_cuts import hits_in_reel, nearest_off
from pocketmagpie.insets import POSITION, SCALE, Inset
from pocketmagpie.keys import on_frames
from pocketmagpie.proxies import clips
from pocketmagpie.render import PlannedSize
from pocketmagpie.scan import File, read_video
from pocketmagpie.sheets import decoded_stills
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at
from pocketmagpie.windows import shot_frames

# In 4 studied edits the pieces of a fast run came 0.07 to 0.11 s apart.
RUN_SECONDS = 0.15
ARRIVES_WITHIN_FRAMES = 2
ORDINARY_PAIRS = 3
SEARCH_OF_HEIGHT = 0.05
SMALLEST_TEMPLATE_PIXELS = 8
TIE_LEVELS_PER_PIXEL = 0.01
DETAIL_BLUR_SIGMA = 5
# Chosen on small test renders, not on real footage: h264 noise stayed under them, and a
# flat picture, a zoom of 1.2 or another picture did not.
LEAST_DETAIL_LEVELS = 2.0
SAME_PICTURE_LEVELS = 12.0
SAME_PICTURE_CORRELATION = 0.8
# Measured on a drive under a steel bridge, too busy for the two limits above: 25.8 levels
# and 0.849 at the cut, where the ordinary pairs around it gave 25.0/0.856 and 25.4/0.852.
LEVELS_OVER_ORDINARY = 1.25
CORRELATION_UNDER_ORDINARY = 0.05
# A choice, not a measurement: an ordinary pair below this is no yardstick, as the picture
# changes too much from frame to frame.
LEAST_ORDINARY_CORRELATION = 0.6
# The edge of a cut-out is blended with what is under it. On a kangaroo drawn 1280 high the
# levels were 15.8 with the plain mask and 9.7 with 3 px taken off its edge.
SOFT_EDGE_OF_HEIGHT = 3 / 1280
WHOLE_BOX = (0.5, 0.5, 1, 1)

Frame = int
Mask = NDArray[np.bool_]
Picture = NDArray[np.uint8]
Region = Callable[[Frame], Mask | None]


class Piece(NamedTuple):
    inset: int
    number: int
    lands: Frame
    until: Frame | None
    region: Region
    soft_edged: bool = False

    def shown_at(self, frame: Frame) -> bool:
        return self.lands <= frame and (self.until is None or frame < self.until)


class Landing(State):
    at: Seconds
    inset: int
    pieces: int
    hit: Seconds | None
    off_by: Seconds | None
    judged: bool
    seen: bool | None


class Arrival(State):
    at: Seconds
    shot: int
    inset: int
    hit: Seconds | None
    off_by: Seconds | None
    judged: bool
    jump: float | None = None
    share: float | None = None
    dx: float | None = None
    dy: float | None = None
    same_picture: bool | None = None
    unmeasured: str | None = None
    rest: Seconds = 0


class Landings(State):
    landings: list[Landing] = Field(default_factory=list)
    arrivals: list[Arrival] = Field(default_factory=list)


def is_counted(inset: Inset) -> bool:
    if inset.matte:
        return inset.matte.matte in ("boxes", "subject")
    return inset.window


def is_window_of_pieces(inset: Inset) -> bool:
    box = inset.box
    full = (box.x, box.y, box.width, box.height, box.scale) == (0.5, 0.5, 1, 1, 1)
    return inset.window and full and inset.matte is not None and is_counted(inset)


def shows_the_shot_it_lies_in(
    inset: Inset, file: str, begins: Frame, ends: Frame, fps: float
) -> bool:
    starts, stops = frame_at(inset.from_, fps), frame_at(inset.to, fps)
    return (
        is_window_of_pieces(inset)
        and inset.file == file
        and begins <= starts
        and stops <= ends
    )


def lies_in_its_own_shot(
    inset: Inset, file: str, begins: Frame, ends: Frame, fps: float
) -> bool:
    ends_before_the_shot = frame_at(inset.to, fps) < ends
    return ends_before_the_shot and shows_the_shot_it_lies_in(
        inset, file, begins, ends, fps
    )


def has_pieces(cut: Revision) -> bool:
    return any(map(is_counted, cut.insets))


class _Group(NamedTuple):
    frame: Frame
    inset: int
    pieces: list[Piece]


class _Handover(NamedTuple):
    frame: Frame
    shot: int
    inset: int
    before: Frame
    after: Frame
    pieces: list[Piece]


class _Reel(NamedTuple):
    fps: float
    borders: list[Frame]
    breaks: set[Frame]

    @property
    def frames(self) -> Frame:
        return self.borders[-1]

    def is_ordinary(self, frame: Frame) -> bool:
        return 0 < frame < self.frames and frame not in self.breaks

    def ordinary_before(self, frame: Frame) -> list[Frame]:
        earlier = range(frame - ORDINARY_PAIRS, frame)
        return [each for each in earlier if self.is_ordinary(each)]


def measure(
    folder: Folder,
    cut: Revision,
    video: Path,
    size: PlannedSize,
    fps: float,
    seen_levels: float,
) -> Landings:
    if not has_pieces(cut):
        return Landings()
    borders = shot_frames(cut.clips, fps)[1]
    pieces = [*_pieces(folder, cut, size, fps, borders[-1])]
    returns = [*_returns(cut, pieces, borders, (size.width, size.height), fps)]
    groups = _groups([*pieces, *returns])
    handovers = [*_handovers(cut, pieces, borders, fps)]
    reel = _Reel(fps, borders, _breaks(cut, groups, borders, fps))
    frames = _frames_needed(reel, groups, handovers)
    pictures = _decoded(video, frames, (size.width, size.height))
    hits = hits_in_reel(folder, cut.settings.song)
    judged = _judged(groups, handovers, fps)
    drawn = _Drawn(cut, pieces, size, reel)
    unchanged = _starts_unchanged(cut, borders, fps)
    return Landings(
        landings=[
            _landing(
                reel,
                group,
                pictures,
                hits,
                judged,
                None if (group.frame, group.inset) in unchanged else seen_levels,
            )
            for group in groups
        ],
        arrivals=[
            _arrival(reel, each, drawn, groups, pictures, hits, judged)
            for each in handovers
        ],
    )


def _starts_unchanged(
    cut: Revision, borders: list[Frame], fps: float
) -> set[tuple[Frame, int]]:
    shots = list(zip(cut.clips, pairwise(borders), strict=True))
    return {
        (frame_at(inset.from_, fps), number)
        for number, inset in enumerate(cut.insets, 1)
        if any(
            shows_the_shot_it_lies_in(inset, clip.file, begins, ends, fps)
            for clip, (begins, ends) in shots
        )
    }


def _frame_range(inset: Inset, fps: float, frames: Frame) -> range:
    return range(frame_at(inset.from_, fps), min(frame_at(inset.to, fps), frames))


def _pieces(
    folder: Folder, cut: Revision, size: PlannedSize, fps: float, frames: Frame
) -> Iterator[Piece]:
    files = {file.id: file for file in clips(folder)}
    for number, inset in enumerate(cut.insets, 1):
        if not is_counted(inset):
            continue
        shown = _frame_range(inset, fps, frames)
        if not inset.matte:
            box = _box_region(inset, size, fps, WHOLE_BOX)
            found = [Piece(number, 1, shown.start, None, box)]
        elif inset.matte.matte == "boxes":
            found = [*_box_pieces(number, inset, size, fps)]
        else:
            file = files[inset.file]
            found = [*_subject_pieces(folder, cut, number, inset, file, size, fps)]
        yield from (each for each in found if each.lands in shown)


def _lands_on(lands: Seconds, inset: Inset, fps: float) -> Frame:
    return max(frame_at(lands, fps), frame_at(inset.from_, fps))


def _box_pieces(
    number: int, inset: Inset, size: PlannedSize, fps: float
) -> Iterator[Piece]:
    assert inset.matte
    for place, box in enumerate(inset.matte.settings["boxes"], 1):
        parts = box["x"], box["y"], box["width"], box["height"]
        until = box.get("until")
        yield Piece(
            number,
            place,
            _lands_on(box["lands"], inset, fps),
            None if until is None else frame_at(until, fps),
            _box_region(inset, size, fps, parts),
        )


def _box_region(
    inset: Inset,
    size: PlannedSize,
    fps: float,
    parts: tuple[float, float, float, float],
) -> Region:
    across, down = (
        on_frames(keys, fps, POSITION) for keys in (inset.box.x, inset.box.y)
    )
    scale = on_frames(inset.box.scale, fps, SCALE)

    def region(frame: Frame) -> Mask:
        box_wide = size.width * inset.box.width * scale(frame)
        box_high = size.height * inset.box.height * scale(frame)
        left = size.width * across(frame) - box_wide / 2
        top = size.height * down(frame) - box_high / 2
        box = _Rectangle(left, top, box_wide, box_high)
        drawn_over = box
        if inset.matte_over == "frame":
            drawn_over = _Rectangle(0, 0, size.width, size.height)
        frame_size = size.width, size.height
        return drawn_over.part(*parts).mask(frame_size) & box.mask(frame_size)

    return region


class _Rectangle(NamedTuple):
    left: float
    top: float
    width: float
    height: float

    def part(self, x: float, y: float, width: float, height: float) -> "_Rectangle":
        return _Rectangle(
            self.left + (x - width / 2) * self.width,
            self.top + (y - height / 2) * self.height,
            width * self.width,
            height * self.height,
        )

    def mask(self, frame_size: tuple[int, int]) -> Mask:
        wide, high = frame_size
        found = np.zeros((high, wide), bool)
        found[
            max(0, round(self.top)) : max(0, round(self.top + self.height)),
            max(0, round(self.left)) : max(0, round(self.left + self.width)),
        ] = True
        return found


def _returns(
    cut: Revision,
    pieces: Sequence[Piece],
    borders: list[Frame],
    box: tuple[int, int],
    fps: float,
) -> Iterator[Piece]:
    for number, inset in enumerate(cut.insets, 1):
        own = [each for each in pieces if each.inset == number]
        if not own or not _pops_a_shot(cut, inset, borders, fps):
            continue
        back = frame_at(inset.to, fps)
        still_on = [each for each in own if each.shown_at(back - 1)]
        yield Piece(number, 0, back, None, _all_but(still_on, back - 1, box))


def _pops_a_shot(cut: Revision, inset: Inset, borders: list[Frame], fps: float) -> bool:
    return any(
        lies_in_its_own_shot(inset, clip.file, begins, ends, fps)
        for clip, (begins, ends) in zip(cut.clips, pairwise(borders), strict=True)
    )


def _all_but(pieces: Sequence[Piece], on: Frame, box: tuple[int, int]) -> Region:
    def region(frame: Frame) -> Mask:
        covered = _union(pieces, on)
        width, height = box
        everything = np.ones((height, width), bool)
        return everything if covered is None else everything & ~covered

    return region


def _subject_pieces(
    folder: Folder,
    cut: Revision,
    number: int,
    inset: Inset,
    file: File,
    size: PlannedSize,
    fps: float,
) -> Iterator[Piece]:
    assert inset.matte
    listed = inset.matte.settings["pieces"]
    for place, piece in enumerate(listed, 1):
        alone = inset.matte.model_copy(
            update={
                "settings": inset.matte.settings | {"pieces": [_cut_as(piece, listed)]}
            }
        )
        layer = compose.Layer(
            inset.model_copy(update={"matte": alone}),
            file,
            frame_at(inset.from_, fps),
            frame_at(inset.to, fps),
            inset.playback,
            number=number,
        )
        scene = compose.Scene(
            folder,
            size.format,
            (size.width, size.height),
            fps,
            cut.settings.look,
            False,
            cut.settings.grade,
            size.mode,
            cut.settings.framing,
            inset_layers=[layer],
        )
        lands = _lands_on(piece["lands"], inset, fps)
        until = piece.get("until")
        yield Piece(
            number,
            place,
            lands,
            None if until is None else frame_at(until, fps),
            _cut_out_region(scene, number),
            soft_edged=True,
        )


def _cut_as(piece: dict[str, Any], listed: list[dict[str, Any]]) -> dict[str, Any]:
    timing = ("lands", "until")
    target = {name: value for name, value in piece.items() if name not in timing}
    earliest = min(
        each["lands"]
        for each in listed
        if {name: value for name, value in each.items() if name not in timing} == target
    )
    return target | {"lands": earliest}


def _cut_out_region(scene: compose.Scene, number: int) -> Region:
    try:
        cut_out = compose._cut_out_on_frame(scene, number)
    except UserError:
        return lambda frame: None
    return cut_out


def _union(pieces: Sequence[Piece], frame: Frame) -> Mask | None:
    masks = [each.region(frame) for each in pieces]
    found = [mask for mask in masks if mask is not None and mask.any()]
    return np.logical_or.reduce(found) if found else None


def _groups(pieces: Sequence[Piece]) -> list[_Group]:
    found: dict[tuple[Frame, int], list[Piece]] = {}
    for piece in pieces:
        found.setdefault((piece.lands, piece.inset), []).append(piece)
    return [_Group(*key, each) for key, each in sorted(found.items())]


def _handovers(
    cut: Revision, pieces: Sequence[Piece], borders: list[Frame], fps: float
) -> Iterator[_Handover]:
    for number, inset in enumerate(cut.insets, 1):
        own = [each for each in pieces if each.inset == number]
        shown = _frame_range(inset, fps, borders[-1])
        if _pops_a_shot(cut, inset, borders, fps):
            continue
        for shot, (clip, (begins, ends)) in enumerate(
            zip(cut.clips, pairwise(borders), strict=True), 1
        ):
            ends_here = abs(shown.stop - begins) <= ARRIVES_WITHIN_FRAMES
            arrives = (
                shot > 1
                and clip.file == inset.file
                and shown.start < begins
                and (ends_here or begins in shown)
            )
            if not arrives or not any(each.lands < begins for each in own):
                continue
            hands_over_later = begins < shown.stop < ends
            before = shown.stop - 1 if hands_over_later else min(begins, shown.stop) - 1
            after = shown.stop if hands_over_later else begins
            landed = [each for each in own if each.shown_at(before)]
            if not landed:
                continue
            yield _Handover(begins, shot, number, before, after, landed)
            break


def _breaks(
    cut: Revision, groups: Sequence[_Group], borders: list[Frame], fps: float
) -> set[Frame]:
    ends = {frame_at(inset.to, fps) for inset in cut.insets}
    flashes = {
        group.frame + flash.frames(fps)
        for group in groups
        if (flash := cut.insets[group.inset - 1].flash)
    }
    goes = {
        each.until
        for group in groups
        for each in group.pieces
        if each.until is not None
    }
    return {*borders, *ends, *flashes, *goes, *(group.frame for group in groups)}


def _frames_needed(
    reel: _Reel, groups: Sequence[_Group], handovers: Sequence[_Handover]
) -> list[Frame]:
    found: set[Frame] = set()
    for group in groups:
        for frame in [*reel.ordinary_before(group.frame), group.frame]:
            found |= {frame - 1, frame}
    for each in handovers:
        found |= {each.before - 1, each.before, each.after, each.after + 1}
    return sorted(frame for frame in found if 0 <= frame < reel.frames)


def _decoded(
    video: Path, frames: list[Frame], box: tuple[int, int]
) -> dict[Frame, Picture]:
    if not frames:
        return {}
    probed = read_video(video)
    assert probed
    return dict(zip(frames, decoded_stills(video, probed, frames, box), strict=False))


def _judged(
    groups: Sequence[_Group], handovers: Sequence[_Handover], fps: float
) -> set[tuple[Frame, int, bool]]:
    events = sorted(
        [(each.frame, False, each.inset) for each in groups]
        + [(each.frame, True, each.inset) for each in handovers]
    )
    last_of_runs = [
        earlier
        for earlier, later in pairwise(events)
        if (later[0] - earlier[0]) / fps >= RUN_SECONDS
    ]
    return {
        (frame, inset, arrives)
        for frame, arrives, inset in [*last_of_runs, *events[-1:]]
    }


def _to_hit(
    at: Seconds, hits: Sequence[Seconds]
) -> tuple[Seconds | None, Seconds | None]:
    ahead = nearest_off(hits, at)
    if ahead is None:
        return None, None
    return round(at + ahead, 3), -ahead or 0.0


def _changed(pictures: dict[Frame, Picture], frame: Frame, mask: Mask) -> float:
    difference = cv2.absdiff(pictures[frame], pictures[frame - 1])
    return float(difference[mask].mean())


def _landing(
    reel: _Reel,
    group: _Group,
    pictures: dict[Frame, Picture],
    hits: Sequence[Seconds],
    judged: set[tuple[Frame, int, bool]],
    seen_levels: float | None,
) -> Landing:
    at = round(group.frame / reel.fps, 3)
    hit, off_by = _to_hit(at, hits)
    mask = _union(group.pieces, group.frame)
    seen = None
    if seen_levels is not None and mask is not None and group.frame > 0:
        before = [
            _changed(pictures, each, mask) for each in reel.ordinary_before(group.frame)
        ]
        ordinary = float(np.mean(before)) if before else 0.0
        seen = _changed(pictures, group.frame, mask) - ordinary >= seen_levels
    return Landing(
        at=at,
        inset=group.inset,
        pieces=len(group.pieces),
        hit=hit,
        off_by=off_by,
        judged=(group.frame, group.inset, False) in judged,
        seen=seen,
    )


class _Drawn(NamedTuple):
    cut: Revision
    pieces: list[Piece]
    size: PlannedSize
    reel: _Reel

    def covered_above(self, inset: int, frame: Frame) -> Mask | None:
        over: list[Piece] = []
        for number, each in enumerate(self.cut.insets, 1):
            shown = _frame_range(each, self.reel.fps, self.reel.frames)
            if number <= inset or frame not in shown:
                continue
            if is_counted(each):
                over += [
                    piece
                    for piece in self.pieces
                    if piece.inset == number and piece.shown_at(frame)
                ]
            else:
                box = _box_region(each, self.size, self.reel.fps, WHOLE_BOX)
                over.append(Piece(number, 0, frame, None, box))
        return _union(over, frame)

    def flash_frames(self, inset: int) -> int:
        flash = self.cut.insets[inset - 1].flash
        return flash.frames(self.reel.fps) if flash else 0


def _arriving_region(drawn: _Drawn, handover: _Handover) -> Mask | str:
    flashed = drawn.flash_frames(handover.inset)
    steady = [
        each for each in handover.pieces if each.lands + flashed <= handover.before
    ]
    if not steady:
        return "every landed piece still flashes on the frame before the hand-over"
    mask = _union(steady, handover.before)
    if mask is None:
        return "the landed region is not on screen, or has no cut-out"
    if all(each.soft_edged for each in steady):
        mask = _inside_the_soft_edge(mask)
    for frame in (handover.before, handover.after):
        covered = drawn.covered_above(handover.inset, frame)
        if covered is not None:
            mask = mask & ~covered
    if not mask.any():
        return "later insets cover all of the landed region"
    return mask


def _inside_the_soft_edge(mask: Mask) -> Mask:
    edge = math.ceil(SOFT_EDGE_OF_HEIGHT * mask.shape[0])
    square = np.ones((2 * edge + 1, 2 * edge + 1), np.uint8)
    inside = np.asarray(cv2.erode(mask.astype(np.uint8), square) > 0, bool)
    return inside if inside.any() else mask


class _Match(NamedTuple):
    dx: int
    dy: int
    levels: float
    correlation: float

    @property
    def is_same_picture(self) -> bool:
        return (
            self.levels <= SAME_PICTURE_LEVELS
            and self.correlation >= SAME_PICTURE_CORRELATION
        )

    @property
    def is_a_yardstick(self) -> bool:
        return self.correlation >= LEAST_ORDINARY_CORRELATION

    def is_about_as_good_as(self, ordinary: "_Match") -> bool:
        return (
            self.levels <= ordinary.levels * LEVELS_OVER_ORDINARY
            and self.correlation >= ordinary.correlation - CORRELATION_UNDER_ORDINARY
        )


class _Template(NamedTuple):
    top: int
    left: int
    picture: NDArray[np.float32]
    mask: NDArray[np.float32]

    def has_detail(self) -> bool:
        blurred = cv2.GaussianBlur(self.picture, (0, 0), DETAIL_BLUR_SIGMA)
        fine = (self.picture - blurred)[self.mask > 0]
        return float(fine.std()) >= LEAST_DETAIL_LEVELS


def _grey(picture: Picture) -> NDArray[np.float32]:
    return np.asarray(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), np.float32)


def _template(picture: Picture, mask: Mask, search: int) -> _Template:
    height, width = mask.shape
    inner = np.zeros_like(mask)
    inner[search : height - search, search : width - search] = True
    kept = mask & inner
    rows, columns = np.nonzero(kept if _is_large(kept) else mask)
    top, left = int(rows.min()), int(columns.min())
    window = slice(top, int(rows.max()) + 1), slice(left, int(columns.max()) + 1)
    return _Template(
        top, left, _grey(picture)[window], np.asarray(mask[window], np.float32)
    )


def _is_large(mask: Mask) -> bool:
    rows, columns = np.nonzero(mask)
    if not rows.size:
        return False
    return int(min(np.ptp(rows), np.ptp(columns))) >= SMALLEST_TEMPLATE_PIXELS


def _best_match(template: _Template, picture: Picture, search: int) -> _Match:
    grey = _grey(picture)
    high, wide = template.picture.shape
    first_row = max(0, template.top - search)
    first_column = max(0, template.left - search)
    area = grey[
        first_row : template.top + high + search,
        first_column : template.left + wide + search,
    ]
    middle = float(template.picture.mean())
    squared = cv2.matchTemplate(
        area - middle, template.picture - middle, cv2.TM_SQDIFF, mask=template.mask
    )
    levels = np.sqrt(np.maximum(squared, 0) / template.mask.sum())
    rows, columns = np.indices(levels.shape)
    down = rows + first_row - template.top
    across = columns + first_column - template.left
    cost = levels + TIE_LEVELS_PER_PIXEL * np.hypot(across, down)
    row, column = divmod(int(np.argmin(cost)), levels.shape[1])
    found = area[row : row + high, column : column + wide]
    return _Match(
        int(across[row, column]),
        int(down[row, column]),
        float(levels[row, column]),
        _correlation(template, found),
    )


def _correlation(template: _Template, found: NDArray[np.float32]) -> float:
    kept = template.mask > 0
    one, other = (each[kept] - each[kept].mean() for each in (template.picture, found))
    spread = float(np.sqrt(np.square(one).sum() * np.square(other).sum()))
    return float((one * other).sum()) / spread if spread else 0.0


def _ordinary_matches(
    reel: _Reel,
    handover: _Handover,
    pictures: dict[Frame, Picture],
    mask: Mask,
    search: int,
) -> Iterator[_Match]:
    pairs = [
        (handover.before - 1, handover.before),
        (handover.after, handover.after + 1),
    ]
    for first, second in pairs:
        if not reel.is_ordinary(second) or first < 0:
            continue
        template = _template(pictures[first], mask, search)
        match = _best_match(template, pictures[second], search)
        if match.is_a_yardstick:
            yield match


def _measured_jump(
    reel: _Reel, handover: _Handover, pictures: dict[Frame, Picture], mask: Mask
) -> dict[str, object]:
    height = mask.shape[0]
    search = math.ceil(SEARCH_OF_HEIGHT * height)
    template = _template(pictures[handover.before], mask, search)
    if not template.has_detail():
        return {"unmeasured": "the landed region has no detail to match, like flat sky"}
    match = _best_match(template, pictures[handover.after], search)
    ordinary = list(_ordinary_matches(reel, handover, pictures, mask, search))
    if not match.is_same_picture and not any(map(match.is_about_as_good_as, ordinary)):
        return {"same_picture": False}
    across, down = (ordinary[0].dx, ordinary[0].dy) if ordinary else (0, 0)
    dx, dy = match.dx - across, match.dy - down
    jump = math.hypot(dx, dy)
    return {
        "same_picture": True,
        "jump": round(jump, 1),
        "share": round(jump / height, 4),
        "dx": dx,
        "dy": dy,
    }


def _rest(reel: _Reel, groups: Sequence[_Group], frame: Frame) -> Seconds:
    later = [
        *(border for border in reel.borders if border > frame),
        *(group.frame for group in groups if group.frame > frame),
    ]
    return round((min(later, default=reel.frames) - frame) / reel.fps, 3)


def _arrival(
    reel: _Reel,
    handover: _Handover,
    drawn: _Drawn,
    groups: Sequence[_Group],
    pictures: dict[Frame, Picture],
    hits: Sequence[Seconds],
    judged: set[tuple[Frame, int, bool]],
) -> Arrival:
    at = round(handover.frame / reel.fps, 3)
    hit, off_by = _to_hit(at, hits)
    region = _arriving_region(drawn, handover)
    measured = (
        {"unmeasured": region}
        if isinstance(region, str)
        else _measured_jump(reel, handover, pictures, region)
    )
    return Arrival.model_validate(
        {
            "at": at,
            "shot": handover.shot,
            "inset": handover.inset,
            "hit": hit,
            "off_by": off_by,
            "judged": (handover.frame, handover.inset, True) in judged,
            "rest": _rest(reel, groups, handover.frame),
        }
        | measured
    )
