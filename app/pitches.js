import { $, ask, draw, el, named, shownFolder } from "./common.js";
import { draftLabel } from "./review.js";

const typed = new Map();
const pieces = new Map();
let layout = null;

export async function refresh() {
  const found = await ask("/api/pitches");
  if (!found) return false;
  const writing = document.activeElement?.dataset.pitch;
  show(found);
  if (writing) $("ideas").querySelector(`input[data-pitch="${writing}"]`)?.focus();
  return true;
}

function build() {
  const message = el("div");
  const open = el("div", { className: "tracks" });
  const back = el("details", {}, el("summary"), el("div", { className: "tracks" }));
  const loose = el("div", { className: "tracks" });
  $("ideas").replaceChildren(message, open, back, loose);
  return { message, open, back, loose };
}

function show({ error, pitches, tracks }) {
  layout ??= build();
  if (!$("ideas").contains(layout.open)) layout = build();
  const loose = (tracks ?? []).find(({ pitch }) => pitch === null);
  const none = !error && !pitches.length && !loose;
  draw(layout.message, [error, none], () => [
    error && el("p", { className: "card failed" }, error),
    none && el("p", { className: "card" }, "No pitches yet. Ask Claude for ideas in the chat."),
  ]);
  const shown = error ? [] : pitches;
  const back = shown.filter(({ state }) => state === "sent_back");
  const row = (pitch) => track(pitch, (tracks ?? []).find((each) => each.pitch === pitch.id));
  arrange(layout.open, shown.filter(({ state }) => state !== "sent_back").map(row));
  layout.back.hidden = !back.length;
  layout.back.firstChild.textContent = `Sent back (${back.length})`;
  arrange(layout.back.lastChild, back.map(row));
  arrange(layout.loose, loose && !error ? [track(null, loose)] : []);
}

function arrange(place, nodes) {
  nodes.forEach((node, n) => {
    if (place.children[n] !== node) place.insertBefore(node, place.children[n] ?? null);
  });
  while (place.children.length > nodes.length) place.lastChild.remove();
}

function kept(key, make) {
  if (!pieces.has(key)) pieces.set(key, make());
  return pieces.get(key);
}

function track(pitch, found) {
  const key = `track:${pitch?.id ?? "none"}`;
  const row = kept(key, () =>
    el("div", { className: "track" }, el("div", { className: "track-pitch" }), el("div", { className: "strip" })),
  );
  const [side, strip] = row.children;
  if (pitch) draw(side, pitch, () => [column(pitch)]);
  else draw(side, null, () => [el("h2", {}, "Drafts before a pitch")]);
  const { drafts = [], variants = [] } = found ?? {};
  const columns = [
    ...drafts.map((each) => ({ ...each, kind: "draft" })),
    ...variants.map((each) => ({ ...each, kind: "variant" })),
  ].sort((a, b) => new Date(a.at) - new Date(b.at));
  const nodes = columns.map((each) => {
    const node = kept(`${key}:${each.kind}:${each.name ?? each.id}`, () => el("article", { className: `card ${each.kind}` }));
    draw(node, each, () => (each.kind === "draft" ? draftColumn(each) : variantColumn(each)));
    return node;
  });
  if (!nodes.length) {
    nodes.push(kept(`${key}:empty`, () => el("p", { className: "quiet" }, "No drafts of this pitch yet.")));
  }
  arrange(strip, nodes);
  return row;
}

const made = (name) => `/made/${encodeURIComponent(name)}`;

const movie = (name) => el("video", { src: made(name), controls: true, preload: "metadata" });

function draftColumn({ name, ...draft }) {
  return [
    movie(name),
    el("p", { className: "quiet" }, draftLabel(draft)),
    el("a", { href: `#review/${encodeURIComponent(name)}` }, "Review"),
  ];
}

function variantColumn({ id, differs, sides, picked, why }) {
  const words = el("input", {
    ariaLabel: "Your words (optional)",
    placeholder: "Your words (optional)",
    maxLength: 600,
    autocomplete: "off",
    value: typed.get(`v${id}`) ?? why ?? "",
    oninput: () => typed.set(`v${id}`, words.value),
  });
  words.dataset.pitch = `v${id}`;
  const pick = async (side) => {
    const body = { folder: shownFolder(), id, side, why: words.value };
    if (!(await ask("/api/variant/pick", body))) return;
    typed.delete(`v${id}`);
    refresh();
  };
  const half = ({ name, does }, n) =>
    el(
      "div",
      { className: "half" },
      name ? movie(name) : el("p", { className: "quiet" }, "This draft's video was cleaned away."),
      el("p", {}, does),
      picked === n + 1
        ? el("span", { className: "who final" }, "Picked")
        : el("button", { className: picked ? "" : "main", onclick: () => pick(n + 1) }, "Pick this"),
    );
  return [
    el("h3", {}, `Differs: ${differs}`),
    el("div", { className: "halves" }, ...sides.map(half)),
    words,
    picked && why && el("p", { className: "quiet" }, `Your words: ${why}`),
  ];
}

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
    el(
      "details",
      {},
      el("summary", {}, `Storyboard (${storyboard.length} shots)`),
      el("ol", { className: "storyboard" }, ...storyboard.map(shot)),
    ),
    ...notes(pitch),
    answer && el("p", { className: "quiet" }, `Your words: ${answer}`),
    buttons(pitch),
  );
}

const join = (numbers) =>
  numbers.length < 2 ? `${numbers}` : `${numbers.slice(0, -1).join(", ")} and ${numbers.at(-1)}`;

function shot({ file, at, clip, start, end, see, why, text, tools }) {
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
