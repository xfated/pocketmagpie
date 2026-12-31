import re
from collections.abc import Callable
from typing import Any

from pocketmagpie.assemble import AUTOMATIC_REASON
from pocketmagpie.layer_sentences import (
    LIGHT_USE,
    MAIN_AMOUNT,
    SMALLEST_ZOOM_CHANGE,
    SOLID,
    STRONG_USE,
    UNKNOWN_COLOUR,
    colour_word,
    covers_the_picture,
    fills_the_frame,
    first_letter_upper,
    grade_words,
    inside_a_sentence,
    is_moving,
    is_on_one_part,
    peak,
    plain,
    shortened,
    speed_in_words,
)
from pocketmagpie.state import State

GRADING_EFFECTS = {"tone", "colour_map", "vignette", "glow", "grain"}
LOOK_EFFECTS = GRADING_EFFECTS | {"flicker", "halftone", "lens", "tape"}

LONGEST_CLIP_NAME = 48
LONGEST_SHORT_NAME = 18
BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
SENTENCE_END = re.compile(r"[.!?](?:\s|$)")
UNNAMED_CLIP = re.compile(r"Clip (\d+)")
# Parts of the picture's height, as pmag gives the size of words.
BIG_WORDS = 0.08
SMALL_WORDS = 0.04
SLOW_ZOOM_SECONDS = 1.5
MOST_CHANGES_IN_SHORT = 2

EFFECT_NAMES = {
    "blur": "Blur",
    "colour_map": "Colour wash",
    "echo": "Ghost trails",
    "erase": "Something taken out of the picture",
    "fade": "Fade",
    "flare": "Sun glare",
    "flat": "Colour over the picture",
    "flicker": "Old film flicker",
    "gate": "Border round the picture",
    "glitch": "Glitch",
    "glow": "Glow",
    "grain": "Tiny specks",
    "grid": "Grid lines",
    "halftone": "Newspaper dots",
    "lens": "Curved lens",
    "light_leak": "Wash of coloured light",
    "magpie": "Flying magpie",
    "map": "Map",
    "mirror": "Mirror image",
    "overlay": "Picture on top",
    "paper": "Torn paper",
    "path": "Drawn line",
    "pixelate": "Square blocks",
    "rain": "Rain",
    "rays": "Rays of light",
    "rgb_split": "Red and blue edges",
    "screen": "Camera screen",
    "shape": "Shape",
    "step": "Jumpy movement",
    "tape": "Old video tape",
    "text": "Words",
    "tone": "Light and colour",
    "trace": "Line round something",
    "vignette": "Darker edges",
    "zoom_blur": "Rushing blur",
}

TRANSITION_NAMES = {
    "burn": "Film burn to the next clip",
    "dip": "Fade through a colour",
    "dive": "Dive into the water to the next clip",
    "drops": "Raindrops open the next clip",
    "front_page": "Newspaper page to the next clip",
    "lift": "Next clip comes down from above",
    "lights": "Lights go out, then come on",
    "mix": "Blend into the next clip",
    "open_along_lines": "Opens along lines to the next clip",
    "outlines": "Glowing outlines to the next clip",
    "over": "Swoop to the next clip",
    "paper_layers": "Torn paper opens the next clip",
    "pass_light": "Light melts into the next clip",
    "planet": "Tiny planet to the next clip",
    "push": "Whip to the next clip",
    "reveal": "A shape opens the next clip",
    "silk": "Silk threads to the next clip",
    "slide": "Slide to the next clip",
    "strips": "Paper strips bring in the next clip",
    "tear": "Paper tears to the next clip",
    "through": "Fly through to the next clip",
    "tide": "Water rises to the next clip",
    "turn_over": "Turns over to the next clip",
    "wall": "Wall of pictures to the next clip",
    "zoom": "Zoom into the next clip",
}


class Short(State):
    name: str
    words: str | None = None


EFFECTS = {
    name: Short(name=short, words=words)
    for name, short, words in (
        ("blur", "Blur", "the picture goes soft"),
        ("colour_map", "Colour wash", None),
        ("echo", "Ghost trails", "moving things leave fading copies"),
        ("erase", "Taken out", "something was removed here"),
        ("fade", "Fade", None),
        ("flare", "Sun glare", "light, as if from the sun"),
        ("flat", "Plain colour", None),
        ("flicker", "Flicker", "the light jumps, like an old film"),
        ("gate", "Border", "round the picture"),
        ("glitch", "Glitch", "like a broken screen"),
        ("glow", "Glow", "soft light round bright parts"),
        ("grain", "Tiny specks", "like an old film photo"),
        ("grid", "Grid lines", "thin lines over the picture"),
        ("halftone", "Newspaper dots", "like a printed photo"),
        ("lens", "Curved lens", None),
        ("light_leak", "Coloured light", None),
        ("magpie", "Magpie", "a small black bird flies in"),
        ("map", "Map", "drawn over the video"),
        ("mirror", "Mirror", "one part repeats like a mirror"),
        ("overlay", "Picture", "on top of the video"),
        ("paper", "Torn paper", "over the video"),
        ("path", "Drawn line", "over the video"),
        ("pixelate", "Square blocks", "the picture turns blocky"),
        ("rain", "Rain", "falls over the video"),
        ("rays", "Rays of light", "stream from the bright parts"),
        ("rgb_split", "Colour edges", "edges split into red and blue"),
        ("screen", "Camera screen", "as if seen through a camera"),
        ("shape", "Shape", None),
        ("step", "Jumpy movement", "like stop motion"),
        ("tape", "Old tape", "like an old home video"),
        ("tone", "Light and colour", None),
        ("trace", "Outline", "a line round something"),
        ("vignette", "Darker edges", None),
        ("zoom_blur", "Rushing blur", "rushes and blurs for a moment"),
    )
}

TRANSITIONS = {
    "burn": "burns away in bright light",
    "dive": "dives into the water",
    "drops": "opens through raindrops",
    "front_page": "turns into a newspaper photo",
    "lift": "the next one comes down from above",
    "lights": "goes dark, the next one lights up",
    "mix": "one clip melts into the next",
    "open_along_lines": "opens along lines of light",
    "outlines": "through glowing outlines",
    "paper_layers": "opens through torn paper",
    "pass_light": "the light melts across",
    "planet": "curls into a tiny planet",
    "push": "whips away fast",
    "reveal": "the next clip takes over bit by bit",
    "silk": "stretches into long threads",
    "slide": "one clip slides over the other",
    "strips": "comes in as strips of paper",
    "tear": "tears like paper",
    "tide": "water rises over it",
    "turn_over": "turns over in space",
    "wall": "through a wall of pictures",
}
BY_WAY = {
    "over": {"up": "swoops in at the top", "down": "swoops in at the bottom"},
    "through": {"in": "flies through something", "out": "shrinks into the next clip"},
    "zoom": {"in": "rushes in", "out": "pulls back"},
}

IN_ONE_PART = {
    "blur": "soft",
    "echo": "fading copies",
    "halftone": "like print",
    "mirror": "mirrored",
    "pixelate": "blocky",
    "rgb_split": "red and blue edges",
    "tone": "other colours",
    "zoom_blur": "rushes",
}
SAY_WHERE = {*IN_ONE_PART, "colour_map", "glow", "grain", "vignette"}

TOO_WEAK = "too weak to see"
WITHOUT_A_TINT = ("black", "white", "grey")
HARDLY_CHANGED = "hardly changed"
ANOTHER_EFFECT = "changes how the picture looks"
ANOTHER_CHANGE = "with a special effect"


def readable(identifier: str) -> str:
    return first_letter_upper(" ".join(identifier.replace("_", " ").split()))


def effect_name(identifier: str) -> str:
    return EFFECT_NAMES.get(identifier) or readable(identifier)


def transition_name(identifier: str) -> str:
    return TRANSITION_NAMES.get(identifier) or readable(identifier)


def clip_name(why: str, number: int) -> str:
    said = plain(why)
    if not AUTOMATIC_REASON.fullmatch(said):
        without_brackets = " ".join(BRACKETS.sub("", said).split())
        sentence = SENTENCE_END.split(without_brackets, maxsplit=1)[0].strip()
        if sentence:
            return shortened(first_letter_upper(sentence), LONGEST_CLIP_NAME)
    return f"Clip {number}"


def effect_in_short(effect: str, settings: dict[str, Any]) -> Short:
    known = EFFECTS.get(effect)
    if known is None:
        return Short(name=_short_name(readable(effect)), words=ANOTHER_EFFECT)
    if effect in MAIN_AMOUNT and peak(settings.get(MAIN_AMOUNT[effect], 1)) == 0:
        return Short(name=known.name, words=TOO_WEAK)
    describe = BY_SETTINGS.get(effect)
    words = describe(settings) if describe else known.words
    if (
        effect in SAY_WHERE
        and is_on_one_part(effect, settings)
        and words not in (TOO_WEAK, HARDLY_CHANGED)
    ):
        words = f"{IN_ONE_PART.get(effect, words)}, in one part"
    return Short(name=known.name, words=words)


def words_in_short(settings: dict[str, Any]) -> Short:
    words = shortened(plain(settings.get("words", "")), LONGEST_SHORT_NAME - 2)
    size = settings.get("size")
    height = None if size is None else peak(size)
    how_big = ""
    if height is not None:
        how_big = (
            "big" if height >= BIG_WORDS else "small" if height <= SMALL_WORDS else ""
        )
    colour = "" if settings.get("colour_to") else _known_colour(settings.get("colour"))
    look = " ".join(filter(None, [how_big, colour, "words"]))
    return Short(
        name=f"“{words}”" if words else "Words",
        words=look if look != "words" else "words on the video",
    )


def cut_out_in_short(cut_out: str | None, is_before_words: bool) -> Short:
    name = _short_name(first_letter_upper(cut_out)) if cut_out else "Cut-out"
    where = "placed in front of the words" if is_before_words else "on top of the video"
    return Short(name=name, words=where)


def transition_in_short(transition: str, settings: dict[str, Any]) -> Short:
    if transition == "dip":
        words = f"fades through {colour_word(settings.get('colour', 'black'))}"
    elif transition in BY_WAY:
        ways = BY_WAY[transition]
        words = ways.get(settings.get("way", next(iter(ways))), ANOTHER_CHANGE)
    else:
        words = TRANSITIONS.get(transition, ANOTHER_CHANGE)
    return Short(name="Change of clip", words=words)


def zoom_in_short(zooms: list[float], seconds: float) -> Short:
    first, last = zooms[0], zooms[-1]
    goes_back = last == first
    farthest = max(zooms, key=lambda zoom: abs(zoom - first)) if goes_back else last
    if abs(farthest / first - 1) < SMALLEST_ZOOM_CHANGE:
        return Short(name="Zoom", words=HARDLY_CHANGED)
    way = "closer" if farthest > first else "further away"
    slowly = "slowly " if seconds >= SLOW_ZOOM_SECONDS else ""
    then = ", then back" if goes_back else ""
    return Short(name="Zoom", words=f"moves {slowly}{way}{then}")


def grade_in_short(
    name: str, grade: dict[str, Any], look: dict[str, Any] | None = None
) -> Short:
    return Short(name=name, words=_few_changes(grade, look) or HARDLY_CHANGED)


def clip_grade_in_short(clip: dict[str, Any]) -> Short:
    everywhere = _few_changes(clip.get("grade") or {})
    zones = clip.get("zones") or []
    where = "the whole" if any(map(covers_the_picture, zones)) else "part of the"
    return Short(
        name="This clip's colours",
        words=everywhere or f"changed in {where} picture",
    )


def clip_in_short(name: str) -> Short:
    number = UNNAMED_CLIP.fullmatch(name)
    words = f"clip number {number[1]} of the video" if number else f"“{name}”"
    return Short(name="Clip", words=words)


def speed_in_short(name: str, speed: Any) -> Short:
    if isinstance(speed, list):
        words = _changing_speed([key["value"] for key in speed])
    else:
        words = speed_in_words(speed)
    return Short(name=name, words=words)


def sound_in_short(identifier: str) -> Short:
    return Short(name="Sound", words=inside_a_sentence(readable(identifier)))


def song_in_short(start: float) -> Short:
    minutes, seconds = divmod(round(start), 60)
    if minutes == seconds == 0:
        return Short(name="Song", words="starts from its beginning")
    return Short(name="Song", words=f"starts {minutes}:{seconds:02} into the song")


def _changing_speed(speeds: list[float]) -> str:
    if min(speeds) == max(speeds):
        return speed_in_words(speeds[0])
    if speeds == sorted(speeds):
        return "speeds up"
    if speeds == sorted(speeds, reverse=True):
        return "slows down"
    return "goes faster and slower"


def _few_changes(
    grade: dict[str, Any], look: dict[str, Any] | None = None
) -> str | None:
    shown_look = look if look and look.get("strength") != 0 else None
    words = grade_words(grade, shown_look, most_changes=MOST_CHANGES_IN_SHORT)
    return inside_a_sentence(words.removesuffix(".")) if words else None


def _colour_map(settings: dict[str, Any]) -> str:
    strength = abs(peak(settings.get("strength", 0.5)))
    colours = [
        settings.get("shadows", "#0b2a3a"),
        settings.get("highlights", "#ffb070"),
    ]
    names = [
        colour_word(colour).removeprefix("dark ").removeprefix("pale ")
        for colour in colours
    ]
    if settings.get("way") == "replace":
        return f"{'only' if strength >= STRONG_USE else 'leans to'} {_both(names)}"
    tints = [name for name in names if name not in WITHOUT_A_TINT]
    if not tints:
        return HARDLY_CHANGED
    how_much = (
        "a little "
        if strength <= LIGHT_USE
        else "a lot "
        if strength >= STRONG_USE
        else ""
    )
    return f"{how_much}more {_both(tints)}"


def _both(names: list[str]) -> str:
    return " and ".join(dict.fromkeys(names))


def _fade(settings: dict[str, Any]) -> str:
    colour = colour_word(settings.get("colour", "black"))
    amount = peak(settings.get("amount", 1))
    if amount == 0:
        return TOO_WEAK
    partly = "partly " if amount < 1 else ""
    return f"{partly}{'out of' if settings.get('way') == 'in' else 'to'} {colour}"


def _flat(settings: dict[str, Any]) -> str:
    where = "over the picture"
    if not fills_the_frame(settings):
        where = "over part of the picture"
    opacity = peak(settings.get("opacity", 1))
    if opacity == 0:
        return TOO_WEAK
    see_through = "" if opacity > SOLID else "see-through "
    return f"{see_through}{colour_word(settings.get('colour', 'black'))} {where}"


def _lens(settings: dict[str, Any]) -> str:
    if peak(settings.get("bulge", 0)):
        return "bent, as if through round glass"
    if peak(settings.get("swirl", 0)):
        return "twisted round one point"
    if peak(settings.get("ripple", 0)):
        return "waves, as on water"
    return "red and blue at the edges" if peak(settings.get("fringe", 0)) else TOO_WEAK


def _light_leak(settings: dict[str, Any]) -> str:
    return f"soft {colour_word(settings.get('colour', '#ff9040'))} light"


def _shape(settings: dict[str, Any]) -> str:
    shape = "round shape" if settings.get("shape") == "ellipse" else "box"
    return f"a {shape} over the video"


def _tone(settings: dict[str, Any]) -> str:
    controls = {
        name: settings.get(name, 0) for name in ("exposure", "saturation", "contrast")
    }
    if any(is_moving(control) for control in controls.values()):
        return "changes as it plays"
    return _few_changes(controls) or HARDLY_CHANGED


def _vignette(settings: dict[str, Any]) -> str:
    colour = colour_word(settings.get("colour", "black"))
    if colour == "black":
        return "the corners fade to dark"
    return f"the corners fade to {colour}"


BY_SETTINGS: dict[str, Callable[[dict[str, Any]], str]] = {
    "colour_map": _colour_map,
    "fade": _fade,
    "flat": _flat,
    "lens": _lens,
    "light_leak": _light_leak,
    "shape": _shape,
    "tone": _tone,
    "vignette": _vignette,
}


def _known_colour(colour: Any) -> str:
    name = colour_word(colour) if colour else UNKNOWN_COLOUR
    return "" if name == UNKNOWN_COLOUR else name


def _short_name(name: str) -> str:
    return shortened(name, LONGEST_SHORT_NAME)
