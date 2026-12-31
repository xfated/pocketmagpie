import { openAdd } from "./add.js";
import { changesWaiting, makeDraft, readScenes } from "./changes.js";
import { colourPart } from "./colour-choices.js";
import { $, answerOf, ask, button, draw, el, inShownPlace, keepTyping, named, refreshNow } from "./common.js";
import { storyHolds, storyPart } from "./story.js";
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
  [["mood"], wordsPart],
  [["director"], directorPart],
  [["story"], storyPart],
  [["song", "inspo"], materialPart],
  [["length"], lengthPart],
  [["colours"], colourPart],
  [["guiding_light"], lightPart],
];

const pending = new Map();
const refused = new Map();
let blocked = "";
let scenes = null;
let saved = null;
let saving = Promise.resolve();
let asked = 0;
let staleUpTo = 0;
let view = null;

export async function refresh() {
  const mine = ++asked;
  const [found, foundScenes] = await Promise.all([ask("/api/wishes"), readScenes()]);
  if (!found || !foundScenes) return false;
  if (mine <= staleUpTo) return true;
  staleUpTo = mine - 1;
  saved = found;
  scenes = foundScenes;
  for (const [field, { kept }] of pending) if (kept) pending.delete(field);
  if (view) show();
  else {
    view = build();
    show();
    view.words.save();
  }
  return true;
}

const shownWishes = () => ({
  ...saved,
  ...Object.fromEntries([...pending].map(([field, { value }]) => [field, value])),
});

function save(field, value) {
  if (pending.get(field)?.value === value) return pending.get(field).done;
  const mine = { value, kept: false };
  pending.set(field, mine);
  refused.delete(field);
  blocked = "";
  mine.done = saving.then(async () => {
    const { error = "" } = await answerOf("/api/wishes", inShownPlace({ [field]: value }));
    const latest = pending.get(field) === mine;
    if (error) {
      if (latest) {
        pending.delete(field);
        refused.set(field, error);
      }
    } else {
      mine.kept = true;
      staleUpTo = asked;
      saved[field] = value;
      refreshNow();
    }
    view.words.saved(field, value, !error);
    show();
    return error;
  });
  saving = mine.done;
  show();
  return mine.done;
}

async function everythingSaved() {
  view.words.save();
  const errors = await Promise.all([...pending.values()].map(({ done }) => done));
  blocked = errors.find(Boolean) ?? "";
  show();
  return !blocked;
}

function wordsPart({ save, changed }) {
  const box = el("textarea", {
    id: "wish-words",
    rows: 4,
    maxLength: MOOD_LENGTH,
    placeholder: "Such as: calm, lots of sea, end on the sunset",
  });
  const chips = el("div", { className: "row", role: "group", ariaLabel: "Ideas to start from" });
  const back = button("link", "Bring my words back", () => bringBack(), { id: "wish-back" });
  const more = button("link", "See other ideas", () => unfold(), { id: "wish-more" });
  const marker = { value: "" };
  const replaced = { value: "" };
  const keptTyped = keepTyping(marker, "wish-words");
  const keptReplaced = keepTyping(replaced, "wish-replaced");
  const [wasUnsaved = "", typed = ""] = keptTyped.kept();
  [replaced.value = ""] = keptReplaced.kept();
  let unsaved = Boolean(wasUnsaved);
  let folded = null;
  box.value = typed;

  const wishes = () => ({ wish: box.value, replaced: replaced.value });

  function keep() {
    marker.value = unsaved ? "unsaved" : "";
    keptTyped.save(box.value);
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
    changed();
  };
  box.onblur = saveWords;

  return {
    control: box,
    unsaved: (mood) => unsaved && box.value.trim() !== mood,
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
  const intro = el("p", { className: "soft" }, "They turn your idea into the video.");
  const fieldset = el(
    "fieldset",
    { className: "directors" },
    el("legend", { className: "wish-title" }, "Choose your director"),
    intro,
    el("div", { className: "director-cards" }, ...cards),
  );
  return {
    control: fieldset,
    noteAfter: intro,
    node: fieldset,
    show({ director }) {
      for (const card of cards) card.control.checked = card.control.value === director;
    },
  };
}

function materialPart() {
  const words = el("p");
  const add = button("plain", "Add or change", () => openAdd(undefined, { songAndInspo: true }), { id: "wish-add" });
  return {
    control: add,
    node: el("div", { className: "material" }, words, add),
    show({ song, inspo }) {
      const shown = (name) => (name ? named(name) : "none yet");
      words.textContent = `Song: ${shown(song)}. Inspo: ${shown(inspo)}.`;
    },
  };
}

function lengthPart({ save }) {
  const select = el("select", { id: "wish-length", onchange: () => save("length", select.value) });
  return {
    control: select,
    node: el("div", { className: "length" }, el("label", { htmlFor: select.id, className: "wish-title" }, "Length"), select),
    show({ length, length_before }) {
      const others = [...new Set([length, length_before])].filter((each) => each && !LENGTHS.includes(each));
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
  return {
    control: box,
    describedBy: "wish-light-words",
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
  const parts = PARTS.map(([fields, part]) => ({ fields, ...part({ save, changed: show }) }));
  const sections = parts.map((part) => {
    const [name] = part.fields;
    const note = el("p", { id: `wish-note-${name}`, className: "not-yet small", hidden: true });
    const refusal = el("p", { id: `wish-refused-${name}`, className: "warning small", role: "alert", hidden: true });
    const section = el("section", {}, part.node, refusal);
    if (part.noteAfter) part.noteAfter.after(note);
    else section.append(note);
    return { note, refusal, section };
  });
  const make = button(
    "go",
    "",
    async (event) => {
      view.making = true;
      await makeDraft(event, everythingSaved);
      view.making = false;
      show();
    },
    { id: "wish-make", onmousedown: (event) => event.preventDefault() },
  );
  const beside = el("p", { role: "status" });
  const watch = el("a", { className: "link", href: "#watch" }, "Watch your draft");
  const ideas = el("a", { className: "link", href: "#ideas" }, "Or see a few ideas first");
  $("wishes").replaceChildren(
    el("div", {}, el("h1", {}, "Your idea"), el("p", { className: "soft" }, "Change what you like. Claude picks the rest.")),
    ...sections.map(({ section }) => section),
    el("div", { className: "make" }, make, watch, beside, ideas),
  );
  return { words: parts[0], parts, sections, make, beside, watch, ideas, making: false };
}

function describe(control, ...elements) {
  const ids = elements.filter(Boolean).join(" ");
  if (ids) control.setAttribute("aria-describedby", ids);
  else control.removeAttribute("aria-describedby");
}

function sayUnder(place, words) {
  place.hidden = !words;
  if (place.textContent !== words) place.textContent = words;
}

function show() {
  const shown = shownWishes();
  const { words, parts, sections, make, beside, watch, ideas } = view;
  const working = talkIsWorking();
  for (const part of parts) part.show(shown);
  const nothingNew =
    shown.has_cut && !shown.waiting.length && !pending.size && !words.unsaved(saved.mood) && !changesWaiting(scenes);
  const label = shown.has_cut ? `Make draft ${shown.next_draft}` : "Make my video";

  const held = nothingNew ? "" : storyHolds(shown);
  make.hidden = nothingNew;
  make.textContent = label;
  if (!view.making) make.disabled = working || !shown.clips || Boolean(held);
  watch.hidden = !nothingNew;
  ideas.hidden = shown.has_cut;
  beside.className = blocked ? "warning" : "soft";
  beside.textContent =
    blocked ||
    held ||
    (working
      ? "Claude is working. You can still change things here."
      : shown.clips || nothingNew
        ? ""
        : "Your clips are still getting ready.");

  const missing = shown.has_cut ? "Not in your draft yet." : "Claude doesn’t have this yet.";
  const next = working ? "Claude picks it up at its next step." : `Press ${label} to bring it in.`;
  let first = true;
  sections.forEach(({ note, refusal }, at) => {
    const { fields, control, describedBy, quiet } = parts[at];
    const waits = !quiet?.(shown) && fields.some((field) => shown.waiting.includes(field));
    sayUnder(note, waits ? (first ? `${missing} ${next}` : missing) : "");
    note.classList.toggle("first", waits && first);
    note.classList.toggle("soft", waits && !first);
    if (waits) first = false;
    sayUnder(refusal, fields.map((field) => refused.get(field)).find(Boolean) ?? "");
    describe(control, describedBy, waits && note.id, !refusal.hidden && refusal.id);
  });
}
