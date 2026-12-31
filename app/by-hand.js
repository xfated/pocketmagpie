import { answerOf, button, clock, draw, el, inShownPlace, picture, refreshNow, shownFolder, shownWorkflow, stillAt } from "./common.js";
import { openSwap, openWords } from "./swap-sheet.js";
import { talkIsWorking } from "./talk.js";

const SAME_MOMENT_SECONDS = 0.05;
const ASK_CLAUDE_INSTEAD = "Write what you want instead, and Claude does it.";

let edit = null;
let clips = [];
let found = null;
let askedFor = "";
let making = "";
let isDrawing = false;
let problem = "";

const isNear = (one, other) => Math.abs(one - other) <= SAME_MOMENT_SECONDS;
const isSameEdit = (one, other) => one?.alternative === other?.alternative && one?.revision === other?.revision;
const isWords = (thing) => "words" in thing;
const isUnchanged = ({ was, now }) =>
  isWords(was) ? was.words === now.words : was.clip === now.clip && Math.abs(was.in - now.at) < 0.001;

export async function noteTheEdit(scenes) {
  edit = scenes.edit;
  clips = scenes.scenes;
  const key = JSON.stringify([edit?.alternative, edit?.revision]);
  if (!edit || askedFor === key) return;
  askedFor = key;
  const { result, unreachable } = await answerOf("/api/by-hand");
  if (askedFor !== key || isDrawing) return;
  if (unreachable) askedFor = "";
  if (!result) return;
  found = result;
  dropWhatTheEditHas();
  refreshNow();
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
  if (changes.length) localStorage.setItem(storeKey(), JSON.stringify(changes));
  else localStorage.removeItem(storeKey());
}

const partsLike = (thing) => (isWords(thing) ? found.words : found.shots);
const shows = (part, thing) =>
  isWords(thing) ? part.words === thing.words : part.clip === thing.clip && isNear(part.in, thing.in ?? thing.at);

function partOf({ was }) {
  const farFrom = ({ start }) => Math.abs(start - was.start);
  const alike = partsLike(was).filter((part) => shows(part, was));
  return alike.sort((one, other) => farFrom(one) - farFrom(other))[0];
}

const isInTheEdit = ({ was, now }) => partsLike(was).some((part) => shows(part, now) && isNear(part.start, was.start));
const isAbout = (change, { part }) => partOf(change)?.part === part;
const isSameChange = (one) => (other) => JSON.stringify([one.was, one.now]) === JSON.stringify([other.was, other.now]);

function dropWhatTheEditHas() {
  const changes = kept();
  const left = changes.filter((change) => !isInTheEdit(change));
  if (left.length < changes.length) keep(left);
}

const waiting = () => (found ? kept().map((change) => ({ ...change, part: partOf(change) })) : []);
const canBeMade = ({ part }) => part && !part.reason;
const toMake = () => (edit?.drawn && isSameEdit(edit, found) ? waiting().filter(canBeMade) : []);

function wait(part, now) {
  const { clip, in: from, words, start } = part;
  const change = { was: isWords(part) ? { words, start } : { clip, in: from, start }, now };
  const others = kept().filter((each) => !isAbout(each, part));
  keep(isUnchanged(change) ? others : [...others, change]);
  problem = "";
}

export const countByHand = () => toMake().length;
export const makingByHand = () => making;
export const drawingByHand = () => isDrawing;
export const problemByHand = () => problem;

export async function makeByHand(number, onMade) {
  const sent = toMake();
  making = `Making draft ${number} with your changes…`;
  problem = "";
  const changes = sent.map(({ part, now }) => ({ part: part.part, ...now }));
  const { alternative, revision } = found;
  isDrawing = true;
  const { error } = await answerOf("/api/by-hand", inShownPlace({ alternative, revision, changes }));
  isDrawing = false;
  if (error) {
    askedFor = "";
    problem = `${error} Your changes are still here.`;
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

function whyItCannotBeMade({ was, part }) {
  if (!part) return isWords(was) ? "These words aren’t in the newest draft" : "This shot isn’t in the newest draft";
  return isWords(was) ? "You can’t change these words any more" : "You can’t swap this shot any more";
}

export function byHandPanel({ shown, onGo, onChanged, onTell, onEmptied }) {
  const node = el("div", { className: "by-hand" });
  const list = el("ul", { className: "notes by-hand-waiting" });

  function choose(part, now) {
    const isBack = isUnchanged({ was: part, now });
    wait(part, now);
    onChanged();
    if (isBack) return onTell({ lead: "OK.", then: `${isWords(part) ? "The words stay" : "This shot stays"} as it is.` });
    if (talkIsWorking()) return onTell({ lead: "Got it.", then: "Your changes wait here until Claude is done." });
    onTell({ lead: "Got it.", then: `Press “Make draft ${shown().nextDraft}” to see it, or change more.` });
  }

  function open(part) {
    const change = waiting().find((each) => isAbout(each, part));
    const onUse = (now) => choose(part, now);
    if (isWords(part)) return openWords({ part, now: change?.now ?? { words: part.words }, onUse });
    const now = change?.now ?? { clip: part.clip, at: part.in };
    openSwap({ shot: part, now, clips, shots: found.shots, onUse });
  }

  function whatCanBeDone(layer) {
    if (!layer || !["clips", "words"].includes(layer.group)) return null;
    const { draft, isNewest } = shown();
    if (!isSameEdit(draft, edit)) {
      const line = isNewest
        ? "Claude is changing the video. You can swap shots in the next draft."
        : "To change this draft yourself, press “Use this draft again” first.";
      return { line };
    }
    if (!isSameEdit(edit, found)) return null;
    const part = [...found.shots, ...found.words].find(({ part, parts = [part] }) => parts.includes(layer.part));
    if (!part) return null;
    const cannot = isWords(part) ? "You can’t change these here" : "You can’t swap this one here";
    if (part.reason) return { line: `${cannot}: ${part.reason}. ${ASK_CLAUDE_INSTEAD}` };
    return { part, change: waiting().find((each) => isAbout(each, part)) };
  }

  function drawPart({ line, part, change }) {
    if (line) return [el("p", { className: "soft" }, line)];
    const name = isWords(part) ? "Change the words" : "Swap this shot";
    return [
      change &&
        el(
          "div",
          { className: "by-hand-change" },
          isWords(part) ? el("b", {}, quoted(change.now.words)) : stillNow(change.now),
          el("span", {}, "Changed, not in this draft yet"),
        ),
      button("plain", change ? "Change again" : name, () => open(part), { id: "watch-by-hand", disabled: Boolean(making) }),
    ];
  }

  function drop(change) {
    const next = list.children[[...list.children].indexOf(document.activeElement?.closest("li")) + 1];
    const nextId = next?.querySelector(".x").id;
    keep(kept().filter((each) => !isSameChange(change)(each)));
    problem = "";
    onChanged();
    if (!list.contains(document.activeElement)) (document.getElementById(nextId) ?? list.querySelector(".x"))?.focus();
    if (!list.children.length) onEmptied();
  }

  function row(change) {
    const { was, now, part } = change;
    const start = part?.start ?? was.start;
    const id = JSON.stringify(was);
    const isMakeable = canBeMade(change);
    const words = isMakeable ? wordsOf(change) : whyItCannotBeMade(change);
    const time = button("moment", clock(start), () => onGo({ start, part: part.part, alternative: edit.alternative, revision: edit.revision }), { id: `by-hand-go-${id}` });
    return el(
      "li",
      {},
      part ? time : el("span", { className: "moment" }, clock(start)),
      el(
        "div",
        { className: "note-words" },
        !isWords(was) && stillNow(now),
        el("p", {}, words, isMakeable && el("small", {}, "Not in this draft yet")),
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
    show(layer) {
      const what = whatCanBeDone(layer);
      node.hidden = !what;
      draw(node, [what, making], () => (what ? drawPart(what) : []));
    },
    showList() {
      const changes = shown().isNewest ? waiting() : [];
      draw(list, [changes, making, shown().draft], () => changes.map(row));
    },
  };
}
