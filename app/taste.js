import { $, APP_STOPPED, ask, day, draw, el, named, say, seconds, shownFolder, UNEXPECTED, who } from "./common.js";

const NOTE_LENGTH = 300;

export const refresh = () => load(false);

function beingEdited() {
  const page = $("taste");
  const field = document.activeElement;
  const focused = page.contains(field) && field.matches("input, select");
  const adding = page.querySelector("section form input")?.value;
  return focused || Boolean(adding) || page.querySelector("li form") !== null;
}

async function load(force) {
  const found = await ask("/api/taste");
  if (!found) return false;
  if (!force && beingEdited()) return true;
  const { taste, kinds, topics, kept, techniques, samples } = found;
  draw($("taste"), found, () => {
    const used = topics.filter((topic) => taste.some((note) => note.topic === topic));
    return [
      adding(kinds, topics),
      ...used.map((topic) =>
        el(
          "section",
          { className: "card" },
          el("h2", {}, topic),
          el(
            "ul",
            { className: "rows" },
            ...taste.filter((note) => note.topic === topic).map((note) => noteRow(note, kinds, topics)),
          ),
        ),
      ),
      techniquesCard(techniques),
      samplesCard("transition", "Built-in transitions", samples),
      samplesCard("effect", "Built-in effects", samples),
      keptCard(kept),
    ];
  });
  return true;
}

async function change(path, details) {
  if (await ask(path, details)) {
    say("");
    load(true);
  }
}

const choice = (label, options, value) => {
  const select = el("select", { ariaLabel: label }, ...options.map((name) => el("option", { value: name }, name)));
  select.value = value;
  return select;
};

function noteForm(note, kinds, topics, button, send, ...more) {
  const text = el("input", {
    ariaLabel: "Text",
    maxLength: NOTE_LENGTH,
    autocomplete: "off",
    required: true,
    value: note.text,
    placeholder: "One idea, such as: slow cuts on calm scenes",
  });
  const kind = choice("Kind", kinds, note.kind);
  const topic = choice("Topic", topics, note.topic);
  const submit = (event) => {
    event.preventDefault();
    send({ text: text.value, kind: kind.value, topic: topic.value });
  };
  return el(
    "form",
    { className: "work", onsubmit: submit },
    text,
    kind,
    topic,
    el("button", { className: "main" }, button),
    ...more,
  );
}

function adding(kinds, topics) {
  const blank = { text: "", kind: kinds[0], topic: "other" };
  return el(
    "section",
    { className: "card" },
    el("h2", {}, "Add a taste note"),
    noteForm(blank, kinds, topics, "Add", (fields) => change("/api/taste/add", fields)),
  );
}

function noteRow(note, kinds, topics) {
  const row = el("li", {});
  const show = () => row.replaceChildren(...shown(note, edit));
  const edit = () =>
    row.replaceChildren(
      noteForm(
        note,
        kinds,
        topics,
        "Save",
        (fields) => change("/api/taste/edit", { id: note.id, ...fields }),
        el("button", { type: "button", onclick: show }, "Cancel"),
      ),
    );
  show();
  return row;
}

function shown(note, edit) {
  const remove = () => change("/api/taste/remove", { id: note.id });
  return [
    el(
      "div",
      { className: "work" },
      el("span", { className: "kind" }, note.kind),
      el("span", {}, note.text),
      el("button", { onclick: edit }, "Edit"),
      el("button", { onclick: remove }, "Delete"),
    ),
    el(
      "div",
      { className: "quiet" },
      who(note.by),
      ` · ${[note.source, day(note.at.slice(0, 10)), note.changed_at && "changed"].filter(Boolean).join(" · ")}`,
    ),
  ];
}

function keptCard(kept) {
  const body = kept.length
    ? el("ul", { className: "rows" }, ...kept.map(keptRow))
    : el("p", { className: "quiet" }, "Nothing is kept for this video, or no folder is open.");
  return el("section", { className: "card" }, el("h2", {}, "Kept for this video"), body);
}

function keptRow({ id, text, start, end, done, liked, tastes }) {
  const stop = () => change("/api/comment/keep", { folder: shownFolder(), id, keep: false });
  const span = end === null ? seconds(start) : `${seconds(start)} to ${seconds(end)}`;
  return el(
    "li",
    {},
    el(
      "div",
      { className: "work" },
      el("span", { className: "kind" }, liked ? "kept" : done ? "done" : "open"),
      el("span", {}, text),
      el("button", { onclick: stop }, "Stop keeping"),
    ),
    el("div", { className: "quiet" }, tastes.length ? `${span} · taught ${tastes.join(", ")}` : span),
  );
}

function techniquesCard(techniques) {
  const body = techniques.length
    ? el("ul", { className: "rows" }, ...techniques.map(techniqueRow))
    : el("p", { className: "quiet" }, "No techniques yet. Ask Claude to save a part of a draft you like, by name.");
  return el("section", { className: "card" }, el("h2", {}, "Techniques"), body);
}

function techniqueRow({ name, about, shots, length, by, at }) {
  const top = el("div", { className: "work" });
  const form = (send, ...children) => {
    const onsubmit = (event) => {
      event.preventDefault();
      send();
    };
    top.replaceChildren(el("form", { className: "work", onsubmit }, ...children));
  };
  const show = () =>
    top.replaceChildren(
      el("span", { className: "kind" }, name),
      el("span", {}, about),
      el("button", { onclick: rename }, "Rename"),
      el("button", { onclick: askToDelete }, "Delete"),
    );
  const rename = () => {
    const to = el("input", { ariaLabel: "New name", value: name, autocomplete: "off", required: true });
    form(
      () => change("/api/technique/rename", { name, to: to.value }),
      to,
      el("button", { className: "main" }, "Rename"),
      el("button", { type: "button", onclick: show }, "Cancel"),
    );
    to.select();
  };
  const askToDelete = () =>
    form(
      () => change("/api/technique/remove", { name }),
      el("span", {}, `Delete ${name}? It can't be brought back.`),
      el("button", { className: "main" }, "Delete"),
      el("button", { type: "button", onclick: show }, "Keep it"),
    );
  show();
  return el(
    "li",
    {},
    top,
    el("video", {
      src: `/technique/${encodeURIComponent(name)}`,
      controls: true,
      preload: "metadata",
      playsInline: true,
      className: "example",
    }),
    el("div", { className: "quiet" }, who(by), ` · ${shots} shots · ${seconds(length)} · ${day(at.slice(0, 10))}`),
  );
}

const sampleCards = {};

function samplesCard(kind, title, all) {
  if (sampleCards[kind]) return sampleCards[kind];
  const samples = all.filter((sample) => sample.kind === kind);
  const slots = samples.map(() => el("p", { className: "quiet" }));
  const tiles = samples.map(({ name, description }, n) =>
    el("li", {}, el("strong", {}, named(name)), el("div", { className: "quiet" }, description), slots[n]),
  );
  let making = false;
  const open = async () => {
    making = true;
    try {
      for (const [n, { name }] of samples.entries()) {
        if (slots[n].localName !== "p") continue;
        slots[n].textContent = "Making the sample...";
        slots[n] = await showSample(name, slots[n]);
      }
    } finally {
      making = false;
    }
  };
  const toggled = (event) => event.target.open && !making && open();
  const list = el("ul", { className: "tiles" }, ...tiles);
  sampleCards[kind] = el(
    "section",
    { className: "card" },
    el("details", { ontoggle: toggled }, el("summary", {}, title), list),
  );
  return sampleCards[kind];
}

async function showSample(name, slot) {
  const src = `/sample/${encodeURIComponent(name)}`;
  const answer = await fetch(src).catch(() => null);
  if (answer?.ok) {
    await answer.body?.cancel().catch(() => {});
    const video = el("video", { src, controls: true, loop: true, muted: true, playsInline: true, className: "example" });
    slot.replaceWith(video);
    return video;
  }
  const { error } = (await answer?.json().catch(() => null)) ?? {};
  slot.textContent = answer ? (error ?? UNEXPECTED) : APP_STOPPED;
  return slot;
}
