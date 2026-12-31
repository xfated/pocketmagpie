import { openAdd } from "./add.js";
import { makeDraft } from "./changes.js";
import { colourPart } from "./colour-choices.js";
import { $, ask, button, change, draw, el, keepTyping, named } from "./common.js";
import { STARTING_IDEAS, hasWordsToBringBack, wishAfterBringingBack, wishAfterTapping } from "./starting-ideas.js";
import { talkIsWorking } from "./talk.js";

const DIRECTORS = [
  ["story_first", "Highlights director", "Your best moments, building up to a big one. Special transitions where they count most."],
  [
    "editing_first",
    "Cinematic director",
    "The editing is the star. Every place turns into the next in a surprising way. Best with steady shots of places, such as buildings or harbours.",
  ],
  ["movie", "Movie director", "You choose the story first. Claude suggests some from your clips, then makes a short film or a music video."],
  [
    "ad",
    "TV ad director",
    "It picks one star from your clips: a person, a place, a meal or something you made. As bold as a great TV ad, but never pushy. It may add a few big words.",
  ],
  [
    "calm_film",
    "Calm film director",
    "Your most beautiful shots are the star. Matching colours and mostly simple cuts. Best when you held your phone still.",
  ],
];
const LENGTHS = [10, 15, 20, 30, 45, 60].map((seconds) => `${seconds} seconds`);
const MOOD_LENGTH = 1000;
const PARTS = [
  ["mood", wordsPart],
  ["director", directorPart],
  [null, materialPart],
  ["length", lengthPart],
  ["colours", colourPart],
  ["guiding_light", lightPart],
];

const pending = new Map();
const underway = new Set();
let saved = null;
let saving = Promise.resolve();
let asked = 0;
let staleUpTo = 0;
let view = null;

export async function refresh() {
  const mine = ++asked;
  const found = await ask("/api/wishes");
  if (!found) return false;
  if (mine <= staleUpTo) return true;
  staleUpTo = mine - 1;
  saved = found;
  view ??= build();
  show();
  return true;
}

const shownWishes = () => ({
  ...saved,
  ...Object.fromEntries([...pending].map(([field, { value }]) => [field, value])),
});

function save(field, value) {
  if (pending.get(field)?.value === value) return pending.get(field).done;
  const mine = { value };
  pending.set(field, mine);
  const done = saving.then(async () => {
    const kept = await change("/api/wishes", { [field]: value });
    if (kept) {
      staleUpTo = asked;
      saved[field] = value;
    }
    if (pending.get(field) === mine) pending.delete(field);
    underway.delete(done);
    view.words.saved(field, value, Boolean(kept));
    show();
    return Boolean(kept);
  });
  mine.done = done;
  saving = done;
  underway.add(done);
  show();
  return done;
}

async function everythingSaved() {
  view.words.save();
  const results = await Promise.all(underway);
  return results.every(Boolean);
}

function wordsPart({ save }) {
  const box = el("textarea", {
    id: "wish-words",
    rows: 4,
    maxLength: MOOD_LENGTH,
    placeholder: "Such as: calm, lots of sea, end on the sunset",
  });
  const chips = el("div", { className: "row", role: "group", ariaLabel: "Ideas to start from" });
  const back = button("link", "Bring my words back", () => bringBack(), { id: "wish-back" });
  const more = button("link", "See other ideas", () => unfold(), { id: "wish-more" });
  const typed = { value: "" };
  const replaced = { value: "" };
  const keptTyped = keepTyping(typed, "wish-words");
  const keptReplaced = keepTyping(replaced, "wish-replaced");
  [typed.value = ""] = keptTyped.kept();
  [replaced.value = ""] = keptReplaced.kept();
  let unsaved = typed.value !== "";
  let folded = null;
  box.value = typed.value;

  const wishes = () => ({ wish: box.value, replaced: replaced.value });

  function keep() {
    typed.value = unsaved ? box.value : "";
    keptTyped.save();
    keptReplaced.save();
  }

  function unfold() {
    folded = false;
    mark();
    chips.querySelector("button").focus();
  }

  function mark() {
    chips.hidden = folded;
    more.hidden = !folded;
    back.hidden = folded || !hasWordsToBringBack(wishes());
    for (const chip of chips.children) chip.ariaPressed = String(chip.dataset.words === box.value);
  }

  function saveWords() {
    if (unsaved) save("mood", box.value.trim());
  }

  function write({ wish, replaced: own }) {
    box.value = wish;
    replaced.value = own;
    unsaved = true;
    keep();
    mark();
    saveWords();
  }

  function bringBack() {
    write(wishAfterBringingBack(wishes()));
    chips.querySelector("button").focus();
  }

  chips.append(
    ...STARTING_IDEAS.map(([name, words]) => {
      const chip = button("chip", name, () => write(wishAfterTapping(wishes(), words)), { id: `wish-idea-${name}` });
      chip.dataset.words = words;
      return chip;
    }),
  );
  box.oninput = () => {
    unsaved = true;
    keep();
    mark();
  };
  box.onblur = saveWords;

  return {
    node: el(
      "div",
      { className: "wish-words" },
      el("label", { htmlFor: box.id, className: "wish-title" }, "What should it feel like?"),
      chips,
      more,
      back,
      box,
    ),
    save: saveWords,
    saved(field, value, kept) {
      if (field !== "mood" || !kept || box.value.trim() !== value) return;
      unsaved = false;
      keep();
    },
    show({ mood }) {
      folded ??= Boolean(mood) && !replaced.value;
      if (!unsaved && document.activeElement !== box && box.value !== mood) box.value = mood;
      mark();
    },
  };
}

function directorPart({ save }) {
  const cards = DIRECTORS.map(([value, name, description]) => {
    const radio = el("input", {
      type: "radio",
      name: "director",
      value,
      id: `wish-director-${value}`,
      onchange: () => save("director", value),
    });
    return el("label", { className: "director" }, radio, el("b", {}, name), el("span", { className: "soft" }, description));
  });
  return {
    node: el(
      "fieldset",
      { className: "directors" },
      el("legend", { className: "wish-title" }, "Choose your director"),
      el("p", { className: "soft" }, "They turn your idea into the video."),
      el("div", { className: "director-cards" }, ...cards),
    ),
    show({ director }) {
      for (const card of cards) card.control.checked = card.control.value === director;
    },
  };
}

function materialPart() {
  const words = el("p");
  return {
    node: el("div", { className: "material" }, words, button("plain", "Add or change", () => openAdd(), { id: "wish-add" })),
    show({ song, inspo }) {
      const shown = (name) => (name ? named(name) : "none yet");
      words.textContent = `Song: ${shown(song)}. Inspo: ${shown(inspo)}.`;
    },
  };
}

function lengthPart({ save }) {
  const select = el("select", { id: "wish-length", onchange: () => save("length", select.value) });
  return {
    node: el("div", { className: "length" }, el("label", { htmlFor: select.id, className: "wish-title" }, "Length"), select),
    show({ length }) {
      const others = length && !LENGTHS.includes(length) ? [length] : [];
      draw(select, others, () => [
        el("option", { value: "" }, "Claude picks"),
        ...[...LENGTHS, ...others].map((each) => el("option", { value: each }, each)),
      ]);
      select.value = length;
    },
  };
}

function lightPart({ save }) {
  const box = el("input", { type: "checkbox", id: "wish-light", onchange: () => save("guiding_light", box.checked) });
  box.setAttribute("aria-describedby", "wish-light-words");
  return {
    node: el(
      "div",
      {},
      el("label", { className: "check-row wish-title" }, box, "Light that guides the eye"),
      el(
        "p",
        { id: "wish-light-words", className: "soft" },
        "Claude softly brightens what matters in a shot and dims the rest, where that helps.",
      ),
    ),
    show({ guiding_light }) {
      box.checked = guiding_light;
    },
  };
}

function build() {
  const parts = PARTS.map(([field, part]) => ({ field, ...part({ save }) }));
  const notes = parts.map(() => el("p", { className: "not-yet small", hidden: true }));
  let making = false;
  const make = button(
    "go",
    "",
    async (event) => {
      making = true;
      await makeDraft(event, everythingSaved);
      making = false;
      show();
    },
    { id: "wish-make" },
  );
  const beside = el("p", { className: "soft", role: "status" });
  const watch = el("a", { className: "link", href: "#watch" }, "Watch your draft");
  const ideas = el("a", { className: "link", href: "#ideas" }, "Or see a few ideas first");
  $("wishes").replaceChildren(
    el("h1", {}, "Your idea"),
    ...parts.map((part, at) => el("section", {}, part.node, notes[at])),
    el("div", { className: "make" }, make, watch, beside, ideas),
  );
  return { words: parts[0], parts, notes, make, beside, watch, ideas, isMaking: () => making };
}

function show() {
  const shown = shownWishes();
  const { parts, notes, make, beside, watch, ideas } = view;
  const working = talkIsWorking();
  const nothingNew = shown.has_cut && !shown.waiting.length && !pending.size;
  const label = shown.has_cut ? `Make draft ${shown.next_draft}` : "Make my video";
  for (const part of parts) part.show(shown);

  make.hidden = nothingNew;
  make.textContent = label;
  if (!view.isMaking()) make.disabled = working || !shown.clips;
  watch.hidden = !nothingNew;
  ideas.hidden = shown.has_cut;
  beside.textContent = working
    ? "Claude is working. You can still change things here."
    : shown.clips || nothingNew
      ? ""
      : "Your clips are still getting ready.";

  const missing = shown.has_cut ? "Not in your draft yet." : "Claude doesn’t have this yet.";
  const next = working ? "Claude picks it up at its next step." : `Press ${label} to bring it in.`;
  let first = true;
  notes.forEach((note, at) => {
    note.hidden = !shown.waiting.includes(parts[at].field);
    if (note.hidden) return;
    const words = first ? `${missing} ${next}` : missing;
    if (note.textContent !== words) note.textContent = words;
    first = false;
  });
}
