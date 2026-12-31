import { countByHand, makeByHand, makingByHand, noteTheEdit, problemByHand } from "./by-hand.js";
import { answerOf, button, capitalised, change, count, draw, el, refreshNow, say, whileBusy } from "./common.js";
import { askClaude, openTalk, openWithProblem, talkIsWorking } from "./talk.js";

const NO_SCENES = { scenes: [], waiting: 0, added: 0, taken_out: 0, open_notes: 0, next_draft: 1, has_cut: false, new_song: false };

let reads = 0;
let newestRead = 0;

export async function readScenes() {
  const mine = ++reads;
  const { result, error, unreachable } = await answerOf("/api/scenes");
  if (unreachable) return say(error, true);
  if (result && mine > newestRead) {
    newestRead = mine;
    noteTheEdit(result);
  }
  return { ...NO_SCENES, ...result, ...(error && { error }) };
}

export function makeDraft({ target }, { ticksSaved, number, redraw } = {}) {
  return whileBusy([target], async () => {
    await ticksSaved?.();
    if (countByHand() && !(await makeByHandFirst(number, redraw))) return;
    await askClaude(async () => ((await change("/api/draft/make")) ? openTalk() : openWithProblem()));
  });
}

async function makeByHandFirst(number, redraw) {
  const coming = makeByHand(number);
  redraw?.();
  const isMade = await coming;
  redraw?.();
  refreshNow();
  const left = isMade && (await readScenes());
  if (!left || left.error) return false;
  const claudeIsNext = waitingForClaude(left).some(Boolean);
  const detail = { number: left.next_draft - 1, claudeDoes: claudeIsNext && (left.open_notes ? "your notes" : "the rest") };
  window.dispatchEvent(new CustomEvent("pmag:made-by-hand", { detail }));
  return claudeIsNext;
}

function waitingForClaude({ has_cut, added, taken_out, open_notes, new_song }, ticked) {
  if (!has_cut) return [ticked && `${ticked} ticked`];
  return [
    added && `${added} added`,
    taken_out && `${taken_out} taken out`,
    open_notes && count(open_notes, "note"),
    new_song && "new song",
  ];
}

export function changesWaiting(found, ticked = 0) {
  const byHand = countByHand() && `${countByHand()} changed by you`;
  return capitalised([byHand, ...waitingForClaude(found, ticked)].filter(Boolean).join(", "));
}

export function drawChanges(place, found, { ticked = 0, ticksSaved } = {}) {
  const making = makingByHand();
  const words = changesWaiting(found, ticked);
  const working = talkIsWorking();
  const redraw = () => drawChanges(place, found, { ticked, ticksSaved });
  draw(place, [words, found.next_draft, working, making, problemByHand()], () => {
    if (making) return [el("div", { className: "changes" }, el("p", { id: "make-draft", role: "status", tabIndex: -1 }, making))];
    return [
      words &&
        el(
          "div",
          { className: "changes" },
          el("p", { role: "status" }, words, problemByHand() && el("small", {}, problemByHand())),
          button("go", `Make draft ${found.next_draft}`, (event) => makeDraft(event, { ticksSaved, number: found.next_draft, redraw }), {
            id: "make-draft",
            disabled: working,
          }),
        ),
    ];
  });
}
