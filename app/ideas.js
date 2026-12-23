import { $, ask, button, change, draw, el, facts, picture, shapeName, stillAt, whileBusy } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { openTalk } from "./talk.js";

const ASK_FOR_IDEAS = "Give me a few ideas for a video from these clips.";
const ANSWER_LENGTH = 600;
const CARD_PICTURES = 3;
const typed = new Map();
let latest = 0;
let parts = null;

export async function refresh() {
  const mine = ++latest;
  const found = await ask("/api/pitches");
  if (!found) return false;
  if (mine !== latest) return true;
  parts ??= build();
  const ideas = found.pitches ?? [];
  const open = ideas.filter(({ state }) => state !== "sent_back");
  const back = ideas.filter(({ state }) => state === "sent_back");
  const trouble = found.error ?? "";
  draw(parts.notice, [trouble, ideas.length === 0], () => [
    trouble ? el("p", { className: "warning" }, trouble) : !ideas.length && nothingYet(),
  ]);
  draw(parts.open, open, () => open.map(card));
  draw(parts.back, back, () => back.map(card));
  parts.folded.hidden = !back.length;
  parts.folded.firstChild.textContent = `Sent back (${back.length})`;
  const shown = ideas.find(({ id }) => openedSheet() === `idea:${id}`);
  if (shown) show(shown);
  return true;
}

function build() {
  const made = { notice: el("div"), open: el("div", { className: "ideas-cards" }), back: el("div", { className: "ideas-cards" }) };
  made.folded = el("details", { id: "ideas-back", hidden: true }, el("summary"), made.back);
  $("ideas").replaceChildren(
    el(
      "div",
      {},
      el("h1", {}, "Which video should we make?"),
      el("p", { className: "soft" }, "Tap one to see its shots."),
    ),
    made.notice,
    made.open,
    made.folded,
  );
  return made;
}

const nothingYet = () =>
  el(
    "div",
    { className: "nothing" },
    el("p", {}, "No ideas yet. Claude can look through your clips and suggest a few videos."),
    button("go", "Ask Claude for ideas", () => openTalk(ASK_FOR_IDEAS), { id: "ideas-ask" }),
  );

const still = ({ file, at }) => picture(stillAt(file, at));

function card(idea) {
  const pictures = idea.storyboard.filter(({ file }) => file).slice(0, CARD_PICTURES);
  return el(
    "button",
    { type: "button", id: `idea-${idea.id}`, className: idea.state, onclick: () => show(idea) },
    el("span", { className: `pics of-${pictures.length}` }, ...pictures.map(still)),
    el("b", {}, idea.title),
    el("span", {}, idea.idea),
    idea.state === "chosen" && el("span", { className: "picked" }, "You picked this one"),
  );
}

function wordsFor(id) {
  if (!typed.has(id)) {
    const words = el("input", {
      id: "idea-words",
      maxLength: ANSWER_LENGTH,
      autocomplete: "off",
      placeholder: "What would make it better?",
      ariaLabel: "What would make this idea better (you can leave it empty)",
    });
    typed.set(id, words);
  }
  return typed.get(id);
}

const shot = (each) =>
  el(
    "li",
    {},
    each.file && still(each),
    el("b", {}, each.see),
    each.text && el("span", { className: "soft small" }, `Words on screen: “${each.text}”`),
  );

const shotsNamed = (shots) => (shots.length ? ` (shot${shots.length === 1 ? "" : "s"} ${shots.join(", ")})` : "");

function ideaFacts({ length, formats: names, shape, song, look, needs, unsure }) {
  const rows = [
    ["Length", `${length} seconds`],
    ["Shape", [...new Set(names.map(shapeName))].join(" and ")],
    ["How it goes", shape],
    ["Song", song || "Not chosen yet"],
    ["Look", look || "Not chosen yet"],
    ["It needs", needs.map(({ what, shots }) => `${what}${shotsNamed(shots)}`).join(". ") || "Nothing more"],
    ["Claude isn’t sure", unsure || "Nothing"],
  ];
  return facts(rows);
}

function show(idea) {
  const { id, title, state, answer, storyboard, earlier, changes } = idea;
  const words = wordsFor(id);
  openSheet(`idea:${id}`, title, idea, () => {
    const choose = ({ target }) =>
      whileBusy([target], async () => {
        if (!(await change("/api/pitch/choose", { id }))) return;
        closeSheet();
        openTalk(`Make a first draft of the idea “${title}”.`);
      });
    const sendBack = async (event) => {
      event.preventDefault();
      const sent = words.value;
      if (!(await change("/api/pitch/back", { id, why: sent.trim() })) || words.value !== sent) return;
      words.value = "";
      closeSheet();
    };
    return [
      el("p", {}, idea.idea),
      earlier.length > 0 && changes && el("p", { className: "soft" }, `New this time: ${changes}`),
      ideaFacts(idea),
      el("ol", { className: "ideas-board" }, ...storyboard.map(shot)),
      state === "chosen" && el("p", { className: "picked" }, "You picked this one"),
      state === "sent_back" &&
        el("p", { className: "soft" }, answer ? `You sent it back: “${answer}”` : "You sent this one back."),
      el("div", { className: "row" }, button("go", "Make this one", choose, { id: "idea-make" })),
      state !== "sent_back" &&
        el(
          "form",
          { className: "say", onsubmit: sendBack },
          words,
          el("button", { className: "plain", id: "idea-send" }, "Send it back"),
        ),
    ];
  });
}
