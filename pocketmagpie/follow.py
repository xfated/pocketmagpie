from itertools import pairwise

from pocketmagpie.framing import Crop, Mode, TrackPoint, view
from pocketmagpie.scan import Video
from pocketmagpie.state import Seconds
from pocketmagpie.timing import FollowPath, FollowPoint, Speed, reel_time


def _area_until(times: list[Seconds], values: list[float], until: Seconds) -> float:
    if until <= times[0]:
        return values[0] * (until - times[0])
    area = 0.0
    for (start, end), (before, after) in zip(
        pairwise(times), pairwise(values), strict=False
    ):
        stop = min(until, end)
        if stop <= start:
            break
        value = before + (after - before) * (stop - start) / (end - start)
        area += (before + value) / 2 * (stop - start)
    return area + values[-1] * max(0.0, until - times[-1])


def _average(times: list[Seconds], values: list[float], window: Seconds) -> list[float]:
    if window <= 0:
        return values
    reach = window / 2
    return [
        (
            _area_until(times, values, at + reach)
            - _area_until(times, values, at - reach)
        )
        / window
        for at in times
    ]


def _limited(values: list[float], times: list[Seconds], speed: float) -> list[float]:
    limited = values[:1]
    for (before, now), value in zip(pairwise(times), values[1:], strict=True):
        reach = speed * (now - before)
        limited.append(min(max(value, limited[-1] - reach), limited[-1] + reach))
    return limited


def follow_path(
    video: Video,
    shape: float,
    track: list[TrackPoint],
    crop: Crop | None,
    mode: Mode,
    *,
    smoothing: Seconds,
    limit: float,
    speed: Speed,
    start: Seconds,
    reverse: bool = False,
    footage: Seconds = 0,
) -> FollowPath:
    if len(track) < 2 or (mode == "fit" and not crop):
        return ()
    boxes = [view(video, shape, point.box, crop, mode) for point in track]
    if reverse:
        times = [-reel_time(speed, footage - (point.at - start)) for point in track]
    else:
        times = [reel_time(speed, point.at - start) for point in track]
    lefts = _limited(
        _average(times, [box[0] for box in boxes], smoothing), times, limit
    )
    tops = _limited(_average(times, [box[1] for box in boxes], smoothing), times, limit)
    return tuple(
        FollowPoint(at, left, top)
        for at, left, top in zip(times, lefts, tops, strict=True)
    )
