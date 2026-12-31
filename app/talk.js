import { $, ask, button, change, el, keepTyping, post, refreshNow, say, whileBusy, whyItFailed } from "./common.js";
import { openAdd } from "./add.js";
import { readScenes } from "./changes.js";
import { focusQuestion, waiting } from "./questions.js";
import { tagCounts } from "./scene-tags.js";

const NEAR_END_PIXELS = 40;
const WIDE = window.matchMedia("(min-width: 1001px)");
const FULL = "Your message is full. Send it first, then press that button again.";
export const LEARN_STYLE = "Learn my style.";
const KEYBOARD = window.matchMedia("(pointer: fine)");

let state = { lines: [], working: false, in_terminal: false, terminal_listens: false };
let view = null;
let suggestedFor = null;
let afterBringing = null;
let bringing = false;

export const talkIsWorking = () => state.working;
export const terminalListens = () => state.terminal_listens;
export const lastWords = () => {
  const last = state.lines.findLast((line) => !line.waiting);
  return last?.from === "claude" ? last.text : null;
};

export const newestAnswerAt = () => state.lines.findLast((line) => line.from !== "you")?.at;

export async function refresh() {
  const found = await ask("/api/talk");
  if (!found) return false;
  state = found;
  if (!mustBring() && !bringing) runOrDropWhatWaited();
  $("open-talk").textContent = found.working ? "Working…" : "Ask Claude";
  $("open-talk").ariaLabel = found.working ? "Claude is working…" : null;
  if (talkIsOpen()) render();
  return true;
}

const mustBring = () => state.in_terminal && !state.terminal_listens;

export function askClaude(action) {
  if (!mustBring()) {
    afterBringing = null;
    return action();
  }
  afterBringing = action;
  openTalk();
  view.bring.focus({ preventScroll: true });
}

function runOrDropWhatWaited() {
  const action = afterBringing;
  afterBringing = null;
  if (state.terminal_listens) action?.();
}

export function openWithProblem() {
  openTalk();
  view.problem.textContent = whyItFailed();
}

async function bringClaude({ target }) {
  view.problem.textContent = "";
  await whileBusy([target], async () => {
    bringing = true;
    const brought = await post("/api/talk/bring");
    bringing = false;
    if (!brought) return openWithProblem();
    state.in_terminal = false;
    const action = afterBringing;
    afterBringing = null;
    await action?.();
    await refreshNow();
  });
}

export const talkIsOpen = () => !$("talk").hidden;

export const openTalkIfThePageStaysInView = () => WIDE.matches && openTalk("", { takesFocus: false });

export function openTalk(text, { takesFocus = true } = {}) {
  view ??= build();
  $("talk").hidden = false;
  document.body.classList.add("chatting");
  $("open-talk").ariaExpanded = "true";
  if (text) addIfItFits(text);
  render();
  view.lines.scrollTop = view.lines.scrollHeight;
  if (!takesFocus) return;
  if (text || KEYBOARD.matches) view.box.focus({ preventScroll: true });
  else view.close.focus({ preventScroll: true });
  if (text) view.box.scrollTop = view.box.scrollHeight;
}

function withAdded(text) {
  const before = view.box.value.trimEnd();
  if (before.endsWith(text)) return view.box.value;
  return before ? `${before}\n${text}` : text;
}

function addToBox(text) {
  view.box.value = withAdded(text);
  view.typing.save();
}

function addIfItFits(text) {
  const fits = withAdded(text).length <= view.box.maxLength;
  view.problem.textContent = fits ? "" : FULL;
  if (fits) addToBox(text);
}

async function stopClaude() {
  const stopped = await change("/api/talk/stop");
  if (stopped?.dropped?.length) addToBox(stopped.dropped.join("\n"));
}

function closeTalk() {
  afterBringing = null;
  $("talk").hidden = true;
  document.body.classList.remove("chatting");
  $("open-talk").ariaExpanded = "false";
  $("open-talk").focus({ preventScroll: true });
}

function showQuestion() {
  location.hash = "#ask";
  if (!WIDE.matches) closeTalk();
  if (document.body.dataset.page === "ask") return focusQuestion();
  window.addEventListener("hashchange", focusQuestion, { once: true });
}

function build() {
  const close = button("arrow", "×", closeTalk, { ariaLabel: "Close" });
  const lines = el("div", { className: "talk-lines", role: "log", ariaLabel: "What you and Claude said", tabIndex: 0 });
  const working = el(
    "div",
    { className: "talk-working", role: "status" },
    el("p", {}, "Claude is working…"),
    button("plain", "Stop", stopClaude),
  );
  const bring = button("plain", "Bring Claude here", bringClaude);
  const where = el("p");
  const elsewhere = el(
    "div",
    { className: "talk-elsewhere", role: "status" },
    where,
    bring,
  );
  const answer = button("go talk-question", "Answer Claude’s question", showQuestion);
  const ideas = el("div", { className: "row talk-ideas" });
  const problem = el("p", { className: "talk-problem warning", role: "alert" });
  const box = el("textarea", {
    id: "talk-box",
    rows: 2,
    maxLength: 4000,
    ariaLabel: "Your message to Claude",
    placeholder: "Ask for a change",
  });
  const form = el(
    "form",
    { className: "talk-form" },
    button("arrow", "+", () => openAdd(), { ariaLabel: "Add a song, a video or more clips" }),
    box,
    el("button", { type: "submit", className: "go" }, "Send"),
  );
  form.onsubmit = (event) => {
    event.preventDefault();
    send(box.value, true);
  };
  const typing = keepTyping(box, "message");
  [box.value = ""] = typing.kept();
  box.oninput = () => {
    typing.save();
    if (problem.textContent === FULL) problem.textContent = "";
    render();
  };
  box.onkeydown = (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    form.requestSubmit();
  };
  $("talk").replaceChildren(
    el("div", { className: "head" }, el("h2", {}, "Claude"), close),
    lines,
    working,
    elsewhere,
    answer,
    ideas,
    problem,
    form,
  );
  return { close, lines, working, elsewhere, where, bring, answer, ideas, problem, box, typing };
}

const send = (text, fromBox) => text.trim() && askClaude(() => sendNow(fromBox ? view.box.value : text, fromBox));

async function sendNow(text, fromBox) {
  if (!text.trim()) return;
  view.problem.textContent = "";
  if (fromBox) view.box.value = "";
  view.typing.save();
  view.lines.scrollTop = view.lines.scrollHeight;
  if (await post("/api/talk", { text })) return refreshNow();
  view.problem.textContent = whyItFailed();
  say("");
  if (fromBox && !view.box.value) view.box.value = text;
  view.typing.save();
}

const BRING_TO_CARRY_ON =
  "Claude is open in Terminal. Bring it here to carry on: your conversation comes along, and Claude stops there.";
const ANSWERS_IN_TERMINAL =
  "Claude is open in Terminal. What you press or write here goes there, and Claude answers there. You can also move the conversation here.";
const SPEAKERS = { you: "You", claude: "Claude", pmag: "Problem" };

function lineNode(line) {
  return el(
    "div",
    { className: `said ${line.from}${line.waiting ? " waiting" : ""}` },
    el("span", { className: "who unseen" }, SPEAKERS[line.from]),
    el("p", {}, line.text),
    line.waiting && el("small", {}, state.terminal_listens ? "On its way to Claude in Terminal" : "Waiting for Claude to finish"),
  );
}

function emptyWords() {
  return view.box.value.includes(LEARN_STYLE)
    ? "Press Send, and Claude asks you a question or two."
    : "Say what you’d like different, or ask a question.";
}

function render() {
  const { lines } = view;
  const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < NEAR_END_PIXELS;
  let changed = false;
  const shown = state.lines.length ? state.lines : [null];
  shown.forEach((line, at) => {
    const key = JSON.stringify([line ?? emptyWords(), line?.waiting && state.terminal_listens]);
    const old = lines.children[at];
    if (old?.drawn === key) return;
    const node = line ? lineNode(line) : el("p", { className: "soft" }, emptyWords());
    node.drawn = key;
    if (old) old.replaceWith(node);
    else lines.append(node);
    changed = true;
  });
  while (lines.children.length > shown.length) lines.lastChild.remove();
  view.answer.hidden = !waiting();
  view.working.hidden = !state.working;
  view.elsewhere.hidden = !state.in_terminal;
  view.where.textContent = mustBring() ? BRING_TO_CARRY_ON : ANSWERS_IN_TERMINAL;
  view.bring.className = mustBring() ? "go" : "plain";
  if (changed && atEnd) lines.scrollTop = lines.scrollHeight;
  suggest();
}

async function suggest() {
  const key = `${state.lines.length} ${state.working}`;
  if (suggestedFor === key) return;
  suggestedFor = key;
  const found = await readScenes();
  if (!found || found.error) return (suggestedFor = null);
  const most = (ticked) => {
    const counts = tagCounts(found.scenes.filter((scene) => scene.ticked === ticked));
    return [...counts].sort(([, one], [, two]) => two - one)[0]?.[0];
  };
  const more = most(false);
  const fewer = most(true);
  const words = [
    more && `More “${more}” scenes`,
    fewer && fewer !== more && `Fewer “${fewer}” scenes`,
    found.has_cut && "What did you change?",
  ].filter(Boolean);
  view.ideas.replaceChildren(...words.map((text) => button("chip", text, () => send(text, false))));
}

$("open-talk").onclick = () => (talkIsOpen() ? closeTalk() : openTalk());
$("open-talk").ariaExpanded = "false";

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !talkIsOpen() || $("sheet").open || event.defaultPrevented || event.isComposing) return;
  const elsewhere = !$("talk").contains(event.target) && event.target.closest?.("input, textarea, select");
  if (elsewhere) return;
  event.preventDefault();
  closeTalk();
});

WIDE.addEventListener("change", () => talkIsOpen() && view.lines.scrollTo(0, view.lines.scrollHeight));
