import { $, ask, draw, el, named, shownFolder } from "./common.js";

export async function refresh() {
  const found = await ask("/api/pitches");
  if (!found) return false;
  draw($("ideas"), found, () => screen(found));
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
  const { id, title, idea, shape, length, formats, song, look, mixes, storyboard, state } = pitch;
  const line = [shape, `${length} s`, formats.map(named).join(", ")].join(" · ");
  return el(
    "section",
    { className: `card pitch ${state}` },
    el(
      "div",
      { className: "heading" },
      el("h2", {}, `Pitch ${id}: ${title}`),
      el("span", { className: `who ${state === "chosen" ? "final" : ""}` }, BADGES[state]),
    ),
    el("p", {}, idea),
    el("p", { className: "quiet" }, line),
    song && el("p", {}, `Song: ${song}`),
    look && el("p", {}, `Look: ${look}`),
    mixes.length && el("p", { className: "quiet" }, `Mixes pitches ${join(mixes)}`),
    el("ol", { className: "shots" }, ...storyboard.map(shot)),
    ...notes(pitch),
    pitch.answer && el("p", { className: "quiet" }, `Your words: ${pitch.answer}`),
    state === "chosen" && el("p", { className: "quiet" }, "Chosen. Claude sees it in the chat."),
    buttons(pitch),
  );
}

function join(numbers) {
  const last = numbers.at(-1);
  return numbers.length === 1 ? `${last}` : `${numbers.slice(0, -1).join(", ")} and ${last}`;
}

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

function notes({ needs, left_out, unsure }) {
  const where = (shots) => (shots.length ? `shots ${join(shots)}` : "the whole pitch");
  return [
    needs.length &&
      el(
        "div",
        {},
        el("h3", {}, "Needs"),
        el("ul", {}, ...needs.map(({ what, shots }) => el("li", {}, `${what} (${where(shots)})`))),
      ),
    left_out && el("p", {}, el("b", {}, "Left out: "), left_out),
    unsure && el("p", {}, el("b", {}, "Unsure: "), unsure),
  ];
}

function buttons({ id, state }) {
  const choose = async () => {
    if (await ask("/api/pitch/choose", { folder: shownFolder(), id })) refresh();
  };
  const words = el("input", {
    ariaLabel: "Your words (optional)",
    placeholder: "Your words (optional)",
    maxLength: 600,
    autocomplete: "off",
  });
  const send = async (event) => {
    event.preventDefault();
    if (await ask("/api/pitch/back", { folder: shownFolder(), id, why: words.value || null })) refresh();
  };
  return el(
    "div",
    { className: "work" },
    state !== "chosen" && el("button", { className: state === "open" ? "main" : "", onclick: choose }, "Choose"),
    state !== "sent_back" &&
      el(
        "details",
        {},
        el("summary", {}, "Send back…"),
        el("form", { className: "work", onsubmit: send }, words, el("button", {}, "Send back")),
      ),
  );
}
