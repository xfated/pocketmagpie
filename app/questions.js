import { $, ask, askAndWait, el, say, shownFolder } from "./common.js";

const NEXT = {
  waiting: "Saved. Claude is waiting for it and carries on now.",
  told: "Saved. Claude has been told and carries on from your answer.",
  later: "Saved. Claude couldn't be told from here, so it reads your answer when you next write to it in its terminal.",
};
const LAID_OUT = new Set(["picture", "video"]);

const drawn = new Map();
const sent = new Set();
let page = null;
let open = 0;

export const waiting = () => open;

export async function refresh() {
  const found = await ask("/api/questions");
  if (!found) return false;
  page ??= build();
  const asked = found.open.filter(({ id }) => !sent.has(id));
  open = asked.length;
  arrange(asked);
  page.none.hidden = drawn.size > 0;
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
  const ids = new Set(asked.map(({ id }) => id));
  for (const [id, node] of drawn) {
    if (ids.has(id) || sent.has(id)) continue;
    node.remove();
    drawn.delete(id);
  }
  for (const question of asked) {
    if (drawn.has(question.id)) continue;
    const node = draw(question);
    drawn.set(question.id, node);
    page.list.append(node);
  }
}

function draw(question) {
  const { id, several } = question;
  const node = el("section", { className: "ask-question" });
  const words = el("textarea", {
    className: "ask-words",
    id: `ask-${id}-words`,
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
  options.setAttribute("aria-labelledby", `ask-${id}-title`);
  const form = el(
    "form",
    { className: "ask-form" },
    several && el("p", { className: "ask-hint" }, "Pick as many as you like."),
    options,
    el("div", { className: "ask-bar" }, send),
  );
  const picked = () => [...form.querySelectorAll(".ask-mark:checked")].map((mark) => Number(mark.value));
  const check = () => (send.disabled = !picked().length && !words.value.trim());
  if (!several) letUnpick(form, check);
  form.oninput = check;
  form.onchange = check;
  words.onkeydown = (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) form.requestSubmit(send);
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (send.disabled) return;
    send.disabled = true;
    const body = { folder: shownFolder(), id, picked: picked(), words: words.value.trim() || null };
    sent.add(id);
    const result = await askAndWait("/api/question/answer", body);
    if (!result) {
      sent.delete(id);
      return check();
    }
    say("");
    open = Math.max(0, open - 1);
    node.replaceChildren(
      title(question),
      el("p", { className: "ask-next", role: "status" }, NEXT[result.claude] ?? "Saved."),
    );
    node.scrollIntoView({ block: "nearest" });
  };
  node.append(
    title(question),
    ...[question.detail && el("p", { className: "ask-detail" }, question.detail)].filter(Boolean),
    ...[shared(question.show)].filter(Boolean),
    form,
  );
  return node;
}

const title = ({ id, ask: text }) => el("h2", { className: "ask-title", id: `ask-${id}-title` }, text);

function letUnpick(form, changed) {
  let last = null;
  form.addEventListener("click", ({ target }) => {
    if (!target.matches?.(".ask-mark")) return;
    if (target === last) target.checked = false;
    last = target.checked ? target : null;
    changed();
  });
}

function shared(show = []) {
  if (!show.length) return null;
  return el("div", { className: "ask-shared" }, ...show.map((item) => captioned(item, preview(item))));
}

function card({ id, several }, { number, label, detail, show = [] }, node) {
  const mark = el("input", {
    type: several ? "checkbox" : "radio",
    className: "ask-mark",
    name: `ask-${id}`,
    id: `ask-${id}-${number}`,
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
    node.classList.toggle("ask-wide", shape >= 1);
  };
  media.addEventListener(media.tagName === "IMG" ? "load" : "loadedmetadata", learn);
}

function showAnswers(answered) {
  const place = page.answers;
  const text = JSON.stringify(answered);
  place.hidden = !answered.length;
  if (place.drawn === text) return;
  place.drawn = text;
  place.replaceChildren(el("summary", {}, "Your last answers"), el("ul", {}, ...answered.map(past)));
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
