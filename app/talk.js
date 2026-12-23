import { $, ask, askAndWait, button, change, el, named, post, refreshNow, shownFolder } from "./common.js";
import { openSheet } from "./sheet.js";

const NEAR_END_PIXELS = 40;
const WIDE = window.matchMedia("(min-width: 1001px)");
const KEYBOARD = window.matchMedia("(pointer: fine)");

let state = { lines: [], working: false, waiting: false };
let view = null;
let suggestedFor = null;

export const talkIsWorking = () => state.working;
export const lastWords = () => {
  const last = state.lines.findLast((line) => !line.waiting);
  return last?.from === "claude" ? last.text : null;
};

// Make draft sends talk.NEXT_DRAFT_MESSAGE from the engine, which names commands. Change both together.
const plainWords = ({ from, text }) =>
  from === "you" && text.startsWith("Make the next draft. ") ? "Make the next draft." : text;

export async function refresh() {
  const found = await ask("/api/talk");
  if (!found) return false;
  state = found;
  $("open-talk").textContent = found.working ? "Claude is working…" : "Ask Claude";
  if (isOpen()) render();
  return true;
}

const isOpen = () => !$("talk").hidden;

export function openTalk(text) {
  view ??= build();
  $("talk").hidden = false;
  document.body.classList.add("chatting");
  $("open-talk").ariaExpanded = "true";
  if (text) view.box.value = text;
  render();
  view.lines.scrollTop = view.lines.scrollHeight;
  if (text || KEYBOARD.matches) view.box.focus({ preventScroll: true });
  else view.close.focus({ preventScroll: true });
}

function closeTalk() {
  $("talk").hidden = true;
  document.body.classList.remove("chatting");
  $("open-talk").ariaExpanded = "false";
  $("open-talk").focus({ preventScroll: true });
}

function build() {
  const close = button("arrow", "×", closeTalk, { ariaLabel: "Close" });
  const lines = el("div", { className: "talk-lines", role: "log", ariaLabel: "What you and Claude said", tabIndex: 0 });
  const working = el(
    "div",
    { className: "talk-working", role: "status" },
    el("p", {}, "Claude is working…"),
    button("plain", "Stop", () => change("/api/talk/stop")),
  );
  const ideas = el("div", { className: "row talk-ideas" });
  const problem = el("p", { className: "talk-problem", role: "alert" });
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
    button("arrow", "+", openAdd, { ariaLabel: "Add a song, a video or more clips" }),
    box,
    el("button", { type: "submit", className: "go" }, "Send"),
  );
  form.onsubmit = (event) => {
    event.preventDefault();
    send(box.value, true);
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
    ideas,
    problem,
    form,
  );
  return { close, lines, working, ideas, problem, box };
}

async function send(text, fromBox) {
  if (!text.trim()) return;
  view.problem.textContent = "";
  if (fromBox) view.box.value = "";
  view.lines.scrollTop = view.lines.scrollHeight;
  if (await post("/api/talk", { text })) return refreshNow();
  view.problem.textContent = $("message").textContent;
  if (fromBox && !view.box.value) view.box.value = text;
}

const SPEAKERS = { you: "You", claude: "Claude", pmag: "Problem" };

function lineNode(line) {
  return el(
    "div",
    { className: `said ${line.from}${line.waiting ? " waiting" : ""}` },
    el("span", { className: "who" }, SPEAKERS[line.from]),
    el("p", {}, plainWords(line)),
    line.waiting && el("small", {}, "Waiting for Claude to finish"),
  );
}

function render() {
  const { lines } = view;
  const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < NEAR_END_PIXELS;
  let changed = false;
  const shown = state.lines.length ? state.lines : [null];
  shown.forEach((line, at) => {
    const key = JSON.stringify(line);
    const old = lines.children[at];
    if (old?.drawn === key) return;
    const node = line ? lineNode(line) : el("p", { className: "soft" }, "Say what you'd like different, or ask a question.");
    node.drawn = key;
    if (old) old.replaceWith(node);
    else lines.append(node);
    changed = true;
  });
  while (lines.children.length > shown.length) lines.lastChild.remove();
  view.working.hidden = !state.working;
  if (changed && atEnd) lines.scrollTop = lines.scrollHeight;
  suggest();
}

async function suggest() {
  const key = `${state.lines.length} ${state.working}`;
  if (suggestedFor === key) return;
  suggestedFor = key;
  const found = await ask("/api/scenes");
  if (!found) return (suggestedFor = null);
  const most = (ticked) => {
    const counts = new Map();
    for (const scene of found.scenes.filter((each) => each.ticked === ticked)) {
      for (const tag of scene.tags) counts.set(tag, (counts.get(tag) ?? 0) + 1);
    }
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

const CHOOSE = "Choose it in the window on your Mac.";

async function openAdd() {
  const project = await ask("/api/project");
  if (!project) return;
  const status = el("p", { className: "soft", role: "status" });
  const rows = el("div", { className: "more" });
  const run = async (path, busy, what = {}) => {
    status.textContent = busy;
    const done = await askAndWait(path, { folder: shownFolder(), ...what });
    status.textContent = done ? "Done." : $("message").textContent;
    if (!done) return;
    const now = await ask("/api/project");
    if (now) fill(now);
    refreshNow();
  };
  const showClips = async () => {
    if (!(await post("/api/clips/show"))) return (status.textContent = $("message").textContent);
    status.textContent = "Put the new clips in the folder that opened, then look for them.";
    look.hidden = false;
  };
  const look = button("go", "Look for new clips", async () => {
    look.disabled = true;
    status.textContent = "Looking. This can take a few minutes, and you can close this.";
    const done = await post("/api/prepare");
    status.textContent = done ? "Your new clips are in Scenes." : $("message").textContent;
    look.disabled = false;
    refreshNow();
  });
  look.hidden = true;
  const entry = (title, text, onclick) =>
    el("li", {}, el("button", { type: "button", onclick }, el("span", {}, el("b", {}, title), el("small", {}, text))));
  function fill({ song, references }) {
    const inspo = Array.isArray(references) ? references : [];
    const names = inspo.map((each) => named(each.name));
    rows.replaceChildren(
      el(
        "ul",
        { className: "list" },
        entry("A song", song?.kept ? `${named(song.kept)} is in use` : "Any music file", () =>
          run("/api/song/add", CHOOSE),
        ),
        entry("A video you love", names.length ? `In use: ${names.join(", ")}` : "Claude follows its pace, text and cuts", () =>
          run("/api/inspo/add", CHOOSE),
        ),
        ...inspo.map((each, at) =>
          entry(`The song from ${names[at]}`, "Use it for yours", () =>
            run("/api/song/from-inspo", "Taking the song.", { name: each.name }),
          ),
        ),
        entry("More clips", "From this Mac", showClips),
      ),
    );
  }
  fill(project);
  openSheet("add", "Add to this trip", null, () => [rows, status, look]);
}

$("open-talk").onclick = () => (isOpen() ? closeTalk() : openTalk());
$("open-talk").ariaExpanded = "false";

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !isOpen() || $("sheet").open || event.defaultPrevented || event.isComposing) return;
  const elsewhere = !$("talk").contains(event.target) && event.target.closest?.("input, textarea, select");
  if (!elsewhere) closeTalk();
});

WIDE.addEventListener("change", () => isOpen() && view.lines.scrollTo(0, view.lines.scrollHeight));
