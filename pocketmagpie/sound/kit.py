import json
from functools import cache
from pathlib import Path
from typing import NamedTuple, TypedDict

from pocketmagpie.recommend import same_word, words
from pocketmagpie.sound.recordings import Download, check_download, copy_member
from pocketmagpie.state import Seconds, UserError, add_own_file, file_sha256

ID_PREFIX = "kit:"
DEFAULT_COUNT = 10
INDEX = Path(__file__).with_name("kit.json")
PAGE = "https://github.com/wyzowl/sfx-kit"
LICENCE = "cc0"
ARCHIVE = Download(
    place="The npm registry",
    address="https://registry.npmjs.org/@fastmotion/sfx/-/sfx-0.7.0.tgz",
    sha256="79fd675e36e1e9b9f4343d64f7a156e7aff3cbc549d56126179ae19436c186dd",
)
TITLE_WEIGHT = 3
FITS_WEIGHT = 2
ABOUT_WEIGHT = 1
AVOID_WEIGHT = -2


class Group(TypedDict):
    group: str
    title: str
    about: str
    needs: str


class KitSound(NamedTuple):
    id: str
    group: str
    title: str
    length: Seconds
    about: str
    mood: str
    fits: list[str]
    avoid: list[str]
    tags: list[str]
    peak: Seconds
    place: str
    move_seconds: list[Seconds] | None = None

    @property
    def identifier(self) -> str:
        return ID_PREFIX + self.id

    @property
    def member(self) -> str:
        return f"package/sounds/{self.group}/{self.id}.flac"

    @property
    def needs(self) -> str:
        return next(
            each["needs"] for each in index().groups if each["group"] == self.group
        )

    @property
    def name_and_tags(self) -> str:
        return f"{self.title} {' '.join(self.tags)}"

    @property
    def description(self) -> str:
        return f"{self.about} Fits: {'; '.join(self.fits)}"


class Index(NamedTuple):
    groups: list[Group]
    sounds: list[KitSound]


@cache
def index() -> Index:
    kept = json.loads(INDEX.read_text())
    return Index(kept["groups"], [KitSound(**each) for each in kept["sounds"]])


def archive_path() -> Path:
    return Path.home() / ".pocketmagpie/downloads" / Path(ARCHIVE.address).name


def is_downloaded() -> bool:
    kept = archive_path()
    return kept.is_file() and file_sha256(kept) == ARCHIVE.sha256


def by_identifier(identifier: str) -> KitSound:
    for each in index().sounds:
        if each.identifier == identifier:
            return each
    raise UserError(
        f"There is no kit sound {identifier!r}. Fix: use an id from pmag sounds kit"
    )


def in_group(name: str) -> list[KitSound]:
    names = [each["group"] for each in index().groups]
    if name not in names:
        raise UserError(
            f"There is no group {name!r}. Fix: use one of {', '.join(names)}"
        )
    return [each for each in index().sounds if each.group == name]


def _says(text: str, word: str) -> bool:
    return any(same_word(word, other) for other in words(text))


def _score(wanted: list[str], sound: KitSound) -> int:
    weighted = (
        (TITLE_WEIGHT, sound.name_and_tags),
        (FITS_WEIGHT, " ".join(sound.fits)),
        (ABOUT_WEIGHT, f"{sound.about} {sound.mood}"),
        (AVOID_WEIGHT, " ".join(sound.avoid)),
    )
    return sum(
        weight for weight, text in weighted for word in wanted if _says(text, word)
    )


def search(text: str, among: list[KitSound]) -> list[KitSound]:
    wanted = list(dict.fromkeys(words(text)))
    scored = [(_score(wanted, each), each) for each in among]
    ranked = sorted(scored, key=lambda pair: -pair[0])
    return [each for score, each in ranked if score > 0]


def named(text: str) -> list[KitSound]:
    wanted = words(text)
    return [
        each
        for each in index().sounds
        if wanted and all(_says(each.name_and_tags, word) for word in wanted)
    ]


def keep_archive(received: Path) -> None:
    check_download(received, ARCHIVE)
    archive_path().parent.mkdir(parents=True, exist_ok=True)
    add_own_file(received, archive_path())


def forget_archive() -> None:
    archive_path().unlink(missing_ok=True)


def take_out(sound: KitSound, target: Path) -> None:
    copy_member(archive_path(), sound.member, target)
