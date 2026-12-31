import { answerOf, button, clock, draw, el, inShownPlace, picture, refreshNow, shownFolder, shownWorkflow, stillAt } from "./common.js";
import { isSameFootage, openSwap, openWords } from "./swap-sheet.js";
import { talkIsWorking } from "./talk.js";

const SAME_START_SECONDS = 0.05;
const NOT_IN_A_DRAFT = "The newest changes aren’t in a draft yet. To change this draft yourself, press “Use this draft again” first.";

let edit = null;
let clips = [];
let nextDraft = 1;
let found = null;
let readFor = "";
let isUnreadable = false;
let making = "";
let isDrawing = false;
let problem = "";

const isSameEdit = (one, other) => one?.alternative === other?.alternative && one?.revision === other?.revision;
const isWords = (thing) => "words" in thing;
const footageOf = ({ clip, in: at }) => ({ clip, at });
const isUnchanged = ({ was, now }) => (isWords(was) ? was.words === now.words : isSameFootage(footageOf(was), now));

export async function noteTheEdit(scenes) {
  ({ edit, scenes: clips, next_draft: nextDraft } = scenes);
  if (!edit) return;
  const wanted = JSON.stringify([edit.alternative, edit.revision, clips.map(({ clip }) => clip)]);
  if (readFor !== wanted) {
    readFor = wanted;
    await readWhatCanChange();
  }
  dropWhatTheEditHas();
}

async function readWhatCanChange() {
  const wanted = readFor;
  const { result, unreachable } = await answerOf("/api/by-hand");
  if (readFor !== wanted || isDrawing) return;
  if (unreachable) readFor = "";
  const isNews = result || !isUnreadable;
  isUnreadable = !result;
  if (result) found = result;
  if (isNews) refreshNow();
}

const storeKey = () => `by-hand:${shownFolder()}:${shownWorkflow()}`;

function kept() {
  try {
    return JSON.parse(localStorage.getItem(storeKey())) ?? [];
  } catch {
    return [];
  }
}

function keep(changes) {
  const saved = changes.map(({ was, now }) => ({ was, now }));
  if (saved.length) localStorage.setItem(storeKey(), JSON.stringify(saved));
  else localStorage.removeItem(storeKey());
}

const isStillThere = (part, { was }) =>
  isWords(was) ? part.words === was.words : isSameFootage(footageOf(part), footageOf(was));
const isMade = (part, { was, now }) =>
  Math.abs(part.start - was.start) <= SAME_START_SECONDS &&
  (isWords(was) ? part.words === now.words : isSameFootage(footageOf(part), now));

function partsOf(changes, fits) {
  const pairs = changes.flatMap((change) => {
    const parts = (isWords(change.was) ? found.words : found.shots).filter((part) => fits(part, change));
    return parts.map((part) => ({ change, part, away: Math.abs(part.start - change.was.start) }));
  });
  const partOf = new Map();
  const taken = new Set();
  for (const { change, part } of pairs.sort((one, other) => one.away - other.away)) {
    if (partOf.has(change) || taken.has(part)) continue;
    partOf.set(change, part);
    taken.add(part);
  }
  return partOf;
}

const isSameChange = (one) => (other) => JSON.stringify([one.was, one.now]) === JSON.stringify([other.was, other.now]);

function dropWhatTheEditHas() {
  if (!edit.drawn || !isSameEdit(edit, found)) return;
  const changes = kept();
  const made = partsOf(changes, isMade);
  const isTakenOut = ({ was, now }) => now.words === "" && !found.words.some(({ words }) => words === was.words);
  const left = changes.filter((change) => !made.has(change) && !isTakenOut(change));
  if (left.length < changes.length) keep(left);
}

function waiting() {
  if (!found) return [];
  const changes = kept();
  const partOf = partsOf(changes, isStillThere);
  return changes.map((change) => ({ ...change, part: partOf.get(change) }));
}

const waitingFor = ({ part }) => waiting().find((change) => change.part?.part === part);
const isClipGone = ({ now }) => !isWords(now) && !found.clips.includes(now.clip);
const canBeMade = (change) => change.part && !change.part.reason && !isClipGone(change);
const toMake = () => (edit?.drawn && isSameEdit(edit, found) ? waiting().filter(canBeMade) : []);

function wait(part, now) {
  const { clip, in: from, words, start } = part;
  const change = { was: isWords(part) ? { words, start } : { clip, in: from, start }, now };
  const others = waiting().filter((each) => each.part?.part !== part.part);
  keep(isUnchanged(change) ? others : [...others, change]);
  problem = "";
}

export const countByHand = () => toMake().length;
export const makingByHand = () => making;
export const drawingByHand = () => isDrawing;
export const problemByHand = () => problem;

export async function makeByHand(onMade) {
  const sent = toMake();
  const number = nextDraft;
  making = `Making draft ${number} with your changes…`;
  problem = "";
  const changes = sent.map(({ part, now }) => ({ part: part.part, ...now }));
  const { alternative, revision } = found;
  isDrawing = true;
  const { error } = await answerOf("/api/by-hand", inShownPlace({ alternative, revision, changes }));
  isDrawing = false;
  if (error) {
    readFor = "";
    problem = `${error} Your changes are still here: press “Make draft ${number}” to try again.`;
  } else {
    keep(kept().filter((change) => !sent.some(isSameChange(change))));
    await onMade();
  }
  making = "";
}

const fileOfClip = (clip) => clips.find((each) => each.clip === clip)?.id;
const quoted = (words) => (words ? `“${words}”` : "No words");
const stillNow = ({ clip, at }) => picture(stillAt(fileOfClip(clip), at));

function wordsOf({ was, now }) {
  if (isWords(was)) return quoted(now.words);
  return was.clip === now.clip ? "Another moment" : "Another scene";
}

function whyItCannotBeMade(change) {
  const { was, part } = change;
  if (isClipGone(change)) return "The clip you picked isn’t in your folder any more";
  if (!edit.drawn) return null;
  if (!part) return isWords(was) ? "These words aren’t in the newest draft" : "This clip isn’t in the newest draft";
  if (part.reason) return isWords(was) ? "You can’t change these words any more" : "You can’t swap this clip any more";
  return null;
}

export function byHandPanel({ shown, onChanged, onGo, onTell, onEmptied }) {
  const node = el("div", { className: "by-hand" });
  const list = el("ul", { className: "notes by-hand-waiting" });
  let isOpening = false;

  function whatCanBeDone(layer) {
    if (!layer || !["clips", "words"].includes(layer.group)) return null;
    const { draft, isNewest, isBeingMade } = shown();
    if (!isNewest) return { line: "To change this draft yourself, press “Use this draft again” first." };
    if (!isSameEdit(draft, edit) || !edit.drawn) {
      return { line: isBeingMade ? "Your next draft is on its way. You can change things there." : NOT_IN_A_DRAFT };
    }
    if (isUnreadable) return { isFailed: true };
    if (!isSameEdit(edit, found)) return null;
    const part = [...found.shots, ...found.words].find(({ part, parts = [part] }) => parts.includes(layer.part));
    if (!part) return null;
    return part.reason ? { locked: part } : { part };
  }

  function choose(part, now) {
    wait(part, now);
    onChanged();
    if (isUnchanged({ was: part, now })) {
      return onTell({ lead: "OK.", then: isWords(part) ? "The words stay as they are." : "This clip stays as it is." });
    }
    if (talkIsWorking()) return onTell({ lead: "Got it.", then: "Your changes wait here until Claude is done." });
    onTell({ lead: "Got it.", then: `Press “Make draft ${nextDraft}” to see it, or change more.` });
  }

  async function open(layer) {
    if (isOpening) return;
    isOpening = true;
    await readWhatCanChange();
    isOpening = false;
    const { part } = whatCanBeDone(layer) ?? {};
    if (!part) return;
    const change = waitingFor(part);
    const onUse = (now) => choose(part, now);
    if (isWords(part)) return openWords({ part, now: change?.now ?? { words: part.words }, onUse });
    const now = change && !isClipGone(change) ? change.now : footageOf(part);
    const ready = clips.filter(({ clip }) => clip === part.clip || found.clips.includes(clip));
    openSwap({ shot: part, now, clips: ready, shots: found.shots, frame: shown().frame, onUse });
  }

  function undo(part) {
    choose(part, isWords(part) ? { words: part.words } : footageOf(part));
    document.getElementById("watch-by-hand")?.focus({ preventScroll: true });
  }

  async function readAgain() {
    await readWhatCanChange();
    onChanged();
    document.getElementById("watch-by-hand")?.focus({ preventScroll: true });
  }

  function offerOfClaude(part) {
    const offer = isWords(part)
      ? "Claude can change these words for you. Say above what you’d like to read."
      : "Claude can swap this one for you. Say above what you’d like to see.";
    return [el("p", {}, offer), el("p", { className: "soft small" }, part.reason)];
  }

  function drawPart(layer, { line, isFailed, locked, part }, change) {
    if (line) return [el("p", { className: "soft" }, line)];
    if (isFailed) {
      const again = button("link", "Try again", readAgain, { id: "watch-by-hand-again" });
      return [el("p", { className: "soft", role: "status" }, "We can’t show what you can change here."), again];
    }
    if (locked) return offerOfClaude(locked);
    const name = isWords(part) ? "Change the words" : "Swap this clip";
    const disabled = Boolean(making);
    const opens = button("plain", change ? "Change again" : name, () => open(layer), { id: "watch-by-hand", disabled });
    if (!change) return [opens];
    const isGone = isClipGone(change);
    return [
      el(
        "div",
        { className: "by-hand-change" },
        isWords(part) ? el("b", {}, quoted(change.now.words)) : !isGone && stillNow(change.now),
        el("span", {}, isGone ? whyItCannotBeMade(change) : "Changed, not in this draft yet"),
      ),
      el("div", { className: "row" }, opens, button("plain", "Undo", () => undo(part), { id: "watch-by-hand-undo", disabled })),
    ];
  }

  function drop(change) {
    const next = list.children[[...list.children].indexOf(document.activeElement?.closest("li")) + 1];
    const nextId = next?.querySelector(".x").id;
    keep(kept().filter((each) => !isSameChange(change)(each)));
    problem = "";
    onChanged();
    onTell(null);
    if (!list.contains(document.activeElement)) (document.getElementById(nextId) ?? list.querySelector(".x"))?.focus();
    if (!list.children.length) onEmptied();
  }

  function row(change, isNewest) {
    const { was, now, part } = change;
    const start = part?.start ?? was.start;
    const id = JSON.stringify(was);
    const why = whyItCannotBeMade(change);
    const words = why ?? wordsOf(change);
    const go = () => onGo({ start, part: part.part, alternative: edit.alternative, revision: edit.revision });
    return el(
      "li",
      {},
      part && isNewest
        ? button("moment", clock(start), go, { id: `by-hand-go-${id}` })
        : el("span", { className: "moment" }, clock(start)),
      el(
        "div",
        { className: "note-words" },
        !isWords(was) && !isClipGone(change) && stillNow(now),
        el("p", {}, words, !why && el("small", {}, isNewest ? "Not in this draft yet" : "For your newest draft")),
      ),
      button("x", "×", () => drop(change), {
        id: `by-hand-drop-${id}`,
        disabled: Boolean(making),
        ariaLabel: `Drop your change: ${clock(start)}, ${words}`,
      }),
    );
  }

  return {
    node,
    list,
    invitationTo(layer) {
      const { part } = whatCanBeDone(layer) ?? {};
      return part ? `${isWords(part) ? "change them" : "swap it"}, or say what you think` : null;
    },
    questionAbout: (layer) => (whatCanBeDone(layer)?.locked ? "What should be here instead?" : null),
    show(layer) {
      const what = whatCanBeDone(layer);
      const change = what?.part && waitingFor(what.part);
      node.hidden = !what;
      draw(node, [what, change, change && isClipGone(change), making], () => (what ? drawPart(layer, what, change) : []));
    },
    showList() {
      const { isNewest } = shown();
      const changes = waiting();
      draw(list, [changes, changes.map(whyItCannotBeMade), making, isNewest], () => changes.map((change) => row(change, isNewest)));
    },
  };
}
