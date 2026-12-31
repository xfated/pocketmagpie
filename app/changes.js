import { countByHand, drawingByHand, makeByHand, makingByHand, noteTheEdit, problemByHand } from "./by-hand.js";
import { answerOf, button, capitalised, change, count, draw, el, refreshNow, say, whileBusy } from "./common.js";
import {
  askClaude,
  newestAnswerAt,
  openTalk,
  openTalkIfThePageStaysInView,
  openWithProblem,
  refresh as readTalk,
  talkIsOpen,
  talkIsWorking,
} from "./talk.js";

const NO_SCENES = {
  scenes: [],
  waiting: 0,
  added: 0,
  taken_out: 0,
  open_notes: 0,
  next_draft: 1,
  has_cut: false,
  new_song: false,
  idea_changed: false,
};

let reads = 0;
let newestRead = 0;
let handedOver = null;

export async function readScenes() {
  const mine = ++reads;
  const mayBeUndone = drawingByHand();
  const { result, error, unreachable } = await answerOf("/api/scenes");
  if (unreachable) return say(error, true);
  if (result && !mayBeUndone && mine > newestRead) {
    newestRead = mine;
    noteTheEdit(result);
  }
  if (result && handedOver?.isAsked && !talkIsWorking()) {
    handedOver = hasUnreadAnswer(result) ? { ...handedOver, isUnread: true } : null;
  }
  return { ...NO_SCENES, ...result, ...(error && { error }) };
}

function hasUnreadAnswer({ next_draft }) {
  const { number, answeredBefore } = handedOver;
  return next_draft === number + 1 && newestAnswerAt() !== answeredBefore && !talkIsOpen();
}

export function makeDraft({ target }, { ticksSaved, redraw } = {}) {
  return whileBusy([target], async () => {
    if ((await ticksSaved?.()) === false) return;
    if (!countByHand()) return askForTheNextDraft(openTalk);
    if (await makeByHandFirst(redraw)) await handOver();
  });
}

const askForTheNextDraft = (onAsked) =>
  askClaude(async () => ((await change("/api/draft/make")) ? onAsked() : openWithProblem()));

async function handOver() {
  await askForTheNextDraft(async () => {
    await readTalk();
    if (handedOver) handedOver.isAsked = true;
    openTalkIfThePageStaysInView();
  });
  if (!handedOver?.isAsked) handedOver = null;
  refreshNow();
}

async function makeByHandFirst(redraw) {
  const before = (await readScenes()) ?? NO_SCENES;
  if (!countByHand()) return waitingForClaude(before).some(Boolean);
  let claudeIsNext = false;
  window.dispatchEvent(new Event("pmag:making-by-hand"));
  const coming = makeByHand(async () => {
    const left = await readScenes();
    if (!left || left.error) return;
    claudeIsNext = before.new_song || waitingForClaude(left).some(Boolean);
    const number = left.next_draft - 1;
    const answeredBefore = newestAnswerAt();
    if (claudeIsNext) handedOver = { number, answeredBefore, next: `Claude does ${left.open_notes ? "your notes" : "the rest"} next.` };
    window.dispatchEvent(new CustomEvent("pmag:made-by-hand", { detail: { number, isSaidInTheBar: claudeIsNext } }));
  });
  redrawKeepingTheFocus(redraw);
  refreshNow();
  await coming;
  if (problemByHand()) redrawKeepingTheFocus(redraw);
  refreshNow();
  return claudeIsNext;
}

function redrawKeepingTheFocus(redraw) {
  const isLost = document.activeElement === document.body || document.activeElement?.id === "watch-stop";
  redraw();
  const bars = [...document.querySelectorAll("#make-draft")];
  if (isLost) bars.find((each) => each.checkVisibility())?.focus({ preventScroll: true });
}

function waitingForClaude({ has_cut, added, taken_out, open_notes, new_song, idea_changed }, ticked) {
  const idea = idea_changed && "your idea changed";
  if (!has_cut) return [ticked && `${ticked} ticked`, idea];
  return [
    added && `${added} added`,
    taken_out && `${taken_out} taken out`,
    open_notes && count(open_notes, "note"),
    new_song && "new song",
    idea,
  ];
}

export function changesWaiting(found, ticked = 0) {
  const byHand = countByHand() && `${countByHand()} changed by you`;
  return capitalised([byHand, ...waitingForClaude(found, ticked)].filter(Boolean).join(", "));
}

export const whoIsFirst = (found, ticked = 0) =>
  countByHand() && waitingForClaude(found, ticked).some(Boolean) ? "Your changes first, then Claude does the rest." : "";

export function drawChanges(place, found, { ticked = 0, ticksSaved } = {}) {
  const making = makingByHand();
  const words = changesWaiting(found, ticked);
  const working = talkIsWorking();
  const redraw = () => drawChanges(place, found, { ticked, ticksSaved });
  const beside = problemByHand() || whoIsFirst(found, ticked);
  draw(place, [words, found.next_draft, working, making, beside, handedOver], () => {
    if (making) return [el("div", { className: "changes" }, el("p", { id: "make-draft", role: "status", tabIndex: -1 }, making))];
    if (handedOver?.isUnread) {
      const read = () => {
        openTalk();
        refreshNow();
      };
      const said = el("p", { role: "status" }, "Claude wrote to you.");
      return [el("div", { className: "changes" }, said, button("go", "Read it", read, { id: "read-claude" }))];
    }
    if (handedOver) {
      const said = [`Draft ${handedOver.number} has your changes. `, el("small", {}, handedOver.next)];
      return [el("div", { className: "changes" }, el("p", { role: "status" }, ...said))];
    }
    return [
      words &&
        el(
          "div",
          { className: "changes" },
          el("p", { role: "status" }, words, " ", beside && el("small", {}, beside)),
          button("go", `Make draft ${found.next_draft}`, (event) => makeDraft(event, { ticksSaved, redraw }), {
            id: "make-draft",
            disabled: working,
          }),
        ),
    ];
  });
}
