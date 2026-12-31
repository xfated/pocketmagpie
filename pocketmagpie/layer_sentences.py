import colorsys
import re
import unicodedata
from collections.abc import Callable, Iterable
from itertools import groupby, pairwise
from typing import Any, NamedTuple

from pocketmagpie.effects.colour_map import USUAL_HIGHLIGHTS, USUAL_SHADOWS
from pocketmagpie.effects.light_leak import USUAL_COLOUR as USUAL_LIGHT_LEAK

EXPOSURE_TIMES_THE_RANGE_OF_THE_REST = 2
SMALLEST_CHANGE = 0.03
SMALLEST_ZOOM_CHANGE = 0.005
MOST_NAMED_SPEEDS = 3
SLIGHT_CHANGE = 0.15
MUCH_CHANGE = 0.5
MOST_NAMED_ZONES = 2
MOST_NAMED_CHANGES = 3
LONGEST_ZONE_NAME = 30
BLACK_AND_WHITE_BELOW = -0.95
LIGHT_USE = 0.25
STRONG_USE = 0.75
UNKNOWN_COLOUR = "a colour"
SOLID = 0.95
SENTENCE_END = re.compile(r"(?<![MSD]t\.)(?<![MD]r\.)(?<!Mrs\.)(?<!Ms\.)(?<=[.!?])\s")
HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
HUES = (
    (0.04, "red"),
    (0.11, "orange"),
    (0.18, "yellow"),
    (0.44, "green"),
    (0.54, "teal"),
    (0.69, "blue"),
    (0.8, "purple"),
    (0.94, "pink"),
    (1.0, "red"),
)

BECOMES = {
    "exposure": ("brighter", "darker"),
    "warmth": ("warmer", "cooler"),
    "tint": ("pinker", "greener"),
}
GETS = {
    "saturation": ("stronger colours", "paler colours"),
    "contrast": ("more contrast", "less contrast"),
    "highlights": (
        "more light in the bright parts",
        "less glare in the bright parts",
    ),
    "shadows": ("lighter shadows", "darker shadows"),
    "clarity": ("clearer details", "softer details"),
    "bloom": (
        "more glow round the bright parts",
        "less glow round the bright parts",
    ),
}
PMAG_LOOKS = {"warm_film": "a warm film look", "muted_film": "a muted film look"}

NOTHING_TO_SEE = "Turned down so far that you can't see it."
HARDLY_SHOWS = "The colours were changed so little that it hardly shows."

EFFECT_SENTENCES = {
    "blur": "The picture goes out of focus.",
    "echo": "Moving things leave fading copies of themselves behind.",
    "erase": "Something was taken out, and the background was filled in.",
    "flare": "A flare of light, as if the sun hits the lens.",
    "flicker": "The brightness flickers, like an old film.",
    "gate": "A border covers the edges of the picture.",
    "glitch": "Strips of the picture jump, like a broken screen.",
    "glow": "Bright parts shine and spread soft light around them.",
    "grain": "Fine moving specks, like real film.",
    "grid": "Thin lines divide the picture into boxes.",
    "halftone": "The picture is made of dots, like a newspaper photo.",
    "magpie": "A small black bird flies in.",
    "map": "A map is drawn over the video.",
    "mirror": "One part of the picture is mirrored over the rest.",
    "overlay": "A picture lies on top of the video.",
    "paper": "A sheet of torn paper lies over the video.",
    "path": "A line is drawn over the video.",
    "pixelate": "The picture turns into big square blocks.",
    "rain": "Rain falls over the video.",
    "rays": "Rays of light stream out of the bright parts.",
    "rgb_split": "Edges split into red and blue.",
    "screen": "It looks like the screen of a camera that is filming.",
    "step": "Movement looks jumpy, like stop motion.",
    "tape": "Wobbly lines and smeared colours, like an old home video.",
    "trace": "A line follows the outline of something in the picture.",
    "zoom_blur": "The picture rushes outwards and blurs for a moment.",
}
DRAWN_OVER_THE_VIDEO = {
    "flare",
    "gate",
    "grid",
    "magpie",
    "map",
    "overlay",
    "paper",
    "path",
    "screen",
    "shape",
    "trace",
}
MAIN_AMOUNT = {
    "colour_map": "strength",
    "echo": "strength",
    "flare": "strength",
    "glow": "strength",
    "grain": "amount",
    "halftone": "strength",
    "light_leak": "strength",
    "rays": "strength",
    "vignette": "amount",
    "zoom_blur": "strength",
}

TRANSITION_SENTENCES = {
    "burn": "The picture burns away in bright light, and the next clip appears.",
    "dive": "The camera dips into the water and comes out in the next clip.",
    "drops": "Raindrops land on the picture and open the next clip.",
    "front_page": "The picture becomes a newspaper photo, and another photo becomes "
    "the next clip.",
    "lift": "The picture sinks, and the next clip comes down over it from the top, "
    "behind a soft edge.",
    "lights": "The picture grows dark, the bright parts last, and the next clip "
    "lights up out of the dark.",
    "mix": "One clip slowly melts into the next.",
    "open_along_lines": "Light runs along lines in the picture, which then opens onto "
    "the next clip.",
    "outlines": "The picture goes dark except for its glowing outlines, which become "
    "the next clip.",
    "paper_layers": "Sheets of torn paper pile up, then open onto the next clip.",
    "pass_light": "The light and colours of one clip melt into the next.",
    "planet": "The picture curls up into a tiny planet and unrolls as the next clip.",
    "push": "The picture whips away and the next clip rushes in.",
    "reveal": "The next clip takes over the picture bit by bit.",
    "silk": "The picture is pulled into long threads, which become the next clip.",
    "slide": "One clip slides over the other.",
    "strips": "The next clip comes in as strips of torn paper.",
    "tear": "The picture tears like paper, with the next clip under it.",
    "tide": "Water rises, and the next clip is under it.",
    "turn_over": "The picture turns over in space, and the next clip is behind it.",
    "wall": "The picture becomes one of many on a wall, which turns into the next "
    "clip.",
}

SENTENCES_BY_WAY = {
    "over": {
        "up": "The picture swoops in towards its top, and the next clip settles back "
        "into place.",
        "down": "The picture swoops in towards its bottom, and the next clip settles "
        "back into place.",
    },
    "through": {
        "in": "The camera flies through something in the picture into the next clip.",
        "out": "The clip shrinks into something in the next clip.",
    },
    "zoom": {
        "in": "The camera rushes in, and comes out in the next clip.",
        "out": "The camera pulls back, and the next clip grows until it fills the "
        "picture.",
    },
}


def plain(text: Any) -> str:
    if not isinstance(text, str):
        raise TypeError("not text")
    spaced = " ".join(text.split())
    return "".join(
        letter for letter in spaced if unicodedata.category(letter) not in ("Cc", "Cs")
    )


def first_letter_upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def first_sentence(text: str) -> str:
    return SENTENCE_END.split(text, maxsplit=1)[0].rstrip(".!?")


def inside_a_sentence(words: str) -> str:
    return words[:1].lower() + words[1:]


def shortened(text: str, longest: int) -> str:
    return text if len(text) <= longest else text[: longest - 1].rstrip() + "…"


def grade_words(
    grade: dict[str, Any],
    look: dict[str, Any] | None = None,
    most_changes: int = MOST_NAMED_CHANGES,
) -> str | None:
    is_grey = peak(grade.get("saturation", 0)) <= BLACK_AND_WHITE_BELOW
    changed = _biggest({**grade, "saturation": 0} if is_grey else grade, most_changes)
    becomes, gets = _changes(changed, BECOMES), _changes(changed, GETS)
    if is_grey:
        becomes.insert(0, "black and white")
    if look and look["preset"] and look.get("strength") != 0:
        gets.insert(0, PMAG_LOOKS.get(look["preset"], "a ready-made colour look"))
    if not becomes and not gets:
        return None
    if not becomes:
        return _sentence(_joined(gets))
    return _sentence(", with ".join(filter(None, [_joined(becomes), _joined(gets)])))


def whole_grade_words(grade: dict[str, Any], look: dict[str, Any]) -> str:
    return grade_words(grade, look) or HARDLY_SHOWS


def clip_grade_words(clip: dict[str, Any]) -> str | None:
    zones = [
        words for zone in clip.get("zones") or [] if (words := _zone_words(zone, clip))
    ]
    sentences = [grade_words(clip.get("grade") or {}), *zones[:MOST_NAMED_ZONES]]
    return " ".join(filter(None, sentences)) or None


def covers_the_picture(zone: dict[str, Any]) -> bool:
    return not any(zone.get(mask) for mask in ("key", "shape", "object"))


def _zone_words(zone: dict[str, Any], clip: dict[str, Any]) -> str | None:
    amounts = _amounts_as_shown(zone.get("amount", 1), clip)
    texture = {name: zone.get(name, 0) for name in ("clarity", "bloom")}
    changes = {**(zone.get("grade") or {}), **texture}
    words = grade_words({name: value * max(amounts) for name, value in changes.items()})
    if words is None:
        return None
    when = _when_it_is_on(amounts)
    if covers_the_picture(zone):
        return f"{when}: {inside_a_sentence(words)}" if when else words
    name = shortened(plain(zone.get("name") or ""), LONGEST_ZONE_NAME)
    where = f"“{name}”" if name else "one part of the picture"
    place = (
        f"Everywhere except in {where}" if zone.get("invert") else f"In {where} only"
    )
    said = ", ".join(filter(None, [place, inside_a_sentence(when)]))
    return f"{said}: {inside_a_sentence(words)}"


def _amounts_as_shown(amount: Any, clip: dict[str, Any]) -> list[float]:
    if not isinstance(amount, list):
        return [amount]
    start, end = clip["in"], clip["in"] if clip.get("freeze") else clip["out"]
    inside = [key["value"] for key in amount if start < key["at"] < end]
    shown = [_amount_at(amount, start), *inside, _amount_at(amount, end)]
    return shown[::-1] if clip.get("reverse") else shown


def _amount_at(keys: list[dict[str, float]], second: float) -> float:
    for before, after in pairwise(keys):
        if before["at"] <= second < after["at"]:
            passed = (second - before["at"]) / (after["at"] - before["at"])
            return before["value"] + passed * (after["value"] - before["value"])
    return keys[0]["value"] if second < keys[0]["at"] else keys[-1]["value"]


def _when_it_is_on(amounts: list[float]) -> str:
    if min(amounts) == max(amounts):
        return ""
    if amounts == sorted(amounts):
        return "Later on"
    return "At first" if amounts == sorted(amounts, reverse=True) else "At times"


def effect_words(effect: str, settings: dict[str, Any]) -> str | None:
    describe = SENTENCES_BY_SETTINGS.get(effect)
    sentence = describe(settings) if describe else EFFECT_SENTENCES.get(effect)
    if sentence is None:
        return None
    if effect in MAIN_AMOUNT:
        amount = settings.get(MAIN_AMOUNT[effect])
        if amount is not None and peak(amount) == 0:
            return NOTHING_TO_SEE
        sentence += _strength_words(amount)
    if (
        has_a_mask(settings)
        and effect not in DRAWN_OVER_THE_VIDEO
        and effect != "erase"
    ):
        sentence += " Only on part of the picture."
    return sentence


def has_a_mask(settings: dict[str, Any]) -> bool:
    return bool(settings.get("object") or settings.get("mask"))


def is_on_one_part(effect: str, settings: dict[str, Any]) -> bool:
    return has_a_mask(settings) or (effect == "tone" and not fills_the_frame(settings))


def transition_words(transition: str, then: dict[str, Any]) -> str | None:
    settings = then.get("settings") or {}
    if transition == "dip":
        colour = colour_word(settings.get("colour", "black"))
        return f"The picture fades to {colour}, then the next clip fades in."
    if transition in SENTENCES_BY_WAY:
        ways = SENTENCES_BY_WAY[transition]
        return ways[settings.get("way", next(iter(ways)))]
    return TRANSITION_SENTENCES.get(transition)


def speed_words(speed: Any) -> str:
    if not isinstance(speed, list):
        return f"Plays at {speed_in_words(speed)}."
    speeds = [
        name for name, _ in groupby(speed_in_words(key["value"]) for key in speed)
    ]
    if len(speeds) > MOST_NAMED_SPEEDS:
        values = [key["value"] for key in speed]
        slowest, fastest = speed_in_words(min(values)), speed_in_words(max(values))
        return f"The speed goes up and down between {slowest} and {fastest}."
    return f"Starts at {', then '.join(speeds)}."


def speed_in_words(speed: float) -> str:
    if abs(speed - 1) < 0.02:
        return "normal speed"
    if 0.45 <= speed <= 0.55:
        return "half speed"
    if 0.85 <= speed <= 1.15:
        return f"just {'over' if speed > 1 else 'under'} normal speed"
    if speed < 1:
        return f"{_percent(speed)} of normal speed"
    return f"{speed:.1f}".removesuffix(".0") + " times normal speed"


class ZoomChange(NamedTuple):
    share: float
    goes_back: bool


def farthest_zoom(zooms: list[float]) -> float:
    first, last = zooms[0], zooms[-1]
    if last != first:
        return last
    return max(zooms, key=lambda zoom: abs(zoom - first))


def zoom_change(zooms: list[float]) -> ZoomChange | None:
    first, last = zooms[0], zooms[-1]
    share = farthest_zoom(zooms) / first - 1
    if abs(share) < SMALLEST_ZOOM_CHANGE:
        return None
    return ZoomChange(share, goes_back=last == first)


def zoom_words(zooms: list[float]) -> str | None:
    change = zoom_change(zooms)
    if change is None:
        return None
    way, size = ("closer", "bigger") if change.share > 0 else ("back", "smaller")
    then = ", then returns" if change.goes_back else ""
    return (
        f"The picture moves {way}, until things look {_percent(abs(change.share))} "
        f"{size}{then}."
    )


def colour_word(colour: Any) -> str:
    if isinstance(colour, list):
        colour = colour[0]["value"]
    if not HEX_COLOUR.fullmatch(colour):
        return colour if colour in ("black", "white") else UNKNOWN_COLOUR
    red, green, blue = (int(colour[at : at + 2], 16) / 255 for at in (1, 3, 5))
    hue, light, saturation = colorsys.rgb_to_hls(red, green, blue)
    if light < 0.08:
        return "black"
    if light > 0.94:
        return "white"
    if saturation < 0.12:
        return "grey"
    name = next(name for end, name in HUES if hue <= end)
    if light < 0.3:
        return "brown" if name == "orange" else f"dark {name}"
    return f"pale {name}" if light > 0.75 else name


def peak(setting: Any) -> float:
    if isinstance(setting, list):
        return float(max((key["value"] for key in setting), key=abs))
    return float(setting)


def is_moving(setting: Any) -> bool:
    return isinstance(setting, list) and len({key["value"] for key in setting}) > 1


def fills_the_frame(settings: dict[str, Any]) -> bool:
    return all(peak(settings.get(side, 1)) >= 1 for side in ("width", "height"))


def tone_controls(settings: dict[str, Any]) -> dict[str, Any]:
    return {
        name: settings.get(name, 0) for name in ("exposure", "saturation", "contrast")
    }


def _tone_words(settings: dict[str, Any]) -> str:
    controls = tone_controls(settings)
    words = grade_words(controls)
    if words is None:
        return HARDLY_SHOWS
    if any(is_moving(control) for control in controls.values()):
        words += " It changes as the video plays."
    if fills_the_frame(settings):
        return words
    return f"In one part of the picture only: {inside_a_sentence(words)}"


def _colour_map_words(settings: dict[str, Any]) -> str:
    dark = colour_word(settings.get("shadows", USUAL_SHADOWS))
    bright = colour_word(settings.get("highlights", USUAL_HIGHLIGHTS))
    if settings.get("way") == "replace":
        return f"Dark parts turn {dark} and bright parts turn {bright}."
    return f"Dark parts lean towards {dark} and bright parts towards {bright}."


def _flat_words(settings: dict[str, Any]) -> str:
    opacity = peak(settings.get("opacity", 1))
    if opacity == 0:
        return NOTHING_TO_SEE
    colour = first_letter_upper(colour_word(settings.get("colour", "black")))
    if not fills_the_frame(settings):
        return f"{colour} covers part of the picture."
    solid = opacity > SOLID
    return (
        f"{colour} covers the picture{'' if solid else ', but you can see through it'}."
    )


def _fade_words(settings: dict[str, Any]) -> str:
    amount = peak(settings.get("amount", 1))
    if amount == 0:
        return NOTHING_TO_SEE
    colour = colour_word(settings.get("colour", "black"))
    appears = settings.get("way") == "in"
    if amount < 1:
        starts = "starts" if appears else "ends"
        return f"The picture {starts} partly covered in {colour}."
    return f"The picture {'appears out of' if appears else 'fades to'} {colour}."


def _light_leak_words(settings: dict[str, Any]) -> str:
    colour = colour_word(settings.get("colour", USUAL_LIGHT_LEAK))
    return f"Soft {colour} light washes over the picture."


def _vignette_words(settings: dict[str, Any]) -> str:
    colour = colour_word(settings.get("colour", "black"))
    edges = "are darker" if colour == "black" else f"fade to {colour}"
    return f"The edges {edges}, so one part stands out."


def _lens_words(settings: dict[str, Any]) -> str:
    if peak(settings.get("bulge", 0)):
        return "The picture bends, as if through a round lens."
    if peak(settings.get("swirl", 0)):
        return "The picture twists round one point."
    if peak(settings.get("ripple", 0)):
        return "Waves run over the picture, as on water."
    if peak(settings.get("fringe", 0)):
        return "Red and blue drift apart towards the edges."
    return NOTHING_TO_SEE


def _shape_words(settings: dict[str, Any]) -> str:
    shape = "A round shape" if settings.get("shape") == "ellipse" else "A box"
    return f"{shape} is drawn over the video."


SENTENCES_BY_SETTINGS: dict[str, Callable[[dict[str, Any]], str]] = {
    "colour_map": _colour_map_words,
    "fade": _fade_words,
    "flat": _flat_words,
    "lens": _lens_words,
    "light_leak": _light_leak_words,
    "shape": _shape_words,
    "tone": _tone_words,
    "vignette": _vignette_words,
}


def _biggest(grade: dict[str, Any], most: int) -> dict[str, Any]:
    sizes = {
        name: _size_of_change(name, grade.get(name, 0)) for name in (*BECOMES, *GETS)
    }
    kept = sorted(sizes, key=sizes.__getitem__, reverse=True)[:most]
    return {name: grade.get(name, 0) for name in kept}


def _size_of_change(name: str, value: Any) -> float:
    reach = EXPOSURE_TIMES_THE_RANGE_OF_THE_REST if name == "exposure" else 1
    return abs(peak(value)) / reach


def _changes(grade: dict[str, Any], words: dict[str, tuple[str, str]]) -> list[str]:
    changed = []
    for name, (more, less) in words.items():
        value = peak(grade.get(name, 0))
        size = _size_of_change(name, value)
        if size < SMALLEST_CHANGE:
            continue
        how_much = (
            "slightly "
            if size < SLIGHT_CHANGE
            else "much "
            if size >= MUCH_CHANGE
            else ""
        )
        changed.append(f"{how_much}{more if value > 0 else less}")
    return changed


def _strength_words(amount: Any) -> str:
    if amount is None:
        return ""
    strongest = abs(peak(amount))
    if strongest <= LIGHT_USE:
        return " Just a touch."
    return " Quite strong." if strongest >= STRONG_USE else ""


def _joined(parts: Iterable[str]) -> str:
    *others, last = [*parts] or [""]
    return f"{', '.join(others)} and {last}" if others else last


def _sentence(words: str) -> str:
    return f"{first_letter_upper(words)}."


def _percent(share: float) -> str:
    return f"{round(share * 100)}%"
