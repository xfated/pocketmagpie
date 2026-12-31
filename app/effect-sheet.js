import { $, ask, button, el, prefersStillness, refreshNow, say, whileBusy } from "./common.js";
import { SUBJECTS, TAG_WORDS, tagsOf, TRANSITION_WORDS } from "./effect-search.js";
import { isSiteUnreachable } from "./effect-examples.js";
import { openLook } from "./mystyle.js";
import { closeSheet, openSheet } from "./sheet.js";

const CONDITION_LENGTH = 200;
const GUIDE_LENGTH = 1500;
const ANSWERS = [
  ["liked", "I love it"],
  ["sometimes", "Only sometimes"],
  ["disliked", "I don’t want it"],
];
const WORDS_FIELDS = {
  liked: ["Anything to add?", "Such as: only if it’s snappy"],
  sometimes: ["When do you want it?", "Such as: on places, never on people"],
  disliked: ["Anything to add?", "Such as: too shaky"],
};
const IN_A_SENTENCE = { faces: "close faces", city: "cities" };
const USUAL_WAY = "Usual way";

const unsaved = new Map();
let listing = null;
let openings = 0;

export const keyOf = (name) => name.toLowerCase();
export const capitalised = (words) => words.charAt(0).toUpperCase() + words.slice(1);
export const videoTypesLine = (types, choice) =>
  `${choice === "disliked" ? "Not" : "Only"} in ${types.join(", ")} videos`;

export function alsoForgotten({ condition, video_types, guide }) {
  const lost = [condition && "words", video_types.length && "kinds of video", guide && "how it’s made"].filter(Boolean);
  if (!lost.length) return "";
  if (lost.length === 1 && guide) return "Claude also forgets how it’s made.";
  return `Its ${new Intl.ListFormat("en-GB", { type: "conjunction" }).format(lost)} go too.`;
}

export async function listedEffects() {
  listing ??= ask("/api/effects/list");
  const found = await listing;
  if (!found) listing = null;
  return found && new Map(found.effects.map((effect) => [keyOf(effect.name), effect]));
}

export async function openEffect(name, { focusWords = false } = {}) {
  const mine = ++openings;
  const page = location.hash;
  const [listed, found] = await Promise.all([listedEffects(), ask("/api/effects")]);
  if (!listed || !found || mine !== openings || location.hash !== page) return;
  const effect = listed.get(keyOf(name));
  const answer = found.answers.find((each) => keyOf(each.effect) === keyOf(name));
  if (!effect && !answer) return refreshNow();
  const called = effect?.name ?? answer.effect;
  const form = answerForm(called, answer, found.video_types);
  openSheet(`effect:${called}`, capitalised(called), called, () => {
    const plain = effect && el("p", { className: "effect-plain" }, effect.plain);
    return [
      ...(effect?.example ? example(effect, form.showsWay, plain) : [plain]),
      form.element,
      answer?.look && button("link", "See the saved look", () => seeLook(answer.look), { id: "effect-look" }),
      effect && about(effect),
    ];
  });
  if (focusWords) form.focusWords();
}

async function seeLook(name) {
  const found = await ask("/api/taste");
  const look = found?.techniques.find((each) => each.name === name);
  if (!look) return;
  openLook(look);
  $("sheet").querySelector(".head button").focus();
}

function example(effect, showsWay, plain) {
  const video = el("video", {
    className: "effect-example",
    controls: true,
    autoplay: !prefersStillness(),
    muted: true,
    loop: true,
    playsInline: true,
  });
  const missing = el(
    "p",
    { className: "soft small", role: "status", hidden: true },
    "This example video needs the internet the first time.",
  );
  video.onerror = async () => {
    const failed = video.getAttribute("src");
    if ((await isSiteUnreachable(failed)) && video.getAttribute("src") === failed) missing.hidden = false;
  };
  const ways = [{ ...effect.example, name: USUAL_WAY }, ...effect.ways];
  const choose = (way) => {
    const isUsual = way.name === USUAL_WAY;
    missing.hidden = true;
    video.poster = way.still;
    video.src = way.video;
    video.ariaLabel = `Example of ${effect.name}${isUsual ? "" : `, ${way.name.toLowerCase()}`}`;
    for (const each of chips) each.ariaPressed = String(each.dataset.way === way.name);
    showsWay(isUsual ? "" : way.name);
  };
  const chips = ways.map((way) => {
    const chip = button("chip", way.name, () => choose(way));
    chip.dataset.way = way.name;
    if (way.is_new) chip.append(el("small", {}, "New"));
    return chip;
  });
  choose(ways[0]);
  if (!effect.ways.length) return [video, missing, plain];
  return [
    video,
    missing,
    plain,
    el("div", { className: "row", role: "group", ariaLabel: "Ways to use it" }, ...chips),
    el("p", { className: "soft small" }, "Claude picks the way that fits."),
  ];
}

const onlyRulesOutWays = (answer) => answer?.only_rules_out && answer.choice !== "disliked";

function draftOf(answer) {
  const choice = onlyRulesOutWays(answer) ? "" : (answer?.choice ?? "");
  return {
    choice,
    wanted: choice && choice !== "disliked" ? answer.condition : "",
    unwanted: choice === "disliked" ? answer.condition : "",
    videoTypes: answer?.video_types ?? [],
    guide: answer?.guide ?? "",
  };
}

function answerForm(name, answer, videoTypes) {
  const key = keyOf(name);
  let before = JSON.stringify(draftOf(answer));
  const kept = unsaved.get(key);
  const draft = kept?.before === before ? kept.draft : draftOf(answer);
  const isOwn = Boolean(answer?.is_own);
  const wordsKey = () => (draft.choice === "disliked" ? "unwanted" : "wanted");
  let wayShown = "";

  const words = el("textarea", { id: "effect-words", rows: 2, maxLength: CONDITION_LENGTH });
  const wordsLabel = el("span", {});
  const wordsField = el("label", { className: "field" }, wordsLabel, words);
  const videos = videosField(draft, videoTypes, () => typed());
  const save = el("button", { className: "go" }, "Save");
  const made = isOwn ? howItIsMade(draft, () => typed()) : null;
  let isAskingToRemove = false;

  const show = () => {
    const { choice } = draft;
    wordsField.hidden = videos.element.hidden = !choice;
    if (choice) {
      const [label, placeholder] = WORDS_FIELDS[choice];
      wordsLabel.textContent = label;
      words.placeholder = choice === "liked" && wayShown ? `Such as: only “${wayShown}”` : placeholder;
      if (words.value !== draft[wordsKey()]) words.value = draft[wordsKey()];
      videos.show();
    }
    const needsWords = choice === "sometimes" && !draft.wanted.trim();
    const needsGuide = isOwn && choice !== "disliked" && !draft.guide.trim();
    made?.ask(Boolean(choice) && needsGuide);
    save.disabled = !choice || needsWords || needsGuide;
    saveRow.hidden = isAskingToRemove || JSON.stringify(draft) === before;
  };
  const typed = () => {
    unsaved.set(key, { before, draft });
    show();
  };
  words.oninput = () => {
    draft[wordsKey()] = words.value;
    typed();
  };

  const radio = ([choice, label]) => {
    const input = el("input", { type: "radio", name: "effect-answer", checked: draft.choice === choice });
    input.onchange = () => {
      draft.choice = choice;
      typed();
      scrollToTheAnswers();
    };
    return el("label", { className: "check-row" }, input, label);
  };

  const submit = async (event) => {
    event.preventDefault();
    if (save.disabled) return;
    const sent = JSON.stringify(draft);
    const saved = await whileBusy([save], () =>
      ask("/api/effects/answer", {
        effect: name,
        choice: draft.choice,
        condition: draft[wordsKey()].trim(),
        video_types: draft.videoTypes,
        guide: isOwn ? draft.guide.trim() : "",
      }),
    );
    show();
    if (!saved) {
      if (!element.isConnected) return;
      scrollToTheAnswers();
      save.focus({ preventScroll: true });
      return;
    }
    say("");
    refreshNow();
    if (JSON.stringify(draft) !== sent) {
      before = sent;
      typed();
      return;
    }
    unsaved.delete(key);
    if (element.isConnected) closeSheet();
  };

  const question = el("fieldset", {}, el("legend", {}, "Do you want it in your videos?"), ...ANSWERS.map(radio));
  const scrollToTheAnswers = () => {
    question.scrollIntoView({ block: "nearest" });
    wordsField.scrollIntoView({ block: "nearest" });
  };
  words.onfocus = () => words.scrollIntoView({ block: "nearest" });
  const setAskingToRemove = (isAsking) => {
    isAskingToRemove = isAsking;
    show();
  };
  const saveRow = el("div", { className: "row save-row" }, save);
  const element = el(
    "form",
    { className: "effect-form", onsubmit: submit },
    question,
    onlyRulesOutWays(answer) && el("p", { className: "soft" }, answer.condition),
    wordsField,
    videos.element,
    made?.element,
    saveRow,
    answer && removing(name, answer, setAskingToRemove),
  );
  show();
  return {
    element,
    showsWay: (way) => {
      wayShown = way;
      show();
    },
    focusWords: () => {
      words.focus();
      words.scrollIntoView({ block: "center" });
    },
  };
}

function videosField(draft, videoTypes, typed) {
  const element = el("div", {});
  const said = el("span", {});
  const has = (type) => draft.videoTypes.some((each) => keyOf(each) === keyOf(type));
  const extraTypes = draft.videoTypes.filter((type) => !videoTypes.some((each) => keyOf(each) === keyOf(type)));
  const types = [...videoTypes, ...extraTypes];
  const box = (label, onchange) => {
    const input = el("input", { type: "checkbox", onchange: () => onchange(input.checked) });
    return [input, el("label", { className: "check-row" }, input, label)];
  };
  const [every, everyRow] = box("Every video", () => {
    draft.videoTypes = [];
    typed();
  });
  const boxes = types.map((type) => [
    type,
    ...box(type, (isTicked) => {
      draft.videoTypes = types.filter((each) => (each === type ? isTicked : has(each)));
      typed();
    }),
  ]);
  const choose = () => {
    element.replaceChildren(
      el("fieldset", {}, el("legend", {}, "For which videos?"), everyRow, ...boxes.map(([, , row]) => row)),
    );
    every.focus();
  };
  element.append(
    el(
      "div",
      { className: "row" },
      said,
      button("chip", "Change", choose, { ariaLabel: "Change which videos it’s for" }),
    ),
  );
  const show = () => {
    said.textContent = draft.videoTypes.length ? videoTypesLine(draft.videoTypes, draft.choice) : "For every video";
    every.checked = !draft.videoTypes.length;
    for (const [type, input] of boxes) input.checked = has(type);
  };
  return { element, show };
}

function howItIsMade(draft, typed) {
  const guide = el("textarea", {
    rows: 8,
    maxLength: GUIDE_LENGTH,
    value: draft.guide,
    ariaLabel: "How it’s made",
    placeholder: "What one sees, when it works, the steps, and what to change for each video",
  });
  guide.oninput = () => {
    draft.guide = guide.value;
    typed();
  };
  const needed = el("p", { className: "soft small" }, "Say how it’s made, so that Claude can make it again.");
  const element = el("details", { id: "effect-guide" }, el("summary", {}, "How it’s made"), needed, guide);
  return {
    element,
    ask: (isNeeded) => {
      needed.hidden = !isNeeded;
      if (isNeeded) element.open = true;
    },
  };
}

function removing(name, answer, setAskingToRemove) {
  const element = el("div", {});
  const remove = async () => {
    if (!(await whileBusy(element.querySelectorAll("button"), () => ask("/api/effects/forget", { effect: name })))) return;
    unsaved.delete(keyOf(name));
    say("");
    refreshNow();
    if (element.isConnected) closeSheet();
  };
  const start = () => {
    element.replaceChildren(button("link", "Remove my answer", confirm, { id: "effect-remove" }));
  };
  const confirm = () => {
    if (!answer.holds_more && !answer.is_own) return remove();
    const keep = () => {
      start();
      setAskingToRemove(false);
      $("effect-remove").focus();
    };
    setAskingToRemove(true);
    element.replaceChildren(
      el(
        "div",
        { className: "guess" },
        el("p", {}, `Remove your answer? ${alsoForgotten(answer)}`),
        el("div", { className: "row" }, button("go", "Remove", remove), button("plain", "Keep it", keep, { id: "effect-keep" })),
      ),
    );
    $("effect-keep").focus();
  };
  start();
  return element;
}

const listOfWords = new Intl.ListFormat("en-GB", { type: "conjunction" });
const inWords = (subjects) =>
  listOfWords.format(
    subjects.filter((each) => each in SUBJECTS).map((each) => IN_A_SENTENCE[each] ?? SUBJECTS[each].toLowerCase()),
  );
const inMidSentence = (words) => words.charAt(0).toLowerCase() + words.slice(1);

function madeOf({ form, parts }) {
  if (!form || !parts.length) return null;
  if (parts.length === 1) return `Made with ${parts[0]}.`;
  return form === "stacked"
    ? `Several effects at once: ${listOfWords.format(parts)}.`
    : `Several effects, one after another: ${parts.join(", then ")}.`;
}

function about(effect) {
  const { suits, wrong_on: wrongOn, not_because: because, transition_types: types } = effect;
  const made = madeOf(effect);
  const goodFor = suits.includes("anything") ? "anything you film" : inWords(suits);
  const marks = [...new Set([...types.map((type) => TRANSITION_WORDS[type]), ...tagsOf(effect).map((tag) => TAG_WORDS[tag])])];
  return el(
    "div",
    { className: "effect-about" },
    goodFor && el("p", { className: "soft small" }, `Good for ${goodFor}.`),
    wrongOn.length > 0 &&
      el("p", { className: "soft small" }, `Not for ${inWords(wrongOn)}: ${inMidSentence(because)}.`),
    made && el("p", { className: "soft small" }, made),
    marks.length > 0 &&
      el("ul", { className: "row", ariaLabel: "Tags" }, ...marks.map((words) => el("li", {}, words))),
  );
}
