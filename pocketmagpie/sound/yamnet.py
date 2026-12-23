import re
import tempfile
import zipfile
from http.client import HTTPException
from pathlib import Path

from pocketmagpie.download import download_pinned
from pocketmagpie.state import UserError, file_sha256, refuse_own_link

MODEL = Path("~/.pocketmagpie/models/sounds/yamnet.tflite")
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/"
    "float32/1/yamnet.tflite"
)
MODEL_SHA256 = "4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf"
MODEL_BYTES = 4_126_810
# The model file is also a zip, and its class names are an entry in it.
LABEL_ENTRY = "yamnet_label_list.txt"
FETCH_COMMAND = "pmag models fetch sounds"

# AudioSet's names on the left, Apple's identifiers for the same sounds on the right.
APPLE_NAMES = {
    "Laughter": "laughter",
    "Baby laughter": "baby_laughter",
    "Giggle": "giggling",
    "Snicker": "snicker",
    "Belly laugh": "belly_laugh",
    "Chuckle, chortle": "chuckle_chortle",
    "Cheering": "cheering",
    "Applause": "applause",
    "Clapping": "clapping",
    "Music": "music",
    "Speech": "speech",
    "Chatter": "chatter",
    "Hubbub, speech noise, speech babble": "babble",
    "Crowd": "crowd",
    "Shout": "shout",
    "Yell": "yell",
    "Screaming": "screaming",
    "Children shouting": "children_shouting",
    "Singing": "singing",
    "Choir": "choir_singing",
    "Chink, clink": "glass_clink",
    "Cutlery, silverware": "cutlery_silverware",
    "Dishes, pots, and pans": "dishes_pots_pans",
    "Walk, footsteps": "person_walking",
    "Run": "person_running",
    "Shuffle": "person_shuffling",
    "Rail transport": "rail_transport",
    "Train": "train",
    "Railroad car, train wagon": "railroad_car",
    "Subway, metro, underground": "subway_metro",
    "Train horn": "train_horn",
    "Train whistle": "train_whistle",
    "Train wheels squealing": "train_wheels_squealing",
    "Traffic noise, roadway noise": "traffic_noise",
    "Car passing by": "car_passing_by",
    "Bus": "bus",
    "Truck": "truck",
    "Motorcycle": "motorcycle",
    "Vehicle horn, car horn, honking": "car_horn",
    "Aircraft": "aircraft",
    "Fixed-wing aircraft, airplane": "airplane",
    "Helicopter": "helicopter",
    "Boat, Water vehicle": "boat_water_vehicle",
    "Motorboat, speedboat": "motorboat_speedboat",
    "Rowboat, canoe, kayak": "rowboat_canoe_kayak",
    "Sailboat, sailing ship": "sailing",
    "Foghorn": "foghorn",
    "Siren": "siren",
    "Police car (siren)": "police_siren",
    "Ambulance (siren)": "ambulance_siren",
    "Fire engine, fire truck (siren)": "fire_engine_siren",
    "Civil defense siren": "civil_defense_siren",
    "Emergency vehicle": "emergency_vehicle",
    "Wind": "wind",
    "Rustling leaves": "wind_rustling_leaves",
    "Wind noise (microphone)": "wind_noise_microphone",
    "Water": "water",
    "Stream": "stream_burbling",
    "Waterfall": "waterfall",
    "Ocean": "ocean",
    "Waves, surf": "sea_waves",
    "Splash, splatter": "liquid_splashing",
    "Gurgling": "gurgling",
    "Trickle, dribble": "liquid_trickle_dribble",
    "Rain": "rain",
    "Raindrop": "raindrop",
    "Thunder": "thunder",
    "Thunderstorm": "thunderstorm",
    "Bird": "bird",
    "Chirp, tweet": "bird_chirp_tweet",
    "Bird vocalization, bird call, bird song": "bird_vocalization",
    "Squawk": "bird_squawk",
    "Bird flight, flapping wings": "bird_flapping",
    "Crow": "crow_caw",
    "Caw": "crow_caw",
    "Pigeon, dove": "pigeon_dove_coo",
    "Coo": "pigeon_dove_coo",
    "Owl": "owl_hoot",
    "Hoot": "owl_hoot",
    "Crowing, cock-a-doodle-doo": "rooster_crow",
    "Chicken, rooster": "chicken",
    "Cluck": "chicken_cluck",
    "Fowl": "fowl",
    "Turkey": "turkey_gobble",
    "Gobble": "turkey_gobble",
    "Duck": "duck_quack",
    "Quack": "duck_quack",
    "Goose": "goose_honk",
    "Honk": "goose_honk",
    "Insect": "insect",
    "Cricket": "cricket_chirp",
    "Bee, wasp, etc.": "bee_buzz",
    "Fly, housefly": "fly_buzz",
    "Mosquito": "mosquito_buzz",
    "Dog": "dog",
    "Bark": "dog_bark",
    "Bow-wow": "dog_bow_wow",
    "Howl": "dog_howl",
    "Growling": "dog_growl",
    "Whimper (dog)": "dog_whimper",
    "Cat": "cat",
    "Meow": "cat_meow",
    "Purr": "cat_purr",
    "Neigh, whinny": "horse_neigh",
    "Clip-clop": "horse_clip_clop",
    "Moo": "cow_moo",
    "Bleat": "sheep_bleat",
    "Oink": "pig_oink",
    "Frog": "frog",
    "Croak": "frog_croak",
    "Roaring cats (lions, tigers)": "lion_roar",
    "Whale vocalization": "whale_vocalization",
    "Snake": "snake_hiss",
    "Rattle": "snake_rattle",
    "Fire": "fire",
    "Crackle": "fire_crackle",
    "Fireworks": "fireworks",
    "Firecracker": "firecracker",
    "Bell": "bell",
    "Church bell": "church_bell",
    "Wind chime": "wind_chime",
    "Chime": "chime",
}


def apple_name(label: str) -> str:
    return APPLE_NAMES.get(label) or re.sub(r"\W+", "_", label.lower()).strip("_")


def model_path() -> Path:
    return MODEL.expanduser()


def labels(model: Path) -> list[str]:
    try:
        with zipfile.ZipFile(model) as inside:
            return inside.read(LABEL_ENTRY).decode().splitlines()
    except (OSError, KeyError, zipfile.BadZipFile):
        raise UserError(
            f"The sound model is damaged. Fix: run: {FETCH_COMMAND}"
        ) from None


def fetch_model() -> None:
    path = model_path()
    refuse_own_link(path)
    try:
        if path.is_file() and file_sha256(path) == MODEL_SHA256:
            return
        path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fetch-") as made:
            part = Path(made) / path.name
            download_pinned(MODEL_URL, part, MODEL_SHA256, MODEL_BYTES, FETCH_COMMAND)
            part.replace(path)
    except (OSError, HTTPException) as error:
        raise UserError(
            f"The sound model could not be downloaded ({error}). Fix: check the "
            f"internet connection and disk space, then run: {FETCH_COMMAND}"
        ) from None
