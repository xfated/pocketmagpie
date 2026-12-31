import { $, ask, askAndWait, draw, el, inShownPlace, keepTyping, say } from "./common.js";
import { talkIsWorking, talkReadSince, talkReads, terminalListens } from "./talk.js";

const NEXT = {
  waiting: () => "Saved. Claude is waiting for it and carries on.",
  told: () => "Saved. Telling Claude…",
  later: ({ why }) => why,
};
const CLOSED = "Claude closed this question.";
const LAID_OUT = new Set(["picture", "video"]);

const drawn = new Map();
const sent = new Set();
const telling = new Map();
let page = null;
let open = 0;
let storyCard = null;
let sentAt = 0;
const asked = { value: "" };
const keptAsked = keepTyping(asked, "story-asked");

export const waiting = () => open;
export const storyToPick = () => (storyCard?.step === "pick" ? storyCard.proposals.length : 0);

export function askedStory(story) {
  const [words = "", before] = keptAsked.kept();
  const answered = story && (story.id || (story.agreed && story.agreed.text !== before));
  if (!words || !answered) return words;
  asked.value = "";
  keptAsked.save();
  return "";
}

export function expectStory(words, before) {
  asked.value = words;
  keptAsked.save(before ?? keptAsked.kept()[1]);
  sentAt = talkReads();
}

export function storyWaits(story = storyCard) {
  if (!story) return "";
  if (story.step === "pick") return "pick";
  const writing = talkIsWorking() || terminalListens();
  if (story.step === "sent") {
    if (writing) return "claude";
    if (story.read) return "chat";
    return story.problem ? "retry" : "claude";
  }
  if (!askedStory(story) || story.step !== "none") return "";
  return writing || !talkReadSince(sentAt) ? "claude" : "chat";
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
  for (const question of asked) {
    if (drawn.has(question.key)) continue;
    const node = questionNode(question);
    drawn.set(question.key, node);
    page.list.append(node);
  }
}

const holdsAnAnswer = (node) =>
  node.querySelector(".ask-mark:checked") !== null || node.querySelector(".ask-words").value.trim() !== "";

function close(node) {
  node.dataset.closed = "yes";
  node.querySelector(".ask-send").disabled = true;
  node.querySelector(".ask-words").readOnly = true;
  node.querySelector(".ask-bar").before(el("p", { className: "ask-next", role: "status" }, CLOSED));
}

function reopen(node) {
  delete node.dataset.closed;
  node.querySelector(".ask-next").remove();
  node.querySelector(".ask-send").disabled = false;
  node.querySelector(".ask-words").readOnly = false;
}

function followUp(answered) {
  for (const answer of answered) {
    const line = telling.get(answer.key);
    if (!line) continue;
    const text = whatBecameOf(answer);
    if (line.textContent !== text) line.textContent = text;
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
  const cards = question.options.map((option) => card(question, option, node));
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
    el("div", { className: "ask-bar" }, send),
  );
  const picked = () => [...form.querySelectorAll(".ask-mark:checked")].map((mark) => Number(mark.value));
  const check = () => (send.disabled = Boolean(node.dataset.closed) || (!picked().length && !words.value.trim()));
  if (!several) letUnpick(form, check);
  const typing = keepTyping(words, `answer-${key}`);
  [words.value = ""] = typing.kept();
  check();
  form.oninput = () => {
    typing.save();
    check();
  };
  words.onkeydown = (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) form.requestSubmit(send);
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (send.disabled) return;
    send.disabled = true;
    const body = inShownPlace({ id, key, picked: picked(), words: words.value.trim() || null });
    sent.add(key);
    const result = await askAndWait("/api/question/answer", body);
    if (!result) {
      sent.delete(key);
      return check();
    }
    words.value = "";
    typing.save();
    say("");
    const next = el("p", { className: "ask-next", role: "status" }, NEXT[result.claude](result));
    if (result.claude === "told") telling.set(key, next);
    node.replaceChildren(title(question), next);
    node.scrollIntoView({ block: "nearest" });
  };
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

const title = ({ key, ask: text }) => el("h2", { className: "ask-title", id: `ask-${key}-title` }, text);

function letUnpick(form, changed) {
  let last = null;
  form.addEventListener("click", ({ target }) => {
    if (!target.matches?.(".ask-mark")) return;
    if (target === last) target.checked = false;
    last = target.checked ? target : null;
    changed();
  });
}

function shared(show) {
  if (!show.length) return null;
  return el("div", { className: "ask-shared" }, ...show.map((item) => captioned(item, preview(item))));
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
    const made = preview(item);
    if (LAID_OUT.has(item.kind) && item.src) shapeFrom(made, node);
    const pickable = item.kind === "picture" || item.kind === "colours";
    const box = pickable ? el("label", { htmlFor: mark.id, className: "ask-shown" }, made) : el("div", { className: "ask-shown" }, made);
    box.classList.add(`ask-${item.kind}`);
    return captioned(item, box);
  });
  return el(
    "div",
    { className: "ask-card" },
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

function preview({ kind, src, caption, colours }) {
  if (kind === "colours") return swatches(colours);
  if (!src) return el("span", { className: "ask-gone" }, "This preview was cleaned away.");
  if (kind === "picture") return el("img", { src, alt: caption ?? "", draggable: false });
  if (kind === "video") return el("video", { src, controls: true, playsInline: true, preload: "metadata" });
  return el("audio", { src, controls: true, preload: "metadata" });
}

function swatches(colours) {
  const strip = el("span", { className: "ask-swatches", role: "img", ariaLabel: `Colours ${colours.join(", ")}` });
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
