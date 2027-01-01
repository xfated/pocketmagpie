import re
from typing import NamedTuple

from pydantic import Field

from pocketmagpie.moments import RefusedClip, checked_tags, saved_moments
from pocketmagpie.notes import clip_file, saved_notes
from pocketmagpie.proxies import kept_clips, left_out_problem
from pocketmagpie.scan import File
from pocketmagpie.state import Folder, Seconds, State, UserError, locked
from pocketmagpie.watch import (
    ClipNotes,
    ClipResult,
    failed_clips,
    merged_spans,
    saved_parts,
)

ANYONE = r"people|persons?|man|men|woman|women|someone|somebody|everyone|everybody"
PERSON = (
    rf"{ANYONE}|child|children|kids?|boys?|girls?|adults?|bab(?:y|ies)|toddlers?"
    r"|(?:couples?|family|families|crowds?|groups?)(?! of)|passengers"
    r"|mums?|moms?|dads?|mothers?|fathers?|parents?|grandmas?|grandpas?"
    r"|sons?|daughters?|brothers?|sisters?"
    r"|guests?|friends?|lady|ladies|guy|bride|groom|visitors?|tourists?"
    r"|performers?|hikers?|cyclists?|swimmers?|dancers?"
)
PRONOUNS = r"he|she|we|i"

ACTIONS = {
    "walking": r"walk(?:s|ing|ed)?|strol(?:ls?|led|ling)|hik(?:e|es|ing|ed)"
    r"|wander(?:s|ing|ed)?",
    "running": r"(?:run|runs|running|ran|jog(?:s|ging|ged)?|sprint(?:s|ing|ed)?)"
    r"(?! (?:water|river|stream))",
    "swimming": r"(?:swim(?:s|ming)?|swam)(?![ -](?:pool|trunks|costume))",
    "dancing": r"danc(?:e|es|ing|ed)",
    "eating": r"eat(?:s|ing)?|ate|biting|bites? into|tast(?:es|ing|ed)|din(?:es|ing|ed)"
    r"(?![ -](?:room|table))",
    "cycling": r"cycling|biking|cycled|pedal(?:s|ing|ling|ed|led)?"
    r"|(?:rides?|riding|rode) (?:a |the |his |her |their )?(?:bikes?|bicycles?)",
    "laughing": r"laugh(?:s|ing|ed)?|giggl(?:e|es|ing|ed)",
    "singing": r"sing(?:s|ing)?|sang",
    "climbing": r"climb(?:s|ing|ed)?",
    "jumping": r"jump(?:s|ing|ed)?|leap(?:s|ing|ed|t)?",
    "hugging": r"hug(?:s|ging|ged)?|embrac(?:e|es|ing|ed)",
    "clapping": r"clap(?:s|ping|ped)?|applaud(?:s|ing|ed)?",
    "skiing": r"ski(?:s|ing|ed)",
    "surfing": r"surf(?:s|ing|ed)",
}
DOING_WITHOUT_A_VERB = {
    "walking": r"hikers?",
    "cycling": r"cyclists?",
    "swimming": r"swimmers?",
    "dancing": r"dancers?",
}
ANIMALS = {
    "kangaroo": r"kangaroos?|wallab(?:y|ies)|joeys?",
    "bird": r"birds?(?!['’]s?[ -]eye)|ducks?(?! (?:under|down|behind))|ducklings?|gulls?|seagulls?|parrots?|geese|goose|swans?"
    r"|pigeons?|chickens?|hens?|roosters?|eagles?|owls?|peacocks?|pelicans?"
    r"|herons?|flamingos?|cockatoos?|ibis|emus?",
    "dog": r"(?<!hot )dogs?|pupp(?:y|ies)",
    "cat": r"cats?|kittens?",
    "horse": r"horses?|pony|ponies|foals?",
    "cow": r"cows?|cattle|calf|calves",
    "sheep": r"sheep|lambs?",
    "goat": r"goats?",
    "pig": r"pigs?|piglets?",
    "deer": r"deer|reindeer|fawns?",
    "whale": r"whales?",
    "dolphin": r"dolphins?",
    "seal": r"seals?|sea lions?",
    "giraffe": r"giraffes?",
    "zebra": r"zebras?(?! crossing)",
    "lion": r"(?<!sea )lions?",
    "tiger": r"tigers?",
    "fish": r"fish|fishes",
    "rabbit": r"rabbits?|bunn(?:y|ies)",
    "monkey": r"monkeys?|apes?",
    "elephant": r"elephants?",
    "turtle": r"turtles?|tortoises?",
    "penguin": r"penguins?",
    "koala": r"koalas?",
    "bear": r"(?<!teddy )bears?|pandas?",
    "squirrel": r"squirrels?",
    "lizard": r"lizards?",
    "crocodile": r"crocodiles?|alligators?",
    "butterfly": r"butterfl(?:y|ies)",
}
THINGS = {
    "car": r"(?<!cable[ -])(?<!train )(?<!railway )(?<!tram )cars?|taxis?|jeeps?|vans?|suvs?",
    "bus": r"bus|buses|coaches",
    "train": r"trains?|railways?|railroads?|locomotives?",
    "tram": r"trams?|streetcars?|trolleys?",
    "bike": r"bikes?|bicycles?",
    "motorcycle": r"motorcycles?|motorbikes?|scooters?",
    "plane": r"airplanes?|aeroplanes?|aircraft|planes?",
    "helicopter": r"helicopters?",
    "boat": r"boats?|ferry|ferries|ships?|yachts?|sailboats?|speedboats?",
    "kayak": r"kayak\w*|canoe\w*",
    "cable car": r"cable[ -]cars?|cableways?|gondolas?",
    "balloon": r"balloons?",
    "waterfall": r"waterfalls?",
    "rainbow": r"rainbows?",
    "fireworks": r"fireworks?",
    "sparkler": r"sparklers?",
    "campfire": r"campfires?|bonfires?",
    "cake": r"cakes?|cupcakes?",
    "candle": r"candles?",
    "present": r"presents(?! (?:an?|the|her|his)\b)|gifts?|wrapped box(?:es)?",
    "toast": r"toasts?|(?:raise|clink)(?:s|d|ing)? (?:a |their )?glass(?:es)?",
    "drinks": r"drinks?|wine|champagne|beers?|cocktails?",
    "christmas tree": r"christmas trees?",
    "confetti": r"confetti",
    "lantern": r"lanterns?",
    "flower": r"flowers?|bouquets?|blossoms?",
    "fountain": r"fountains?",
    "statue": r"statues?|sculptures?",
    "tent": r"tents?|marquees?",
    "kite": r"kites?",
}
SUBJECTS = THINGS | ANIMALS | ACTIONS
SETTINGS = {
    "trail": r"(?<!light )(?<!vapor )(?<!vapour )(?<!smoke )trails?(?! of)|paths?|pathways?|footpaths?|boardwalks?",
    "road": r"roads?|streets?|highways?|motorways?",
    "bridge": r"bridges?|footbridges?",
    "river": r"rivers?|riverbanks?|streams?(?! (?:of|through|in))|creeks?",
    "lake": r"lakes?|ponds?|lagoons?",
    "sea": r"seas?(?![ -]lions?| of)|oceans?",
    "beach": r"beach|beaches|shores?|shorelines?|seashore",
    "pool": r"swimming pools?|poolside",
    "mountain": r"mountains?(?! bik)|mountainsides?|peaks?|hills?|hillsides?",
    "cliff": r"cliffs?|clifftops?",
    "canyon": r"canyons?|gorges?|ravines?",
    "valley": r"valleys?",
    "forest": r"forests?|woods|woodlands?|rainforests?|jungles?",
    "cave": r"caves?|caverns?",
    "field": r"fields?(?! of view)|meadows?|pastures?",
    "snow": r"snow(?:s|y|ing|fall|flakes?|man|men)?",
    "ice": r"ice(?![ -]cream)|icy|glaciers?|icicles?",
    "fog": r"fog|foggy|mist|misty",
    "rain": r"rain(?:s|y|ing|drops?|fall)?",
    "sunset": r"sunsets?",
    "sunrise": r"sunrises?",
    "night": r"night|nights|nighttime|night-time",
    "city": r"city|cities|cityscapes?|skyscrapers?|downtown",
    "building": r"buildings?|houses?|towers?|church(?:es)?|castles?|temples?",
    "garden": r"gardens?",
    "park": r"(?<!car )parks?|playgrounds?",
    "market": r"markets?|market stalls?",
    "stage": r"stages?",
    "food": r"(?<!for )food|meals?|snacks?|pizza|barbecue|buffet|dishes",
}
BROAD = {
    "animal": r"animals?|wildlife",
    "people": PERSON,
}
VOCABULARY = SUBJECTS | SETTINGS | BROAD
RANKS = (SUBJECTS, SETTINGS, BROAD)

SOUND_TAGS = {
    "a train": "train",
    "cars or road traffic": "car",
    "a boat": "boat",
    "birds": "bird",
    "other animals": "animal",
    "people walking": "walking",
    "people laughing": "laughing",
    "people singing": "singing",
    "fireworks": "fireworks",
}
# On one real project of 169 clips, the video model said "a plane" from cliffs and
# balloons, "a boat" from kayaks and riverbanks, and "a car or bus" beside an animal pen.
CAMERA_TAGS = {"a train": "train"}


def _whole_words(words: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{words})\b", re.IGNORECASE)


_WORDS = {tag: _whole_words(words) for tag, words in VOCABULARY.items()}
_ALONE = {tag: _whole_words(words) for tag, words in DOING_WITHOUT_A_VERB.items()}
_SPELLINGS = (
    _WORDS
    | {"people": _whole_words(ANYONE)}
    | {
        tag: _whole_words(f"{ACTIONS[tag]}|{words}")
        for tag, words in DOING_WITHOUT_A_VERB.items()
    }
)
_SOMEONE = _whole_words(f"{PERSON}|{PRONOUNS}")
_AN_ANIMAL = _whole_words("|".join([BROAD["animal"], *ANIMALS.values()]))
_NEGATED = re.compile(
    r"\b(?:no|not|without|never|cannot|\w+n['’]t)\b(?:(?!\bbut\b)[^.,;!?])*",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)(?!\s+they\b)", re.IGNORECASE)
_CAMERA_MOVES_FORWARD = _whole_words(r"camera\b.*\bmov(?:es|ing)(?: \w+){0,2} forward")


class Span(State):
    start: Seconds
    end: Seconds


class Tag(State):
    tag: str
    spans: list[Span] = Field(default_factory=list, exclude_if=lambda spans: not spans)


class TaggedClip(State):
    clip: str
    tags: list[Tag]


class TagGroup(State):
    tag: str
    clips: list[str]


class Changes(State):
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)


class OwnTags(State):
    clips: dict[str, Changes] = Field(default_factory=dict)


class Source(NamedTuple):
    span: Span | None
    texts: list[str]
    listed: list[str]
    own_words: bool = False


class Footage(NamedTuple):
    files: list[File]
    sources: dict[str, list[Source]]
    own: OwnTags


def canonical(word: str) -> str:
    word = word.strip().lower()
    return next(
        (tag for tag, words in _SPELLINGS.items() if words.fullmatch(word)), word
    )


def _sentences(text: str) -> list[str]:
    return _SENTENCE_END.split(_NEGATED.sub(" ", text))


def _done_by_a_person(before: str, own_words: bool) -> bool:
    someone = [found.end() for found in _SOMEONE.finditer(before)]
    animals = [found.end() for found in _AN_ANIMAL.finditer(before)]
    if not someone:
        return own_words and not animals
    return max(someone) > max(animals, default=0)


def _said(tag: str, sentence: str, own_words: bool = False) -> bool:
    found = _WORDS[tag].finditer(sentence)
    if tag not in ACTIONS:
        return any(found)
    if tag in _ALONE and _ALONE[tag].search(sentence):
        return True
    return any(_done_by_a_person(sentence[: at.start()], own_words) for at in found)


def _tags_of(source: Source) -> list[str]:
    sentences = [each for text in source.texts for each in _sentences(text)]
    said = [
        tag
        for tag in VOCABULARY
        if any(_said(tag, each, source.own_words) for each in sentences)
    ]
    return list(dict.fromkeys([*source.listed, *said]))


def _mentions(source: Source, word: str) -> bool:
    pattern = _whole_words(rf"{re.escape(word.removesuffix('s'))}s?")
    return any(
        pattern.search(sentence)
        for text in source.texts
        for sentence in _sentences(text)
    )


def _moves_along_a_trail(sentence: str) -> bool:
    return bool(_CAMERA_MOVES_FORWARD.search(sentence)) and _said("trail", sentence)


def _closed_answers(notes: ClipNotes, texts: list[str]) -> list[str]:
    sounds = notes.sound_sources if isinstance(notes.sound_sources, list) else []
    found = [SOUND_TAGS[sound] for sound in sounds if sound in SOUND_TAGS]
    camera = str(notes.camera_in)
    if camera in CAMERA_TAGS:
        found.append(CAMERA_TAGS[camera])
    if camera == "on foot" and any(map(_moves_along_a_trail, texts)):
        found.append("walking")
    return found


def _part_source(part: ClipResult) -> Source | None:
    notes = part.notes
    if not isinstance(notes, ClipNotes):
        return None
    texts = [
        notes.action_arc,
        *(event.what for event in notes.events if event.sure and event.what),
        *(shape.what for shape in notes.shapes),
    ]
    sentences = [each for text in texts for each in _sentences(text)]
    span = Span(start=part.start, end=part.end)
    return Source(span, texts, _closed_answers(notes, sentences))


def _sources(folder: Folder, files: list[File]) -> dict[str, list[Source]]:
    parts = saved_parts(folder, files)
    notes = saved_notes(folder)
    found: dict[str, list[Source]] = {}
    for file in files:
        assert file.clip
        sources = [_part_source(part) for part in parts.get(file.clip, [])]
        found[file.id] = [source for source in sources if source]
        if note := notes.get(file.id):
            described = Source(None, [note.text], [], own_words=True)
            if note.actor != "claude" and _tags_of(described):
                found[file.id] = []
            found[file.id].append(described)
    for moment in saved_moments(folder):
        if moment.file in found:
            span = Span(start=moment.start, end=moment.end)
            listed = [canonical(tag) for tag in moment.tags]
            found[moment.file].append(
                Source(span, [moment.text], listed, own_words=True)
            )
    return found


def _own_tags(folder: Folder) -> OwnTags:
    path = folder.analysis / "tags.json"
    return OwnTags.load(path) if path.exists() else OwnTags()


def _footage(folder: Folder) -> Footage:
    files = kept_clips(folder)
    return Footage(files, _sources(folder, files), _own_tags(folder))


def _merged(spans: list[Span]) -> list[Span]:
    merged = merged_spans((span.start, span.end) for span in spans)
    return [Span(start=start, end=end) for start, end in merged]


def _spans_by_tag(sources: list[Source], changes: Changes) -> dict[str, list[Span]]:
    found: dict[str, list[Span]] = {tag: [] for tag in changes.added}
    for source in sources:
        for tag in _tags_of(source):
            found.setdefault(tag, []).extend([source.span] if source.span else [])
    for tag in changes.removed:
        found.pop(tag, None)
    animals = [tag for tag in found if tag in ANIMALS]
    if animals and "animal" not in changes.removed:
        spans = [span for tag in animals for span in found[tag]]
        found["animal"] = [*found.get("animal", []), *spans]
    return {tag: _merged(spans) for tag, spans in found.items()}


def _rank(tag: str) -> int:
    return next((rank for rank, words in enumerate(RANKS) if tag in words), 0)


def _ordered(
    spans: dict[str, list[Span]], added: list[str], length: Seconds
) -> list[Tag]:
    def place(tag: str) -> tuple[bool, int, float, str]:
        seconds = sum(span.end - span.start for span in spans[tag]) or length
        return tag not in added, _rank(tag), -seconds, tag

    return [Tag(tag=tag, spans=spans[tag]) for tag in sorted(spans, key=place)]


def _clip_tags(footage: Footage, file: File) -> list[Tag]:
    assert file.video
    changes = footage.own.clips.get(file.id, Changes())
    spans = _spans_by_tag(footage.sources[file.id], changes)
    return _ordered(spans, changes.added, file.video.duration)


def _kept(folder: Folder, clips: list[str]) -> dict[str, File]:
    kept = {file.clip: file for file in kept_clips(folder)}
    found = {}
    for clip in clips:
        clip_file(folder, clip)
        if problem := left_out_problem(folder, clip):
            raise UserError(problem)
        if clip not in kept:
            raise UserError(f"The file of {clip} is missing. Fix: pmag scan")
        found[clip] = kept[clip]
    return found


def tagged_clips(folder: Folder, clips: list[str] | None = None) -> list[TaggedClip]:
    asked = _kept(folder, clips or [])
    footage = _footage(folder)
    found = [
        TaggedClip(clip=file.clip, tags=_clip_tags(footage, file))
        for file in footage.files
        if file.clip and (not asked or file.clip in asked)
    ]
    return [each for each in found if each.tags]


def tag_groups(folder: Folder) -> list[TagGroup]:
    groups: dict[str, list[str]] = {}
    for each in tagged_clips(folder):
        for tag in each.tags:
            groups.setdefault(tag.tag, []).append(each.clip)
    ordered = sorted(groups.items(), key=lambda group: (-len(group[1]), group[0]))
    return [TagGroup(tag=tag, clips=clips) for tag, clips in ordered]


def clips_not_watched(folder: Folder) -> int:
    videos = [file for file in kept_clips(folder) if file.kind == "video"]
    parts = saved_parts(folder, videos)
    failed = failed_clips(folder)
    return sum(
        not parts.get(file.clip or "") and file.clip not in failed for file in videos
    )


def _match(footage: Footage, file: File, word: str, tags: list[Tag]) -> Tag | None:
    tagged = next((tag for tag in tags if tag.tag == word), None)
    removed = word in footage.own.clips.get(file.id, Changes()).removed
    if tagged or removed or word in VOCABULARY:
        return tagged
    mentions = [each for each in footage.sources[file.id] if _mentions(each, word)]
    if not mentions:
        return None
    spans = [source.span for source in mentions if source.span]
    return Tag(tag=word, spans=_merged(spans))


def find_clips(folder: Folder, words: list[str]) -> list[TaggedClip]:
    wanted = list(dict.fromkeys(filter(None, map(canonical, words))))
    if not wanted:
        raise UserError("Say what to find, such as waterfall.")
    footage = _footage(folder)
    found = []
    for file in footage.files:
        assert file.clip
        tags = _clip_tags(footage, file)
        matches = [_match(footage, file, word, tags) for word in wanted]
        matched = [match for match in matches if match]
        if len(matched) == len(wanted):
            found.append(TaggedClip(clip=file.clip, tags=matched))
    return found


def _asked_tags(tags: str) -> list[str]:
    return list(dict.fromkeys(map(canonical, checked_tags(tags))))


def _save(folder: Folder, own: OwnTags) -> None:
    own.save(folder.analysis / "tags.json")


def _save_added(folder: Folder, added: list[tuple[File, list[str]]]) -> None:
    with locked(folder.state / "stamps/tags.lock"):
        own = _own_tags(folder)
        for file, asked in added:
            changes = own.clips.setdefault(file.id, Changes())
            changes.added = list(dict.fromkeys([*changes.added, *asked]))
            changes.removed = [tag for tag in changes.removed if tag not in asked]
        _save(folder, own)


def add_tags(folder: Folder, tags: str, clips: list[str]) -> list[str]:
    asked = _asked_tags(tags)
    _save_added(folder, [(file, asked) for file in _kept(folder, clips).values()])
    return asked


class NewTags(State):
    clips: dict[str, str] = Field(
        description="The tags to add to each clip, comma-separated."
    )


class AddedTags(NamedTuple):
    added: dict[str, list[str]]
    refused: list[RefusedClip]


def add_tags_of_clips(folder: Folder, new: NewTags) -> AddedTags:
    added: dict[str, list[str]] = {}
    refused: list[RefusedClip] = []
    added_by_file: list[tuple[File, list[str]]] = []
    for clip, tags in new.clips.items():
        try:
            asked = _asked_tags(tags)
            added_by_file.append((_kept(folder, [clip])[clip], asked))
            added[clip] = asked
        except UserError as error:
            refused.append(RefusedClip(clip=clip, why=str(error)))
    if added_by_file:
        _save_added(folder, added_by_file)
    return AddedTags(added, refused)


def remove_tags(folder: Folder, tags: str, clips: list[str]) -> list[str]:
    asked = _asked_tags(tags)
    files = _kept(folder, clips)
    with locked(folder.state / "stamps/tags.lock"):
        footage = _footage(folder)
        for clip, file in files.items():
            had = {tag.tag for tag in _clip_tags(footage, file)}
            if not had.issuperset(asked):
                raise UserError(
                    f"{clip} doesn't have all of these tags. Fix: pmag tags list {clip}"
                )
        for file in files.values():
            changes = footage.own.clips.setdefault(file.id, Changes())
            changes.added = [tag for tag in changes.added if tag not in asked]
            changes.removed = list(dict.fromkeys([*changes.removed, *asked]))
        _save(folder, footage.own)
    return asked
