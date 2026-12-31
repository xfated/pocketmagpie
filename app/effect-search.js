// The words, synonyms and order of the website's effect-gallery-search.ts. Change both together.
export const KINDS = [
  ["all", "All"],
  ["transition", "Transitions"],
  ["effect", "Effects"],
  ["look", "Looks"],
  ["text", "Text"],
];

export const TRANSITION_WORDS = {
  cut: "Straight cut",
  camera_move: "Camera moves",
  light: "Light",
  blend: "Blends",
  opening: "Opens up",
  pieces: "In pieces",
  thing_in_the_shot: "Something in the shot",
  material: "Paper, water and drawings",
  collage: "Collage",
  several: "Several in one",
};

export const TAG_WORDS = {
  new: "New",
  clean: "Clean",
  punchy: "Punchy",
  magic: "Magic",
  glow: "Glow",
  film: "Film",
  cutouts: "Cut-outs",
  collage: "Collage",
  tiles: "Tiles",
  dreamy: "Dreamy",
  paper: "Paper",
  colour: "Colour",
  camera: "Camera",
  drawn: "Drawn",
  maps: "Maps",
  glass: "Glass",
};

export const SUBJECTS = {
  people: "People",
  groups: "Groups of people",
  faces: "Faces, close up",
  animals: "Animals",
  landscapes: "Landscapes",
  water: "Water",
  sky: "Sky",
  city: "City",
  buildings: "Buildings",
  food: "Food",
  vehicles: "Vehicles",
  objects: "Objects",
};

const MEANT_WORDS = new Map([
  ["rotate", "spin"],
  ["beach", "water"],
  ["sea", "water"],
  ["ocean", "water"],
  ["mountain", "landscapes"],
  ["sunset", "sky"],
  ["car", "vehicles"],
  ["dog", "animals"],
  ["vintage", "old"],
  ["retro", "old"],
]);
const ALSO_CALLED = {
  Blend: "crossfade dissolve",
  "Fade through a color": "white dip",
  "Instant photo": "polaroid",
  "Lens bend": "wave wavy warp twirl",
  Mirror: "symmetry",
  Replay: "boomerang loop rewind reverse",
  "New places behind something": "background green screen",
  "Picture in picture": "pip",
  "Push in": "ken burns",
  "Speed ramp": "slowmo",
  "Title reveal": "type writer typewriter",
  "Turn over": "flip card page 3d",
};
const OUR_SPELLINGS = new Map([
  ["color", "colour"],
  ["colors", "colours"],
  ["gray", "grey"],
]);
const SHORTEST_STEM = 3;

const spelled = (words) => words.map((word) => OUR_SPELLINGS.get(word) ?? word);
const plainWords = (text) => text.match(/[a-z0-9]+/g) ?? [];

const wordsIn = (text) => {
  const lower = text.toLowerCase();
  return spelled(plainWords(`${lower} ${lower.replaceAll("-", "")}`));
};

function formsOf(word) {
  const beforeIng = word.match(/^(.+)ing$/)?.[1];
  const stems = [
    word.match(/^(.+)s$/)?.[1],
    word.match(/^(.+(?:[sxzo]|[cs]h))es$/)?.[1],
    word.match(/^.+ies$/)?.[0].replace(/ies$/, "y"),
    beforeIng,
    beforeIng && `${beforeIng}e`,
    beforeIng?.replace(/(.)\1$/, "$1"),
  ];
  const forms = [word, ...stems.filter((stem) => stem !== undefined && stem.length >= SHORTEST_STEM)];
  return [...forms, ...forms.flatMap((form) => MEANT_WORDS.get(form) ?? [])];
}

const beginsOne = (words, typed) => formsOf(typed).some((form) => words.some((word) => word.startsWith(form)));

export const tagsOf = ({ is_new, looks }) => [...(is_new ? ["new"] : []), ...looks.filter((look) => look in TAG_WORDS)];

function wordsOf(effect) {
  const { name, plain, kinds, transition_types, moves, suits, earlier, ways } = effect;
  return wordsIn(
    [
      name,
      ...earlier.flatMap((each) => [each.name, each.variant]),
      ALSO_CALLED[name] ?? "",
      plain,
      ...KINDS.filter(([kind]) => kind !== "all" && kinds.includes(kind)).map(([, words]) => words),
      ...transition_types.map((type) => TRANSITION_WORDS[type]),
      ...tagsOf(effect).map((tag) => TAG_WORDS[tag]),
      ...moves,
      ...ways.map((way) => way.name),
      ...suits.map((subject) => SUBJECTS[subject] ?? ""),
    ].join(" "),
  );
}

function searched(effects, typed) {
  const typedWords = spelled(plainWords(typed.toLowerCase()));
  if (!typedWords.length) return effects;
  const found = effects.filter((effect) => {
    const words = wordsOf(effect);
    return typedWords.every((word) => beginsOne(words, word));
  });
  const isNamedBy = (name) => typedWords.every((word) => beginsOne(wordsIn(name), word));
  const rankOf = ({ name, earlier }) => {
    if (isNamedBy(name)) return 0;
    return [...earlier.map((each) => each.name), ALSO_CALLED[name] ?? ""].some(isNamedBy) ? 1 : 2;
  };
  return found.sort((one, other) => rankOf(one) - rankOf(other));
}

const isGoodFor = ({ suits, wrong_on }, subject) =>
  !wrong_on.includes(subject) && (suits.includes("anything") || suits.includes(subject));

export function filtered(effects, { search, kind, tags, subject, transitionType }) {
  return searched(effects, search).filter(
    (effect) =>
      (kind === "all" || effect.kinds.includes(kind)) &&
      (!transitionType || effect.transition_types.includes(transitionType)) &&
      (!subject || isGoodFor(effect, subject)) &&
      tags.every((tag) => tagsOf(effect).includes(tag)),
  );
}
