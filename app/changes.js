import { countByHand, drawingByHand, makeByHand, makingByHand, noteTheEdit, problemByHand } from "./by-hand.js";
import { answerOf, button, capitalised, change, count, draw, el, refreshNow, say, whileBusy } from "./common.js";
import { pickFirst, storyToPick, storyWaits } from "./questions.js";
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

export function makeDraft({ target }, { ticksSaved, redraw, onlyByHand = false } = {}) {
  return whileBusy([target], async () => {
    if ((await ticksSaved?.()) === false) return;
    if (!countByHand()) return onlyByHand ? refreshNow() : askForTheNextDraft(openTalk);
    if (await makeByHandFirst(redraw, onlyByHand)) await handOver();
  });
}

const askForTheNextDraft = (onAsked) =>
  askClaude(async () => {
    if (!(await change("/api/draft/make"))) return openWithProblem();
    window.dispatchEvent(new Event("pmag:draft-asked"));
    return onAsked();
  });

async function handOver() {
  await askForTheNextDraft(async () => {
    await readTalk();
    if (handedOver) handedOver.isAsked = true;
    openTalkIfThePageStaysInView();
  });
  if (!handedOver?.isAsked) handedOver = null;
  refreshNow();
}

async function makeByHandFirst(redraw, onlyByHand) {
  const before = (await readScenes()) ?? NO_SCENES;
  if (!countByHand()) return !onlyByHand && waitingForClaude(before).some(Boolean);
  let claudeIsNext = false;
  window.dispatchEvent(new Event("pmag:making-by-hand"));
  const coming = makeByHand(async () => {
    const left = await readScenes();
    if (!left || left.error) return;
    claudeIsNext = !onlyByHand && (before.new_song || waitingForClaude(left).some(Boolean));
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

const inWords = (parts) => (parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts[0]);

export function changesSinceTheDraft({ added, taken_out, open_notes, new_song, idea_changed }, hasDraft = true) {
  const put = inWords([added && count(added, "scene"), open_notes && count(open_notes, "note")].filter(Boolean));
  const done = [
    put && `added ${put}`,
    taken_out && `took out ${count(taken_out, "scene")}`,
    countByHand() && `changed ${count(countByHand(), "thing")} by hand`,
    new_song && "picked a new song",
    idea_changed && "changed your idea",
  ].filter(Boolean);
  return `You ${inWords(done)}${hasDraft ? " after this draft" : ""}.`;
}

export const isOnlyByHand = (held) => Boolean(held) && countByHand() > 0;

export function storyLink(look = "go") {
  const label = storyWaits() === "pick" ? pickFirst(storyToPick()) : "See your story";
  return el("a", { className: `${look} story-first`, href: "#wishes" }, label);
}

export const storyNotDone = (held) => (held === "claude" ? "Your story isn’t ready yet" : "Your story needs you");

export function whoIsFirst(found, ticked = 0, held = "") {
  if (!countByHand() || !waitingForClaude(found, ticked).some(Boolean)) return "";
  if (!held) return "Your changes first, then Claude does the rest.";
  return `Draft ${found.next_draft} gets what you changed by hand. The rest waits for your story.`;
}

export function drawChanges(place, found, { ticked = 0, ticksSaved } = {}) {
  const making = makingByHand();
  const words = changesWaiting(found, ticked);
  const working = talkIsWorking();
  const redraw = () => drawChanges(place, found, { ticked, ticksSaved });
  const held = storyWaits();
  const onlyByHand = isOnlyByHand(held);
  const beside = problemByHand() || whoIsFirst(found, ticked, held);
  draw(place, [words, found.next_draft, working, making, beside, handedOver, held, storyToPick()], () => {
    if (making) return [el("div", { className: "changes" }, el("p", { id: "make-draft", role: "status", tabIndex: -1 }, making))];
    if (!held && handedOver?.isUnread) {
      const read = () => {
        openTalk();
        refreshNow();
      };
      const said = el("p", { role: "status" }, "Claude wrote to you.");
      return [el("div", { className: "changes" }, said, button("go", "Read it", read, { id: "read-claude" }))];
    }
    if (!held && handedOver) {
      const said = [`Draft ${handedOver.number} has your changes. `, el("small", {}, handedOver.next)];
      return [el("div", { className: "changes" }, el("p", { role: "status" }, ...said))];
    }
    const said = held && held !== "pick" && !onlyByHand ? storyNotDone(held) : words;
    const make = () =>
      button("go", `Make draft ${found.next_draft}`, (event) => makeDraft(event, { ticksSaved, redraw, onlyByHand }), {
        id: "make-draft",
        disabled: working,
      });
    return [
      words &&
        el(
          "div",
          { className: "changes" },
          el("p", { role: "status" }, said, " ", beside && el("small", {}, beside)),
          held && storyLink(onlyByHand ? "plain" : "go"),
          (!held || onlyByHand) && make(),
        ),
    ];
  });
}
