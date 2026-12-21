import { $, ask, el, seconds, shownFolder, who } from "./common.js";

const NOTE_LENGTH = 300;

export async function refresh() {
  return draw(!$("taste").querySelector("form:focus-within"));
}

async function draw(replace) {
  const found = await ask("/api/taste");
  if (!found) return false;
  if (!replace) return true;
  const { taste, kinds, topics, kept } = found;
  const used = topics.filter((topic) => taste.some((note) => note.topic === topic));
  $("taste").replaceChildren(
    adding(kinds, topics),
    ...used.map((topic) => group(topic, taste, kinds, topics)),
    keptCard(kept),
  );
  return true;
}

async function change(path, details) {
  if (await ask(path, details)) draw(true);
}

const choice = (label, options, value) => {
  const select = el("select", { ariaLabel: label }, ...options.map((name) => el("option", { value: name }, name)));
  select.value = value;
  return select;
};

function fields(note, kinds, topics) {
  const text = el("input", {
    ariaLabel: "Text",
    maxLength: NOTE_LENGTH,
    autocomplete: "off",
    required: true,
    value: note.text,
  });
  return { text, kind: choice("Kind", kinds, note.kind), topic: choice("Topic", topics, note.topic) };
}

function adding(kinds, topics) {
  const { text, kind, topic } = fields({ text: "", kind: kinds[0], topic: "other" }, kinds, topics);
  text.placeholder = "One idea, such as: slow cuts on calm scenes";
  const submit = (event) => {
    event.preventDefault();
    change("/api/taste/add", { text: text.value, kind: kind.value, topic: topic.value });
  };
  return el(
    "section",
    { className: "card" },
    el("h2", {}, "Add a taste note"),
    el("form", { className: "work", onsubmit: submit }, text, kind, topic, el("button", { className: "main" }, "Add")),
  );
}

function group(topic, taste, kinds, topics) {
  const notes = taste.filter((note) => note.topic === topic);
  return el(
    "section",
    { className: "card" },
    el("h2", {}, topic),
    el("ul", { className: "taste" }, ...notes.map((note) => noteRow(note, kinds, topics))),
  );
}

function noteRow(note, kinds, topics) {
  const row = el("li", {});
  const show = () => row.replaceChildren(...shown(note, edit));
  const edit = () => row.replaceChildren(editing(note, kinds, topics, show));
  show();
  return row;
}

const day = (at) => new Date(at).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" });

function shown(note, edit) {
  const remove = () => change("/api/taste/remove", { id: note.id });
  return [
    el(
      "div",
      { className: "work" },
      el("span", { className: `kind ${note.kind}` }, note.kind),
      el("span", {}, note.text),
      el("button", { onclick: edit }, "Edit"),
      el("button", { onclick: remove }, "Delete"),
    ),
    el(
      "div",
      { className: "quiet" },
      who(note.by),
      ` · ${[note.source, day(note.at), note.changed_at && "changed"].filter(Boolean).join(" · ")}`,
    ),
  ];
}

function editing(note, kinds, topics, cancel) {
  const { text, kind, topic } = fields(note, kinds, topics);
  const save = (event) => {
    event.preventDefault();
    change("/api/taste/edit", { id: note.id, text: text.value, kind: kind.value, topic: topic.value });
  };
  return el(
    "form",
    { className: "work", onsubmit: save },
    text,
    kind,
    topic,
    el("button", { className: "main" }, "Save"),
    el("button", { type: "button", onclick: cancel }, "Cancel"),
  );
}

function keptCard(kept) {
  const body = kept.length
    ? el("ul", { className: "taste" }, ...kept.map(keptRow))
    : el("p", { className: "quiet" }, "Nothing is kept for this video, or no folder is open.");
  return el("section", { className: "card" }, el("h2", {}, "Kept for this video"), body);
}

function keptRow({ id, text, start, end, done, tastes }) {
  const stop = () => change("/api/comment/keep", { folder: shownFolder(), id, keep: false });
  const span = end === null ? seconds(start) : `${seconds(start)} to ${seconds(end)}`;
  return el(
    "li",
    {},
    el(
      "div",
      { className: "work" },
      el("span", { className: "kind" }, done ? "done" : "open"),
      el("span", {}, text),
      el("button", { onclick: stop }, "Stop keeping"),
    ),
    el("div", { className: "quiet" }, tastes.length ? `${span} · taught ${tastes.join(", ")}` : span),
  );
}
