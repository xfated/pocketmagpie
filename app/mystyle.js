import { $, APP_STOPPED, ask, button, clock, draw, el, icon, inShownPlace, longDate, named, prefersStillness, refreshNow, say, span, UNEXPECTED, whileBusy } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { listUsed, showUsed } from "./used-songs.js";

const NOTE_LENGTH = 300;
const GROUPS = [
  ["like", "You like"],
  ["dislike", "You don’t like"],
  ["habit", "You always do"],
];
let latest = 0;
let parts = null;
let opened = null;
const unsaved = new Map();

export async function refresh(folders) {
  const mine = ++latest;
  const [found, songs] = await Promise.all([ask("/api/taste"), listUsed()]);
  if (!found && !songs) return false;
  if (mine !== latest) return true;
  parts ??= build();
  showUsed(parts.songs, songs, Boolean(folders.folder));
  if (!found) return false;
  const { about, unsure, taste, kept, techniques, samples } = found;
  draw(parts.about, about, () => [
    el("p", { className: "lead" }, about || "Claude hasn’t summed up your style yet. It fills in as you say what you like."),
  ]);
  draw(parts.unsure, unsure, () => unsure.map(guess));
  draw(parts.likes, taste, () => GROUPS.map(([kind, title]) => group(kind, title, taste)));
  draw(parts.kept, [kept, Boolean(folders.folder)], () => [keptList(kept, folders.folder)]);
  draw(parts.looks, techniques, () => [lookList(techniques)]);
  draw(parts.samples, samples, () => [sampleList(samples)]);
  refreshSheet(found);
  const samplesShown = $("style-samples");
  if (samplesShown.open) makeSamples(samplesShown);
  return true;
}

async function send(path, what) {
  const done = await ask(path, what);
  if (!done) return false;
  say("");
  refreshNow();
  return true;
}

function build() {
  const slot = (className) => el("div", { className });
  const made = {
    about: slot(),
    unsure: slot("guesses"),
    likes: slot("likes"),
    kept: slot(),
    looks: slot(),
    songs: slot(),
    samples: slot(),
  };
  const folded = (id, title, ...children) => el("details", { id }, el("summary", {}, title), ...children);
  const samples = folded(
    "style-samples",
    "Transitions and effects",
    el("p", { className: "soft" }, "Every built-in one, with a short sample to play."),
    made.samples,
  );
  samples.ontoggle = () => {
    for (const slot of samples.querySelectorAll("[data-failed]")) delete slot.dataset.failed;
    if (samples.open) makeSamples(samples);
  };
  $("style").replaceChildren(
    el("div", {}, el("h1", {}, "What Claude thinks you like"), made.about),
    made.unsure,
    made.likes,
    adding(),
    folded("style-kept", "Kept for this trip", made.kept),
    folded("style-looks", "Looks to use again", made.looks),
    folded("style-songs", "Songs you’ve used", made.songs),
    samples,
  );
  return made;
}

function guess({ id, question }) {
  const answer = (yes, target) =>
    whileBusy(target.parentElement.querySelectorAll("button"), () => send("/api/taste/answer", { id, yes }));
  return el(
    "section",
    { className: "guess" },
    el("p", {}, el("b", {}, "Claude isn’t sure: "), question),
    el(
      "div",
      { className: "row" },
      button("plain", "Yes", ({ target }) => answer(true, target), { id: `yes-${id}` }),
      button("plain", "Not really", ({ target }) => answer(false, target), { id: `no-${id}` }),
    ),
  );
}

const by = (actor) => (actor === "claude" ? "Claude" : "you");

function learned({ by: actor, source, at, changed_at, changed_by }) {
  const answered = source === "answered question";
  const who = actor === "claude" ? "Claude noted this" : "You added this";
  const first = `${answered ? "You said yes when Claude asked" : who}, ${longDate(at)}`;
  return [
    first,
    !answered && source && `From: ${source}`,
    changed_at && `Changed by ${by(changed_by)}, ${longDate(changed_at)}`,
  ]
    .filter(Boolean)
    .join(". ");
}

function group(kind, title, taste) {
  const notes = taste.filter((note) => note.kind === kind);
  const rows = notes.map((note) =>
    el(
      "li",
      {},
      el(
        "button",
        { type: "button", id: `note-${note.id}`, onclick: () => openNote(note) },
        el("span", {}, el("b", {}, note.text), el("small", {}, learned(note))),
      ),
    ),
  );
  return el(
    "section",
    {},
    el("h3", {}, title),
    notes.length ? el("ul", { className: "list words" }, ...rows) : el("p", { className: "soft" }, "Nothing yet."),
  );
}

function adding() {
  const words = el("input", {
    id: "style-new",
    maxLength: NOTE_LENGTH,
    autocomplete: "off",
    placeholder: "Something you like, or don’t",
    ariaLabel: "Something you like, or don’t",
  });
  const add = async (kind) => {
    const text = words.value.trim();
    if (!text) return words.focus();
    const added = await whileBusy(buttons, () => send("/api/taste/add", { kind, topic: "other", text }));
    if (added && words.value.trim() === text) words.value = "";
  };
  const buttons = [
    button("plain", "I like this", () => add("like")),
    button("plain", "I don’t like this", () => add("dislike")),
  ];
  const onsubmit = (event) => {
    event.preventDefault();
    if (words.value.trim()) buttons[0].focus();
  };
  return el("form", { className: "teach", onsubmit }, words, el("div", { className: "row" }, ...buttons));
}

function openNote(note) {
  const words = el("input", {
    id: "style-words",
    value: unsaved.get(note.id) ?? note.text,
    maxLength: NOTE_LENGTH,
    required: true,
    autocomplete: "off",
    ariaLabel: "In your words",
  });
  words.oninput = () => unsaved.set(note.id, words.value);
  opened = { name: `note:${note.id}`, words };
  drawNote(note);
}

function drawNote(note) {
  const { words } = opened;
  openSheet(opened.name, "Did Claude get this right?", note, () => {
    const save = async (event) => {
      event.preventDefault();
      const { id, kind, topic } = note;
      const text = words.value.trim();
      if (!text) return words.focus();
      const sent = words.value;
      if (!(await send("/api/taste/edit", { id, kind, topic, text })) || words.value !== sent) return;
      unsaved.delete(id);
      closeSheet();
    };
    const forget = async () => {
      if (!(await send("/api/taste/remove", { id: note.id }))) return;
      unsaved.delete(note.id);
      closeSheet();
    };
    return [
      el("p", { className: "soft" }, `${GROUPS.find(([kind]) => kind === note.kind)[1]}. ${learned(note)}`),
      el(
        "form",
        { className: "more", onsubmit: save },
        el("div", { className: "say" }, words),
        el(
          "div",
          { className: "row" },
          el("button", { className: "go" }, "Save"),
          button("plain", "Forget this", forget),
        ),
      ),
    ];
  });
}

function keptList(kept, folder) {
  if (!folder) return el("p", { className: "soft" }, "Open a trip to see what is kept for it.");
  if (!kept.length) return el("p", { className: "soft" }, "Nothing is kept just for this trip.");
  return el("ul", { className: "lines" }, ...kept.map(keptRow));
}

function keptRow({ id, text, start, end }) {
  const stop = ({ target }) =>
    whileBusy([target], () => send("/api/comment/keep", inShownPlace({ id, keep: false })));
  const when = end === null ? clock(start) : span(start, end);
  return el(
    "li",
    { className: "kept" },
    el("p", {}, text, el("small", { className: "soft" }, ` At ${when}`)),
    button("plain", "Stop keeping", stop, { id: `keep-${id}` }),
  );
}

function lookList(looks) {
  if (!looks.length) {
    return el("p", { className: "soft" }, "None yet. When you love a part of a draft, ask Claude to save its look.");
  }
  return el(
    "ul",
    { className: "list" },
    ...looks.map((look) =>
      el(
        "li",
        {},
        el(
          "button",
          { type: "button", id: `look-${look.name}`, onclick: () => openLook(look) },
          el("span", { className: "thumb" }, icon("play")),
          el("span", {}, el("b", {}, named(look.name)), el("small", {}, look.about)),
        ),
      ),
    ),
  );
}

function openLook(look) {
  const video = el("video", {
    src: `/technique/${encodeURIComponent(look.name)}`,
    controls: true,
    autoplay: !prefersStillness(),
    loop: true,
    playsInline: true,
    className: "example",
  });
  opened = { name: `look:${look.name}`, video, asking: false };
  drawLook(look);
}

function drawLook(look) {
  const { video, asking } = opened;
  const askToDelete = (asks) => {
    opened.asking = asks;
    drawLook(look);
    $(asks ? "look-keep" : "look-delete").focus();
  };
  const remove = async () => {
    if (await send("/api/technique/remove", { name: look.name })) closeSheet();
  };
  openSheet(opened.name, named(look.name), [look, asking], () => [
    video,
    el("p", {}, look.about),
    el("p", { className: "soft small" }, `Saved by ${by(look.by)}, ${longDate(look.at)}`),
    asking
      ? el(
          "div",
          { className: "guess" },
          el("p", {}, "Delete this look? It can’t be brought back."),
          el(
            "div",
            { className: "row" },
            button("go", "Delete", remove),
            button("plain", "Keep it", () => askToDelete(false), { id: "look-keep" }),
          ),
        )
      : button("link", "Delete this look", () => askToDelete(true), { id: "look-delete" }),
  ]);
}

function refreshSheet({ taste, techniques }) {
  const name = openedSheet();
  if (!name || name !== opened?.name) return;
  const note = taste.find(({ id }) => name === `note:${id}`);
  const look = techniques.find((each) => name === `look:${each.name}`);
  if (note) drawNote(note);
  else if (look) drawLook(look);
  else closeSheet();
}

function sampleList(samples) {
  return el(
    "ul",
    { className: "samples" },
    ...samples.map(({ name, description }) =>
      el(
        "li",
        {},
        el("b", {}, named(name)),
        el("p", { className: "soft small" }, description),
        el("p", { className: "soft small slot", sample: name }),
      ),
    ),
  );
}

let makingSamples = false;

async function makeSamples(section) {
  if (makingSamples) return;
  makingSamples = true;
  try {
    for (const slot of section.querySelectorAll("p.slot:not([data-failed])")) {
      if (!section.open || !slot.isConnected || section.closest("main").hidden) return;
      await showSample(slot);
    }
  } finally {
    makingSamples = false;
  }
}

async function showSample(slot) {
  const src = `/sample/${encodeURIComponent(slot.sample)}`;
  slot.textContent = "Making the sample…";
  const answer = await fetch(src).catch(() => null);
  if (answer?.ok) {
    await answer.body?.cancel().catch(() => {});
    slot.replaceWith(el("video", { src, controls: true, loop: true, muted: true, playsInline: true, className: "example" }));
    return;
  }
  const { error } = (await answer?.json().catch(() => null)) ?? {};
  slot.dataset.failed = "yes";
  slot.textContent = answer ? (error ?? UNEXPECTED) : APP_STOPPED;
}
