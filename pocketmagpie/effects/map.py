from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationInfo

from pocketmagpie import maps
from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    KeyedFraction,
    MotionFps,
    Moving,
    colour_channels,
    effect,
    held_frames,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.effects.path import Dash, DrawFrom, DrawTo, Gap, Opacity
from pocketmagpie.keys import UNIT, Ease, check_key_order, on_frames
from pocketmagpie.layers import map as drawn
from pocketmagpie.layers.map_view import Stop, View, fitted, view_on_frame
from pocketmagpie.layers.path import End
from pocketmagpie.places import (
    PLACE_HELP,
    GivenPlace,
    PlaceSetting,
    refuse_a_region_named_like_its_city,
    resolve,
    spot,
)
from pocketmagpie.song import Time
from pocketmagpie.state import State, frame_at

PAINT_PATTERN = "^(none|black|white|#[0-9a-fA-F]{6})$"
Paint = Annotated[str, Field(pattern=PAINT_PATTERN)]
MOST_PLACES = 50
Margin = Annotated[float, Field(ge=0, le=0.4)]
Closest = Annotated[float, Field(ge=1, le=20000)]
PointSetting = Annotated[
    PlaceSetting, AfterValidator(refuse_a_region_named_like_its_city)
]
Shown = Annotated[list[PlaceSetting], Field(max_length=MOST_PLACES)]


def _has_a_shape(place: str | GivenPlace) -> str | GivenPlace:
    if isinstance(place, GivenPlace) or resolve(place).shape is None:
        raise ValueError(
            "only a country or region can be highlighted. Fix: give one by its full "
            "name, as pmag maps find prints it"
        )
    return place


class ViewKey(State):
    at: Time
    show: Shown = Field(min_length=1)
    margin: Margin | None = None
    closest: Closest | None = None
    ease: Ease | Literal["hold"] = "linear"


class Highlight(State):
    region: Annotated[PlaceSetting, AfterValidator(_has_a_shape)]
    colour: Colour = "#f2b134"
    opacity: KeyedFraction = 0.85


class Route(State):
    through: list[PointSetting] = Field(min_length=2, max_length=MOST_PLACES)
    bend: float = Field(default=0, ge=0, le=1)
    colour: Colour = "#d9432f"
    line: float = Field(default=0.005, gt=0, le=0.05)
    draw_from: DrawFrom = 0
    draw_to: DrawTo = 1
    dash: Dash = 0
    gap: Gap = 0
    start: End = "none"
    end: End = "none"
    head: float = Field(default=4, ge=1, le=20)


class Pin(State):
    place: PointSetting
    size: float = Field(default=0.016, gt=0, le=0.2)
    colour: Colour = "#222222"
    shape: Literal["dot", "ring"] = "dot"
    from_: Time | None = Field(default=None, alias="from")


def _in_time_order(views: list[ViewKey] | None) -> list[ViewKey] | None:
    if views is not None:
        check_key_order(views)
    return views


def _show_or_views(
    views: list[ViewKey] | None, info: ValidationInfo
) -> list[ViewKey] | None:
    if "show" in info.data and bool(info.data["show"]) == (views is not None):
        raise ValueError(
            "give show for a still view or views for a moving one, not both"
        )
    return views


def view_stops(
    show: list[str | GivenPlace],
    views: list[ViewKey] | None,
    margin: float,
    closest: float,
    aspect: float,
) -> list[Stop]:
    def fit(places: list[str | GivenPlace], edge: float, least: float) -> View:
        return fitted([spot(place) for place in places], edge, least, aspect)

    if views is None:
        return [Stop(0, "linear", fit(show, margin, closest))]
    return [
        Stop(
            view.at,
            view.ease,
            fit(
                view.show,
                margin if view.margin is None else view.margin,
                closest if view.closest is None else view.closest,
            ),
        )
        for view in views
    ]


def bgr(colour: str) -> drawn.Bgr | None:
    if colour == "none":
        return None
    red, green, blue = colour_channels(colour)
    return blue, green, red


def _route_of(route: Route, height: int) -> drawn.Route:
    colour = bgr(route.colour)
    assert colour
    return drawn.Route(
        drawn.arced([spot(place).point for place in route.through], route.bend),
        colour,
        route.line * height,
        route.dash * height,
        route.gap * height,
        route.start,
        route.end,
        route.head,
    )


def _pin_of(pin: Pin, height: int) -> drawn.Pin:
    colour = bgr(pin.colour)
    assert colour
    return drawn.Pin(
        spot(pin.place).point, pin.size * height, colour, pin.shape == "ring"
    )


def _highlight_of(highlight: Highlight) -> tuple[int, drawn.Bgr]:
    assert isinstance(highlight.region, str)
    shape, colour = resolve(highlight.region).shape, bgr(highlight.colour)
    assert shape is not None and colour
    return shape, colour


def _states(
    on: Canvas,
    frames: list[int],
    stops: list[Stop],
    opacity: Moving,
    highlights: list[Highlight],
    routes: list[Route],
    pins: list[Pin],
) -> list[drawn.State]:
    def at(value: Moving) -> Callable[[int], float]:
        return on_frames(value, on.fps, UNIT)

    shown = at(opacity)
    filled = [at(each.opacity) for each in highlights]
    ends = [(at(each.draw_from), at(each.draw_to)) for each in routes]
    pinned = [
        None if each.from_ is None else frame_at(each.from_, on.fps) for each in pins
    ]
    return [
        drawn.State(
            view_on_frame(stops, on.fps, frame),
            shown(frame),
            tuple(each(frame) for each in filled),
            tuple((first(frame), last(frame)) for first, last in ends),
            tuple(first is None or frame >= first for first in pinned),
        )
        for frame in frames
    ]


@effect(
    inputs=lambda folder: maps.version_in_use(),
    draws=True,
    examples=[
        {
            "show": ["Westmark", "Eastmark"],
            "routes": [
                {
                    "through": ["Alder, North Vale, Westmark", "Cedar, Eastmark"],
                    "bend": 0.3,
                    "line": 0.012,
                    "end": "dot",
                    "draw_to": [{"at": 0, "value": 0}, {"at": 0.5, "value": 1}],
                }
            ],
            "pins": [
                {"place": "Alder, North Vale, Westmark", "size": 0.04},
                {"place": "Cedar, Eastmark", "size": 0.04, "shape": "ring"},
            ],
        },
        {
            "views": [
                {"at": 0, "show": ["Westmark", "Eastmark"]},
                {
                    "at": 1,
                    "show": ["Alder, North Vale, Westmark"],
                    "ease": "cubic-in-out",
                },
            ],
            "water": "none",
            "highlight": [{"region": "North Vale, Westmark"}],
        },
    ],
)
def map(
    on: Canvas,
    show: Annotated[
        Shown,
        Field(
            description="Places, countries and regions that a still view fits in the "
            f"frame. {PLACE_HELP} Leave it out with views.",
        ),
    ] = [],  # noqa: B006
    views: Annotated[
        list[ViewKey] | None,
        Field(
            max_length=MOST_PLACES,
            description="[{at, show, margin, closest, ease}] to pan and zoom from "
            "one view to the next: at is in reel seconds or beats, show as above, "
            "margin and closest default to the effect's, and ease is as on keys.",
            validate_default=True,
        ),
        AfterValidator(_in_time_order),
        AfterValidator(_show_or_views),
    ] = None,
    margin: Annotated[
        Margin,
        Field(description="Room kept clear around what show fits, part of the frame."),
    ] = 0.15,
    closest: Annotated[
        Closest,
        Field(
            description="The least height of the view, in kilometres, so that one "
            "town doesn't fill the frame."
        ),
    ] = 600,
    water: Annotated[
        Paint,
        Field(description="black, white, #rrggbb, or none: clear, the shot shows."),
    ] = "#a9c6d9",
    land: Annotated[Paint, Field(description="The same as water, for land.")] = (
        "#f1ede3"
    ),
    border: Annotated[
        Paint,
        Field(description="Colour of coasts, lake shores and borders, or none."),
    ] = "#8f897c",
    border_line: Annotated[
        float,
        Field(ge=0, le=0.02, description="Width of the borders, part of the height."),
    ] = 0.001,
    region_borders: Annotated[
        bool,
        Field(description="Also the borders of states and provinces, thinner."),
    ] = False,
    highlight: Annotated[
        list[Highlight],
        Field(
            max_length=MOST_PLACES,
            description="[{region, colour, opacity}] to fill a country, state or "
            "province, named in full; opacity takes keys.",
        ),
    ] = [],  # noqa: B006
    routes: Annotated[
        list[Route],
        Field(
            max_length=MOST_PLACES,
            description="[{through, bend, colour, line, draw_from, draw_to, dash, "
            "gap, start, end, head}]: a smooth arc from each place of through to the "
            "next, not along roads. bend 0 is straight, up to 1; line is part of the "
            "height; the rest is as in the path effect.",
        ),
    ] = [],  # noqa: B006
    pins: Annotated[
        list[Pin],
        Field(
            max_length=MOST_PLACES,
            description="[{place, size, colour, shape, from}]: a dot or ring on a "
            "place; size is part of the height; from, in reel seconds or beats, is "
            "when it pops on.",
        ),
    ] = [],  # noqa: B006
    opacity: Opacity = 1,
    motion_fps: MotionFps = 0,
) -> str:
    """A map drawn over the shot from the names of places the user gave: countries, states, towns and lakes, with no streets. It fits what it is told to show, pans and zooms, highlights regions, and draws routes and pins. Needs `pmag maps fetch` once; labels are text effects placed with `pmag maps positions`."""
    if not shown_frames(on):
        return "null"
    height = on.height
    ground = drawn.Ground(
        bgr(water),
        bgr(land),
        bgr(border),
        border_line,
        region_borders,
        tuple(_highlight_of(each) for each in highlight),
    )
    scene = drawn.Scene(
        ground,
        tuple(_route_of(each, height) for each in routes),
        tuple(_pin_of(each, height) for each in pins),
    )
    stops = view_stops(show, views, margin, closest, on.width / on.height)
    states = _states(
        on,
        held_frames(on, motion_fps),
        stops,
        opacity,
        highlight,
        routes,
        pins,
    )
    made = drawn.layer(
        maps.land(), scene, states, (on.width, on.height), on.fps, on.cache
    )
    return layer_over_shot(on, made, "map")
