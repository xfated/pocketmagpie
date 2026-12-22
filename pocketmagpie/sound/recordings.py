import hashlib
import shutil
import tarfile
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.sound.loudness import limiter
from pocketmagpie.state import Seconds, UserError

ADDRESS = (
    "https://archive.ubuntu.com/ubuntu/pool/universe/b/blanket/"
    "blanket_0.8.0.orig.tar.gz"
)
SHA256 = "46bc401182a738d9b4986b7491dfe330127117a511c24b81309b49ed5b9e6e83"
MEMBER = "blanket-0.8.0/data/resources/sounds/{}.ogg"
ID_PREFIX = "recorded:"


class Recording(NamedTuple):
    key: str
    file: str
    title: str
    search_words: str
    licence: str
    page: str
    length: Seconds
    gain_decibels: float

    @property
    def identifier(self) -> str:
        return ID_PREFIX + self.key

    @property
    def raised(self) -> str:
        return f"volume={self.gain_decibels}dB,{limiter()}"


FREESOUND = "https://freesound.org/people/"
SOUNDBIBLE = "https://soundbible.com/"
# Licences are from Blanket's SOUNDS_LICENSING.md and Debian's copyright file. Blanket's
# other sounds are CC BY or CC BY-SA, which would ask for a credit in every video. Each
# gain brings its recording to -22 LUFS, measured with ffmpeg's ebur128.
RECORDINGS = (
    Recording(
        key="birds",
        file="birds",
        title="Birds",
        search_words="bird birdsong chirping tweet forest morning nature",
        licence="cc0",
        page=FREESOUND + "kvgarlic/sounds/156826/",
        length=129.80,
        gain_decibels=6,
    ),
    Recording(
        key="stream",
        file="stream",
        title="Stream",
        search_words="water river brook creek flowing nature",
        licence="cc0",
        page=FREESOUND + "gluckose/sounds/333987/",
        length=145.53,
        gain_decibels=17.6,
    ),
    Recording(
        key="fireplace",
        file="fireplace",
        title="Fireplace",
        search_words="fire campfire wood crackling",
        licence="pdm",
        page=SOUNDBIBLE + "1543-Fireplace.html",
        length=25.54,
        gain_decibels=16.8,
    ),
    Recording(
        key="crickets",
        file="summer-night",
        title="Crickets at night",
        search_words="cricket insects cicada cicadas summer evening nature",
        licence="pdm",
        page=SOUNDBIBLE + "2083-Crickets-Chirping-At-Night.html",
        length=49.32,
        gain_decibels=4.7,
    ),
    Recording(
        key="wind",
        file="wind",
        title="Wind",
        search_words="breeze gust weather nature",
        licence="cc0",
        page=FREESOUND + "felix.blume/sounds/217506/",
        length=14.84,
        gain_decibels=5.6,
    ),
    Recording(
        key="boat",
        file="boat",
        title="Boat",
        search_words="water lapping creaking sailing sea",
        licence="cc0",
        page=FREESOUND + "Falcet/sounds/439365/",
        length=41.56,
        gain_decibels=8.6,
    ),
    Recording(
        key="coffee_shop",
        file="coffee-shop",
        title="Coffee shop",
        search_words="cafe restaurant chatter people crowd ambience",
        licence="pdm",
        page=SOUNDBIBLE + "1664-Restaurant-Ambiance.html",
        length=16.66,
        gain_decibels=0.7,
    ),
)


def search(words: str) -> list[Recording]:
    wanted = set(words.casefold().split())
    return [
        each
        for each in RECORDINGS
        if wanted & set(f"{each.title} {each.search_words}".casefold().split())
    ]


def by_identifier(identifier: str) -> Recording:
    for each in RECORDINGS:
        if each.identifier == identifier:
            return each
    raise UserError(
        f"There is no recording {identifier!r}. Fix: use an id from pmag sounds find "
        "or pmag sounds kinds"
    )


def unpack(archive: Path, recording: Recording, target: Path) -> None:
    with archive.open("rb") as packed:
        digest = hashlib.file_digest(packed, "sha256").hexdigest()
    if digest != SHA256:
        raise UserError(
            "The archive of recordings has the wrong checksum, so nothing was kept. "
            "Fix: try again; if it happens again, choose another sound"
        )
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.extractfile(MEMBER.format(recording.file))
        assert member is not None
        with member, target.open("wb") as out:
            shutil.copyfileobj(member, out)
