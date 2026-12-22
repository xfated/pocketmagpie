import shutil
import tarfile
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.sound.cleanup import low_cut_filters
from pocketmagpie.sound.loudness import limiter
from pocketmagpie.state import Seconds, UserError, file_sha256

ID_PREFIX = "recorded:"


class Download(NamedTuple):
    place: str
    address: str
    sha256: str
    member: str | None = None


class Recording(NamedTuple):
    key: str
    download: Download
    title: str
    search_words: str
    licence: str
    page: str
    length: Seconds
    gain_decibels: float
    start: Seconds = 0
    lowest_hertz: float | None = None

    @property
    def identifier(self) -> str:
        return ID_PREFIX + self.key

    @property
    def filters(self) -> str:
        low_cut = low_cut_filters(self.lowest_hertz)
        return ",".join([*low_cut, f"volume={self.gain_decibels}dB", limiter()])


def _blanket(name: str) -> Download:
    return Download(
        place="Ubuntu's archive",
        address="https://archive.ubuntu.com/ubuntu/pool/universe/b/blanket/"
        "blanket_0.8.0.orig.tar.gz",
        sha256="46bc401182a738d9b4986b7491dfe330127117a511c24b81309b49ed5b9e6e83",
        member=f"blanket-0.8.0/data/resources/sounds/{name}.ogg",
    )


def _park_service(file: str, sha256: str) -> Download:
    return Download(
        place="The US National Park Service",
        address=f"https://www.nps.gov/nps-audiovideo/{file}.mp3",
        sha256=sha256,
    )


FREESOUND_PEOPLE = "https://freesound.org/people/"
SOUNDBIBLE = "https://soundbible.com/"
PARKS = "https://www.nps.gov/"
HEAVY_RAIN = _park_service(
    "audiovideo/925637e9-288a-4a15-a48d-d0080ecf500c",
    "45898a2699dd74f8e43e34f97d26288d73b598d478e7be4dbfb6f708a443fcd0",
)
# Licences are from Blanket's SOUNDS_LICENSING.md and Debian's copyright file. Blanket's
# other sounds are CC BY or CC BY-SA, which would ask for a credit in every video. The park
# service says its sounds are in the public domain and would like a credit, but needs none.
# Each gain brings its recording to about -22 LUFS, measured with ffmpeg's ebur128.
RECORDINGS = (
    Recording(
        key="birds",
        download=_blanket("birds"),
        title="Birds",
        search_words="bird birdsong chirping tweet forest morning nature",
        licence="cc0",
        page=FREESOUND_PEOPLE + "kvgarlic/sounds/156826/",
        length=129.81,
        gain_decibels=6,
    ),
    Recording(
        key="stream",
        download=_blanket("stream"),
        title="Stream",
        search_words="water river brook creek flowing nature",
        licence="cc0",
        page=FREESOUND_PEOPLE + "gluckose/sounds/333987/",
        length=145.54,
        gain_decibels=17.6,
    ),
    Recording(
        key="fireplace",
        download=_blanket("fireplace"),
        title="Fireplace",
        search_words="fire campfire wood crackling",
        licence="pdm",
        page=SOUNDBIBLE + "1543-Fireplace.html",
        length=25.55,
        gain_decibels=16.8,
    ),
    Recording(
        key="crickets",
        download=_blanket("summer-night"),
        title="Crickets at night",
        search_words="cricket insects summer evening nature",
        licence="pdm",
        page=SOUNDBIBLE + "2083-Crickets-Chirping-At-Night.html",
        length=49.33,
        gain_decibels=4.7,
    ),
    Recording(
        key="wind",
        download=_blanket("wind"),
        title="Wind",
        search_words="breeze gust weather nature",
        licence="cc0",
        page=FREESOUND_PEOPLE + "felix.blume/sounds/217506/",
        length=14.84,
        gain_decibels=5.6,
    ),
    Recording(
        key="boat",
        download=_blanket("boat"),
        title="Boat",
        search_words="water lapping creaking sailing sea",
        licence="cc0",
        page=FREESOUND_PEOPLE + "Falcet/sounds/439365/",
        length=41.57,
        gain_decibels=8.6,
    ),
    Recording(
        key="coffee_shop",
        download=_blanket("coffee-shop"),
        title="Coffee shop",
        search_words="cafe restaurant chatter people crowd ambience",
        licence="pdm",
        page=SOUNDBIBLE + "1664-Restaurant-Ambiance.html",
        length=16.67,
        gain_decibels=0.7,
    ),
    Recording(
        key="rain",
        download=HEAVY_RAIN,
        title="Heavy rain on leaves",
        search_words="raindrops downpour forest weather nature",
        licence="pdm",
        page=PARKS + "bith/learn/photosmultimedia/sound-library.htm",
        length=11.99,
        gain_decibels=1.4,
        lowest_hertz=350,
    ),
    Recording(
        key="rain_and_thunder",
        download=HEAVY_RAIN,
        title="Heavy rain on leaves with thunder",
        search_words="storm thunderstorm downpour forest weather nature",
        licence="pdm",
        page=PARKS + "bith/learn/photosmultimedia/sound-library.htm",
        length=11.99,
        gain_decibels=-4.1,
    ),
    Recording(
        key="thunderstorm",
        download=_park_service(
            "legacy/mp3/nri/avElement/nri-Thunder",
            "54d6a7fc85b5c7b0c65dd36ff3c5f398d698c37e733bfc98a234a6724c2d0a49",
        ),
        title="Loud rolling thunder with rain",
        search_words="storm lightning weather nature",
        licence="pdm",
        page=PARKS + "subjects/sound/sounds-thunder.htm",
        length=46.03,
        gain_decibels=1.6,
    ),
    Recording(
        key="thunder",
        download=_park_service(
            "legacy/mp3/imr/avElement/romo-ThunderstormROMO662017HollowellPark1",
            "ad23948e17d53abd5fa72b461b73d6b910a2f95ea1de85c1dd9f1795f3d6f142",
        ),
        title="Thunder over a meadow",
        search_words="storm thunderstorm lightning weather nature",
        licence="pdm",
        page=PARKS + "romo/learn/photosmultimedia/sounds-ambient-soundscapes.htm",
        length=22,
        gain_decibels=6.1,
        start=1049,
    ),
    Recording(
        key="thunder_from_a_tent",
        download=_park_service(
            "legacy/mp3/imr/avElement/romo-ThunderstormAmbientROMO6716SunriseSiteFinalwav",
            "8dcf1e1c072e2cd0b8ccae6bccb85eebeeada6b7089512e316ef7315df7bc9d2",
        ),
        title="Thunder and drops heard from a tent",
        search_words="storm thunderstorm rain camping weather nature",
        licence="pdm",
        page=PARKS + "romo/learn/photosmultimedia/sounds-ambient-soundscapes.htm",
        length=22,
        gain_decibels=6.5,
        start=1384,
    ),
    Recording(
        key="waves",
        download=_park_service(
            "legacy/mp3/nri/avElement/nri-OceanOlympicNP",
            "372d12d439a03b5ca1e4eb87b0c7305e352f0a3492adecf99636cfc3813d92f4",
        ),
        title="Ocean waves with gulls",
        search_words="sea surf beach water shore nature",
        licence="pdm",
        page=PARKS + "subjects/sound/sounds-ocean.htm",
        length=6.61,
        gain_decibels=-4.8,
    ),
)


def search(words: str) -> list[Recording]:
    wanted = set(words.casefold().split())
    return [
        each
        for each in RECORDINGS
        if wanted <= set(f"{each.title} {each.search_words}".casefold().split())
    ]


def by_identifier(identifier: str) -> Recording:
    for each in RECORDINGS:
        if each.identifier == identifier:
            return each
    raise UserError(
        f"There is no recording {identifier!r}. Fix: use an id from pmag sounds find "
        "or pmag sounds kinds"
    )


def check_download(received: Path, wanted: Download) -> None:
    if file_sha256(received) != wanted.sha256:
        raise UserError(
            "The download has the wrong checksum, so nothing was kept. "
            "Fix: try again; if it happens again, choose another sound"
        )


def copy_member(archive: Path, name: str, target: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.extractfile(name)
        assert member is not None
        with member, target.open("wb") as out:
            shutil.copyfileobj(member, out)


def take_out(received: Path, recording: Recording, target: Path) -> None:
    check_download(received, recording.download)
    if recording.download.member is None:
        received.rename(target)
        return
    copy_member(received, recording.download.member, target)
