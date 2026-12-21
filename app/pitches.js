import { $, ask, draw, el, named, shownFolder } from "./common.js";

const typed = new Map();

export async function refresh() {
  const found = await ask("/api/pitches");
  if (!found) return false;
  const writing = document.activeElement?.dataset.pitch;
  draw($("ideas"), found, () => screen(found));
  if (writing) $("ideas").querySelector(`input[data-pitch="${writing}"]`)?.focus();
  return true;
}

function screen({ error, pitches }) {
  if (error) return [el("p", { className: "card failed" }, error)];
  if (!pitches.length) {
    return [el("p", { className: "card" }, "No pitches yet. Ask Claude for ideas in the chat.")];
  }
  const back = pitches.filter(({ state }) => state === "sent_back");
  return [
    columns(pitches.filter(({ state }) => state !== "sent_back")),
    back.length &&
      el("details", {}, el("summary", {}, `Sent back (${back.length})`), columns(back)),
  ];
}

const columns = (pitches) => el("div", { className: "columns" }, ...pitches.map(column));

const BADGES = { open: "Open", chosen: "Chosen", sent_back: "Sent back" };

function column(pitch) {
  const { id, title, idea, shape, length, formats, song, look, mixes, storyboard, state, answer } = pitch;
  const line = [shape, `${length} s`, formats.map(named).join(", ")].join(" · ");
  return el(
    "section",
    { className: `card pitch ${state}` },
    el(
      "div",
      { className: "heading" },
      el("h2", {}, `Pitch ${id}: ${title}`),
      el("span", { className: state === "chosen" ? "who final" : "who" }, BADGES[state]),
    ),
    el("p", {}, idea),
    el("p", { className: "quiet" }, line),
    song && el("p", {}, `Song: ${song}`),
    look && el("p", {}, `Look: ${look}`),
    mixes.length && el("p", { className: "quiet" }, `Mixes pitches ${join(mixes)}`),
    el("ol", { className: "storyboard" }, ...storyboard.map(shot)),
    ...notes(pitch),
    answer && el("p", { className: "quiet" }, `Your words: ${answer}`),
    buttons(pitch),
  );
}

const join = (numbers) =>
  numbers.length < 2 ? `${numbers}` : `${numbers.slice(0, -1).join(", ")} and ${numbers.at(-1)}`;

function shot({ file, at, clip, start, end, see, why, text, sound, tools }) {
  return el(
    "li",
    { className: "shot" },
    file && el("img", { src: `/still/${encodeURIComponent(file)}?at=${at}`, alt: "" }),
    el(
      "div",
      {},
      el("div", { className: "quiet" }, `${clip} ${start}–${end} s`),
      el("b", {}, see),
      el("div", {}, why),
      text && el("blockquote", {}, `“${text}”`),
      sound && el("div", { className: "quiet" }, `Its own sound: ${sound}`),
      tools.length && el("div", { className: "tags" }, ...tools.map((tool) => el("span", { className: "tag" }, named(tool)))),
    ),
  );
}

function notes({ needs, from_reference, left_out, unsure }) {
  const where = (shots) => (shots.length ? `shot${shots.length === 1 ? "" : "s"} ${join(shots)}` : "the whole pitch");
  return [
    needs.length &&
      el(
        "div",
        {},
        el("h3", {}, "Needs"),
        el("ul", {}, ...needs.map(({ what, shots }) => el("li", {}, `${what} (${where(shots)})`))),
      ),
    from_reference && el("p", {}, el("b", {}, "From the reference: "), from_reference),
    left_out && el("p", {}, el("b", {}, "Left out: "), left_out),
    unsure && el("p", {}, el("b", {}, "Unsure: "), unsure),
  ];
}

function buttons({ id, state }) {
  const act = async (path, more) => {
    if (!(await ask(path, { folder: shownFolder(), id, ...more }))) return;
    typed.delete(id);
    refresh();
  };
  const words = el("input", {
    ariaLabel: "Your words (optional)",
    placeholder: "Your words (optional)",
    maxLength: 600,
    autocomplete: "off",
    value: typed.get(id) ?? "",
    oninput: () => typed.set(id, words.value),
  });
  words.dataset.pitch = id;
  const send = (event) => {
    event.preventDefault();
    act("/api/pitch/back", { why: words.value });
  };
  const form = el("form", { className: "work", hidden: !typed.has(id), onsubmit: send }, words, el("button", {}, "Send back"));
  const write = () => {
    typed.set(id, words.value);
    form.hidden = false;
    words.focus();
  };
  return el(
    "div",
    { className: "work" },
    state !== "chosen" &&
      el("button", { className: state === "open" ? "main" : "", onclick: () => act("/api/pitch/choose") }, "Choose"),
    state !== "sent_back" && el("button", { onclick: write }, "Send back…"),
    state !== "sent_back" && form,
  );
}
