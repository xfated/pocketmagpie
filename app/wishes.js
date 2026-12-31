import { openAdd } from "./add.js";
import { countByHand, makingByHand, problemByHand } from "./by-hand.js";
import { changesWaiting, makeDraft, readScenes, whoIsFirst } from "./changes.js";
import { colourPart } from "./colour-choices.js";
import { $, answerOf, ask, button, draw, el, inShownPlace, keepTyping, named, refreshNow, sayUnder } from "./common.js";
import { storyPart } from "./story.js";
import { STARTING_IDEAS, hasWordsToBringBack, wishAfterBringingBack, wishAfterTapping } from "./starting-ideas.js";
import { talkIsWorking } from "./talk.js";

const DIRECTORS = [
  ["story_first", "Highlights director", "Your best moments, building up to a big one. Special transitions where they count most."],
  [
    "editing_first",
    "Flashy edit director",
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
    "Cinematic director",
    "Calm, like a film. Your most beautiful shots are the star, with matching colours and mostly simple cuts. Best when you held your phone still.",
  ],
];
const LENGTHS = [10, 15, 20, 30, 45, 60].map((seconds) => `${seconds} seconds`);
const MOOD_LENGTH = 1000;
const LONGEST_LENGTH_THAT_FITS = 20;
const PARTS = [
  [["mood"], "What should it feel like?", wordsPart],
  [["director"], "Choose your director", directorPart],
  [["story"], "Your story", storyPart],
  [["song", "inspo"], "Song and inspo", materialPart],
  [["length"], "Length", lengthPart],
  [["colours"], "Colours", colourPart],
  [["guiding_light"], "Light that guides the eye", lightPart],
];

const pending = new Map();
const refused = new Map();
let blockedField = "";
let scenes = null;
let saved = null;
let saving = Promise.resolve();
let asked = 0;
let staleUpTo = 0;
let view = null;
let arriving = true;

window.addEventListener("hashchange", () => (arriving = true));

export async function refresh() {
  const mine = ++asked;
  const [found, foundScenes] = await Promise.all([ask("/api/wishes"), readScenes()]);
  if (!found || !foundScenes) return false;
  if (mine <= staleUpTo) return true;
  staleUpTo = mine - 1;
  saved = found;
  scenes = foundScenes;
  for (const [field, { unreachable }] of refused) if (unreachable) refused.delete(field);
  for (const [field, { kept }] of pending) if (kept) pending.delete(field);
  if (view) show();
  else {
    view = build();
    show();
    view.words.save();
  }
  if (arriving) {
    arriving = false;
    for (const part of view.parts) part.arrive?.(saved);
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
  blockedField = "";
  mine.done = saving.then(async () => {
    const { error = "", unreachable } = await answerOf("/api/wishes", inShownPlace({ [field]: value }));
    const latest = pending.get(field) === mine;
    if (error) {
      if (latest) {
        pending.delete(field);
        refused.set(field, { error, unreachable });
        staleUpTo = asked;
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
  const failed = await Promise.all([...pending].map(async ([field, { done }]) => (await done) && field));
  blockedField = failed.find(Boolean) ?? "";
  show();
  if (blockedField) view.beside.scrollIntoView({ block: "nearest" });
  return !blockedField;
}

function wordsPart({ save, changed, title }) {
  const box = el("textarea", {
    id: "wish-words",
    rows: 4,
    maxLength: MOOD_LENGTH,
    placeholder: "Such as: calm, lots of sea, end on the sunset",
  });
  const chips = el("div", { className: "row", role: "group", ariaLabel: "Ideas to start from" });
  const back = button("link", "Bring my words back", () => bringBack(), { id: "wish-back" });
  const more = button("link", "Show starting points", () => unfold(), { id: "wish-more" });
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
      el("label", { htmlFor: box.id, className: "wish-title" }, title),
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

function directorPart({ save, title }) {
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
    el("legend", { className: "wish-title" }, title),
    intro,
    el("div", { className: "director-cards" }, ...cards),
  );
  return {
    control: fieldset,
    noteAfter: intro,
    node: fieldset,
    quiet: ({ story, has_cut }, storyUnderway) => !has_cut && Boolean(story?.id || story?.agreed || storyUnderway),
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
      const music = song ? `${named(song)}.` : "none yet. Claude will suggest some.";
      words.textContent = `Song: ${music} Inspo: ${shown(inspo)}.`;
    },
  };
}

function lengthPart({ save, title }) {
  const select = el("select", { id: "wish-length", onchange: () => save("length", select.value) });
  const whole = el("p", { className: "soft small", hidden: true });
  return {
    control: select,
    node: el("div", { className: "length" }, el("label", { htmlFor: select.id, className: "wish-title" }, title), select, whole),
    show({ length, length_before }) {
      const others = [...new Set([length, length_before])].filter((each) => each && !LENGTHS.includes(each));
      draw(select, others, () => [
        el("option", { value: "" }, "Claude picks"),
        ...[...LENGTHS, ...others].map((each) => el("option", { value: each }, each)),
      ]);
      select.value = length;
      whole.hidden = length.length <= LONGEST_LENGTH_THAT_FITS;
      whole.textContent = length;
    },
  };
}

function lightPart({ save, title }) {
  const box = el("input", { type: "checkbox", id: "wish-light", onchange: () => save("guiding_light", box.checked) });
  return {
    control: box,
    describedBy: "wish-light-words",
    node: el(
      "div",
      {},
      el("label", { className: "check-row wish-title" }, box, title),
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
  const parts = PARTS.map(([fields, title, part]) => ({ fields, title, ...part({ save, title, changed: show }) }));
  const sections = parts.map((part) => {
    const [name] = part.fields;
    const note = el("p", { id: `wish-note-${name}`, className: "not-yet small", hidden: true });
    const refusal = el("p", { id: `wish-refused-${name}`, className: "warning small", role: "alert", hidden: true });
    const section = el("section", {}, part.node);
    if (part.noteAfter) part.noteAfter.after(refusal, note);
    else section.append(refusal, note);
    part.holdRefusal?.(refusal);
    return { note, refusal, section };
  });
  const make = button(
    "go",
    "",
    async (event) => {
      view.making = true;
      await makeDraft(event, { ticksSaved: everythingSaved, redraw: show, onlyByHand: view.byHandOnly });
      view.making = false;
      show();
      if (document.activeElement === document.body) make.focus({ preventScroll: true });
    },
    { id: "wish-make", onmousedown: (event) => event.preventDefault() },
  );
  const beside = el("p", { role: "status" });
  const watch = el("a", { className: "link", href: "#watch" }, "Watch your draft");
  const ideas = el("a", { className: "link", href: "#ideas" }, "Or see a few ideas first");
  const announce = el("p", { id: "wish-announce", className: "unseen", ariaLive: "polite" });
  $("wishes").replaceChildren(
    el("div", {}, el("h1", {}, "Your idea"), el("p", { className: "soft" }, "Change what you like. Claude picks the rest.")),
    ...sections.map(({ section }) => section),
    el("div", { className: "make" }, make, watch, beside, ideas),
    announce,
  );
  return { words: parts[0], parts, sections, make, beside, watch, ideas, announce, noted: null, making: false };
}

function describe(control, ...elements) {
  const ids = elements.filter(Boolean).join(" ");
  if (ids) control.setAttribute("aria-describedby", ids);
  else control.removeAttribute("aria-describedby");
}

function announceNew(waiting) {
  const { announce, noted } = view;
  const fresh = noted ? waiting.filter(([title]) => !noted.includes(title)) : [];
  if (fresh.length) announce.textContent = fresh.map(([title, note]) => `${title}: ${note.textContent}`).join(" ");
  else if (!waiting.length) announce.textContent = "";
  view.noted = waiting.map(([title]) => title);
}

function show() {
  const shown = shownWishes();
  const { words, parts, sections, make, beside, watch, ideas } = view;
  const working = talkIsWorking();
  for (const part of parts) part.show(shown);
  const nothingNew =
    shown.has_cut && !shown.waiting.length && !pending.size && !words.unsaved(saved.mood) && !changesWaiting(scenes);
  const label = shown.has_cut ? `Make draft ${shown.next_draft}` : "Make my video";

  const held = nothingNew ? "" : (parts.map((part) => part.whyStoryHolds?.(shown)).find(Boolean) ?? "");
  make.hidden = nothingNew;
  make.textContent = label;
  const byHandOnly = Boolean(held) && countByHand() > 0;
  view.byHandOnly = byHandOnly;
  if (!view.making) make.disabled = working || !shown.clips || Boolean(held && !byHandOnly);
  watch.hidden = !nothingNew;
  const choosingStory = parts.some((part) => part.choosing?.(shown));
  ideas.hidden = shown.has_cut || Boolean(shown.story && (shown.story.id || held || working || choosingStory));
  const pressable = nothingNew || working || !shown.clips || held ? "" : label;
  for (const part of parts) part.canPress?.(pressable);
  if (!refused.has(blockedField)) blockedField = "";
  const blocker = parts.find(({ fields }) => fields.includes(blockedField));
  const byHand = makingByHand() || problemByHand();
  beside.className = blockedField || problemByHand() ? "warning" : "soft";
  beside.textContent = blocker
    ? `No draft yet. See what it says under “${blocker.title}”.`
    : byHand ||
      (byHandOnly
        ? whoIsFirst(scenes, 0, held)
        : held ||
          (working
            ? "Claude is working. You can still change things here."
            : shown.clips || nothingNew
              ? whoIsFirst(scenes)
              : "Your clips are still getting ready."));

  const missing = shown.has_cut ? "Not in your draft yet." : "Claude doesn’t have this yet.";
  const toPress = held ? "" : `Press ${label} to bring it in.`;
  const next = working ? "Claude picks it up at its next step." : toPress;
  let first = true;
  const waiting = [];
  const storyUnderway = parts.some((part) => part.underway?.(shown));
  const storySaysWhen = parts.some((part) => part.saysWhenToPress?.(shown));
  sections.forEach(({ note, refusal }, at) => {
    const { fields, title, control, describedBy, quiet } = parts[at];
    const waits = !quiet?.(shown, storyUnderway) && fields.some((field) => shown.waiting.includes(field));
    const alone = !first || (storySaysWhen && fields.includes("director"));
    sayUnder(note, waits ? (alone ? missing : `${missing} ${next}`.trim()) : "");
    note.classList.toggle("first", waits && first);
    note.classList.toggle("soft", waits && !first);
    if (waits) {
      first = false;
      waiting.push([title, note]);
    }
    const why = fields.map((field) => refused.get(field)).find(Boolean)?.error ?? "";
    if (sayUnder(refusal, why) && fields[0] !== "mood") refusal.scrollIntoView({ block: "nearest" });
    describe(control, describedBy, waits && note.id, !refusal.hidden && refusal.id);
  });
  announceNew(waiting);
}
