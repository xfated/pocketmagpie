import { $, ask, askAndWait, button, draw, el, inShownPlace, keepTyping, prefersStillness, say, whyItFailed } from "./common.js";
import { playWhenSeen } from "./effect-tiles.js";
import { openTalk, talkIsWorking, terminalListens } from "./talk.js";

const NEXT = {
  waiting: () => "Saved. Claude is waiting for it and carries on.",
  told: () => "Saved. Telling Claude…",
  later: ({ why }) => why,
};
const CLOSED = "Claude closed this question.";
const NONE_OF_THESE = "None of these";
export const CLAUDE_WRITES = "Claude writes your version";
export const SEEN_BEFORE_MADE = "You see it before your video is made.";
const LAID_OUT = new Set(["picture", "video"]);

const drawn = new Map();
const sent = new Set();
const telling = new Map();
let page = null;
let open = 0;
let storyCard = null;

export const waiting = () => open;
export const storiesOffered = () => storyCard?.proposals.length ?? 0;
export const storyToPick = () => (storyCard?.step === "pick" ? storiesOffered() : 0);
export const pickFirst = (stories) => (stories === 1 ? "Agree on your story first" : "Pick a story first");

export function storyWaits(story = storyCard) {
  if (story?.step === "pick") return "pick";
  if (story?.step !== "sent") return "";
  if (talkIsWorking() || terminalListens()) return "claude";
  if (story.read) return "chat";
  return story.problem ? "retry" : "claude";
}

export async function refresh() {
  const found = await ask("/api/questions");
  if (!found) return false;
  page ??= build();
  const unsent = found.open.filter(({ key }) => !sent.has(key));
  open = unsent.length;
  storyCard = found.story;
  arrange(unsent);
  page.none.hidden = drawn.size > 0;
  followUp(found.answered);
  showAnswers(found.answered);
  return true;
}

function build() {
  const none = el("p", { className: "ask-none" }, "Claude has no questions right now.");
  const list = el("div", { className: "ask-list" });
  const answers = el("details", { className: "ask-past", hidden: true });
  $("ask").replaceChildren(el("div", { className: "ask-page" }, none, list, answers));
  return { none, list, answers };
}

function arrange(asked) {
  const keys = new Set(asked.map(({ key }) => key));
  for (const [key, node] of drawn) {
    if (keys.has(key) && node.dataset.closed) reopen(node);
    if (keys.has(key) || sent.has(key) || node.dataset.closed) continue;
    if (holdsAnAnswer(node)) close(node);
    else {
      node.remove();
      drawn.delete(key);
    }
  }
  if (asked.some(({ key }) => !drawn.has(key))) dropAnswered();
  for (const question of asked) {
    if (drawn.has(question.key)) continue;
    const node = questionNode(question);
    drawn.set(question.key, node);
    page.list.append(node);
  }
}

function dropAnswered() {
  for (const [key, node] of drawn) {
    if (!node.dataset.answered) continue;
    node.remove();
    drawn.delete(key);
    telling.delete(key);
  }
}

export function focusQuestion() {
  $("ask").querySelector(".ask-question:not([data-answered]) .ask-title")?.focus();
}

const holdsAnAnswer = (node) =>
  node.querySelector(".ask-mark:checked") !== null || node.querySelector(".ask-words").value.trim() !== "";

function close(node) {
  node.dataset.closed = "yes";
  for (const each of node.querySelectorAll(".ask-bar button")) each.disabled = true;
  node.querySelector(".ask-words").readOnly = true;
  node.querySelector(".ask-bar").before(el("p", { className: "ask-next", role: "status" }, CLOSED));
}

function reopen(node) {
  delete node.dataset.closed;
  node.querySelector(".ask-next").remove();
  node.querySelector(".ask-words").readOnly = false;
  node.querySelector("form").oninput();
}

function followUp(answered) {
  for (const answer of answered) {
    const shown = telling.get(answer.key);
    if (!shown) continue;
    const text = whatBecameOf(answer);
    if (shown.line.textContent !== text) shown.line.textContent = text;
    shown.see.hidden = !answer.read;
    if (answer.read) telling.delete(answer.key);
  }
}

function whatBecameOf({ read, problem }) {
  if (read) return "Claude has your answer.";
  return problem ? `Your answer is saved, but Claude didn’t get it: ${problem}` : NEXT.told();
}

function questionNode(question) {
  const { id, key, several } = question;
  const node = el("section", { className: "ask-question" });
  const words = el("textarea", {
    className: "ask-words",
    id: `ask-${key}-words`,
    placeholder: "Type your own answer",
    maxLength: 1000,
    rows: 3,
  });
  const send = el("button", { className: "ask-send", disabled: true }, "Send answer");
  const problem = el("p", { className: "ask-problem warning", role: "alert" });
  const none =
    several && question.options.length > 0 && el("button", { type: "button", className: "ask-none-of-these" }, NONE_OF_THESE);
  const picturedFirst = [...question.options].sort((one, two) => Boolean(two.show.length) - Boolean(one.show.length));
  const cards = picturedFirst.map((option) => card(question, option, node));
  const other = el(
    "div",
    { className: "ask-card ask-other" },
    el("label", { className: "ask-name", htmlFor: words.id }, cards.length ? "Other" : "Your answer"),
    words,
  );
  const options = el(
    "div",
    { className: "ask-options", role: several ? "group" : "radiogroup" },
    ...cards,
    other,
  );
  options.setAttribute("aria-labelledby", `ask-${key}-title`);
  const form = el(
    "form",
    {},
    several && el("p", { className: "ask-hint" }, "Pick as many as you like."),
    options,
    el("div", { className: "ask-bar" }, ...[problem, none, send].filter(Boolean)),
  );
  const picked = () => [...form.querySelectorAll(".ask-mark:checked")].map((mark) => Number(mark.value));
  const check = () => {
    const closed = Boolean(node.dataset.closed);
    const empty = !picked().length && !words.value.trim();
    send.disabled = closed || empty;
    if (!none) return;
    none.disabled = closed;
    none.hidden = !empty;
  };
  const typing = keepTyping(words, `answer-${key}`);
  const ticks = { value: "" };
  const keptTicks = keepTyping(ticks, `ticks-${key}`);
  [words.value = ""] = typing.kept();
  const [ticked = ""] = keptTicks.kept();
  for (const mark of form.querySelectorAll(".ask-mark")) mark.checked = ticked.split(" ").includes(mark.value);
  const keep = () => {
    typing.save();
    ticks.value = picked().join(" ");
    keptTicks.save();
    check();
  };
  if (!several) letUnpick(form, keep);
  check();
  form.oninput = () => {
    problem.textContent = "";
    keep();
  };
  words.onkeydown = (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) form.requestSubmit(send);
  };
  const sendAnswer = async (pressed, said) => {
    send.disabled = true;
    problem.textContent = "";
    const body = inShownPlace({ id, key, picked: picked(), words: said });
    sent.add(key);
    const result = await askAndWait("/api/question/answer", body);
    if (!result) {
      sent.delete(key);
      problem.textContent = whyItFailed();
      say("");
      check();
      return pressed.focus();
    }
    words.value = "";
    typing.save();
    ticks.value = "";
    keptTicks.save();
    say("");
    const line = el("p", {}, NEXT[result.claude](result));
    const see = button("go ask-see", "See what Claude says", () => openTalk(), { hidden: result.claude !== "waiting" });
    const next = el("div", { className: "ask-next", role: "status", tabIndex: -1 }, line, see);
    if (result.claude === "told") telling.set(key, { line, see });
    node.dataset.answered = "yes";
    node.replaceChildren(title(question), next);
    next.focus({ preventScroll: true });
    node.scrollIntoView({ block: "nearest" });
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    if (!send.disabled) sendAnswer(send, words.value.trim() || null);
  };
  if (none) none.onclick = () => sendAnswer(none, NONE_OF_THESE);
  node.append(
    ...[
      title(question),
      question.detail && el("p", { className: "ask-detail" }, question.detail),
      shared(question.show),
      form,
    ].filter(Boolean),
  );
  return node;
}

const title = ({ key, ask: text }) => el("h2", { className: "ask-title", id: `ask-${key}-title`, tabIndex: -1 }, text);

function letUnpick(form, changed) {
  let last = form.querySelector(".ask-mark:checked");
  form.addEventListener("click", ({ target }) => {
    if (!target.matches?.(".ask-mark")) return;
    if (target === last) target.checked = false;
    last = target.checked ? target : null;
    changed();
  });
}

function shared(show) {
  if (!show.length) return null;
  return el("div", { className: "ask-shared" }, ...show.map((item) => captioned(item, preview(item, item.caption))));
}

function card({ key, several }, { number, label, detail, show }, node) {
  const mark = el("input", {
    type: several ? "checkbox" : "radio",
    className: "ask-mark",
    name: `ask-${key}`,
    id: `ask-${key}-${number}`,
    value: number,
  });
  const media = show.map((item) => {
    const playsByItself = item.is_effect_example && !prefersStillness();
    const pickable = item.kind === "picture" || item.kind === "colours" || playsByItself;
    const made = preview(item, label, { isNamedAround: pickable });
    if (LAID_OUT.has(item.kind) && item.src) shapeFrom(made, node);
    const box = pickable ? el("label", { htmlFor: mark.id, className: "ask-shown" }, made) : el("div", { className: "ask-shown" }, made);
    box.classList.add(`ask-${item.kind}`);
    return captioned(item, box);
  });
  return el(
    "div",
    { className: show.length ? "ask-card" : "ask-card ask-bare" },
    ...media,
    el(
      "label",
      { className: "ask-name", htmlFor: mark.id },
      mark,
      el("span", {}, label, detail && el("span", { className: "ask-small" }, detail)),
    ),
  );
}

const captioned = ({ caption }, box) =>
  caption ? el("figure", { className: "ask-figure" }, box, el("figcaption", {}, caption)) : box;

function preview({ kind, src, caption, colours, is_effect_example: isExample }, name, { isNamedAround = false } = {}) {
  if (kind === "colours") return swatches(colours, isNamedAround ? null : (caption ?? "Colours"));
  if (!src) return el("span", { className: "ask-gone" }, "This preview was cleaned away.");
  if (kind === "picture") return el("img", { src, alt: isNamedAround ? "" : (caption ?? ""), draggable: false });
  if (isExample) return exampleVideo(src, isNamedAround ? null : (name ?? "Example"));
  if (kind === "video") return el("video", { src, controls: true, playsInline: true, preload: "metadata" });
  return el("audio", { src, controls: true, preload: "metadata" });
}

function exampleVideo(src, name) {
  const video = el("video", { src, muted: true, loop: true, playsInline: true, preload: "metadata" });
  if (name) video.ariaLabel = name;
  if (prefersStillness()) video.controls = true;
  else {
    video.tabIndex = -1;
    playWhenSeen(video);
  }
  return video;
}

function swatches(colours, name) {
  const strip = el("span", { className: "ask-swatches" });
  if (name) Object.assign(strip, { role: "img", ariaLabel: name });
  else strip.ariaHidden = "true";
  for (const colour of colours) {
    const swatch = el("span", { title: colour });
    swatch.style.background = colour;
    strip.append(swatch);
  }
  return strip;
}

function shapeFrom(media, node) {
  const learn = () => {
    const width = media.naturalWidth ?? media.videoWidth;
    const height = media.naturalHeight ?? media.videoHeight;
    if (!width || !height) return;
    const shape = Math.min(width / height, Number(node.dataset.shape ?? Infinity));
    node.dataset.shape = shape;
    node.style.setProperty("--ask-shape", shape);
    node.classList.toggle("ask-tall", shape < 1);
  };
  media.addEventListener(media.tagName === "IMG" ? "load" : "loadedmetadata", learn);
}

function showAnswers(answered) {
  page.answers.hidden = !answered.length;
  draw(page.answers, answered, () => [el("summary", {}, "Your last answers"), el("ul", {}, ...answered.map(past))]);
}

function past({ ask: text, options, answer }) {
  const labels = options.filter(({ number }) => answer?.picked.includes(number)).map(({ label }) => label);
  const given = [labels.join(", "), answer?.words && `“${answer.words}”`].filter(Boolean).join(" · ");
  return el("li", {}, el("span", {}, text), el("b", {}, given));
}

window.addEventListener("hashchange", () => {
  if (location.hash === "#ask") return;
  for (const media of $("ask").querySelectorAll("video, audio")) media.pause();
});
