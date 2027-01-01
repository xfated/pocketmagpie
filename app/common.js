export const $ = (id) => document.getElementById(id);

// Only the tab that `pmag app` opened gets the key, which every change needs.
const given = location.hash.match(/^#key=(.+)$/);
if (given) {
  localStorage.setItem("key", given[1]);
  history.replaceState(null, "", "/");
}

export function el(tag, props, ...children) {
  const made = Object.assign(document.createElement(tag), props);
  made.append(...children.filter(Boolean));
  return made;
}

export const button = (className, text, onclick, more = {}) =>
  el("button", { type: "button", className, onclick, ...more }, text);

export function svg(tag, attributes, ...children) {
  const made = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) made.setAttribute(name, value);
  made.append(...children);
  return made;
}

export function icon(name) {
  const attributes = { "aria-hidden": "true", class: `icon ${name}` };
  if (name === "mark") attributes.viewBox = $("mark").getAttribute("viewBox");
  return svg("svg", attributes, svg("use", { href: `#${name}` }));
}

export const stillAt = (file, at) => `/still/${encodeURIComponent(file)}?at=${at}`;
export const posterOf = (name) => `/poster/${encodeURIComponent(name)}`;
export const picture = (src) => el("img", { src, alt: "", loading: "lazy", draggable: false });

const isAlreadyAlerted = (text) =>
  [...document.querySelectorAll('[role="alert"]')].some((alert) => alert.textContent === text && alert.checkVisibility());

export function say(said, failed = false) {
  const text = said === APP_STOPPED && isAlreadyAlerted(said) ? "" : said;
  for (const place of [$("message"), $("sheet").open && $("sheet-said")]) {
    if (!place || (place.textContent === text && place.classList.contains("failed") === failed)) continue;
    place.textContent = text;
    place.classList.toggle("failed", failed);
  }
}

function forgetSheetProblem() {
  const place = $("sheet-said");
  if (place?.classList.contains("failed")) place.textContent = "";
}

export const prefersStillness = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

export const facts = (pairs) =>
  el(
    "dl",
    { className: "facts" },
    ...pairs.filter(([, value]) => value).flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]),
  );

export const APP_STOPPED = "PocketMagpie isn’t running. Start it again, then use the page that it opens.";
export const whyItFailed = () => $("message").textContent || APP_STOPPED;
export const UNEXPECTED = "Something went wrong in PocketMagpie. Try again, or ask Claude about it.";

export async function answerOf(path, change) {
  if (change) forgetSheetProblem();
  try {
    const headers = { "Pmag-Key": localStorage.getItem("key") ?? "" };
    const options = change && { method: "POST", headers, body: JSON.stringify(change) };
    const answer = await fetch(path, options);
    const result = await answer.json().catch(() => ({ error: UNEXPECTED }));
    return answer.ok ? { result } : { error: result.error };
  } catch {
    return { error: APP_STOPPED, unreachable: true };
  }
}

export async function ask(path, change) {
  const { result, error } = await answerOf(path, change);
  if (error) say(error, true);
  return result;
}

export async function answerAndWait(path, change) {
  document.body.inert = true;
  try {
    return await answerOf(path, change);
  } finally {
    document.body.inert = false;
  }
}

export async function askAndWait(path, change) {
  const { result, error } = await answerAndWait(path, change);
  if (error) say(error, true);
  return result;
}

let folder = "";
let workflow = null;
export const shownFolder = () => folder;
export const shownWorkflow = () => workflow;
export const showPlace = (path, id) => {
  folder = path;
  workflow = id;
};
export const inShownPlace = (change) => ({ folder, workflow, ...change });

export const post = (path, change) => ask(path, inShownPlace(change));

export function keepTyping(box, name) {
  const key = () => `${name}:${folder}:${workflow}`;
  return {
    save: (...more) =>
      box.value.trim() ? sessionStorage.setItem(key(), JSON.stringify([box.value, ...more])) : sessionStorage.removeItem(key()),
    kept: () => JSON.parse(sessionStorage.getItem(key()) ?? "[]"),
  };
}

export const madeVideo = (name) => `/made/${encodeURIComponent(name)}`;

export function write(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

export function sayUnder(place, words) {
  const appears = place.hidden && Boolean(words);
  place.hidden = !words;
  write(place, words);
  return appears;
}

export function draw(place, data, make) {
  const text = JSON.stringify(data);
  if (place.drawn === text) return false;
  place.drawn = text;
  const focused = place.contains(document.activeElement) && document.activeElement.id;
  const opened = new Map([...place.querySelectorAll("details[id]")].map(({ id, open }) => [id, open]));
  place.replaceChildren(...make().filter(Boolean));
  for (const [id, open] of opened) if ($(id)) $(id).open = open;
  if (focused) focusShown(place.querySelector(`#${CSS.escape(focused)}`));
  return true;
}

export function focusShown(found) {
  const fold = found?.closest("details");
  if (fold) fold.open = true;
  found?.focus({ preventScroll: true });
}

export const count = (number, noun) => `${number} ${noun}${number === 1 ? "" : "s"}`;

export const clock = (seconds) => {
  const whole = Math.floor(seconds + 1e-6);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
};

export const named = (name) => name.replaceAll("_", " ");

export const capitalised = (text) => text.charAt(0).toUpperCase() + text.slice(1);

export const span = (start, end) => `${clock(start)} to ${clock(end)}`;

export const folderName = (path) => path.split("/").at(-1) || path;

export const longDate = (date) => {
  const when = new Date(date);
  const year = when.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
  return when.toLocaleDateString("en-GB", { day: "numeric", month: "long", year });
};

const SHAPES = [
  [/^landscape/, "Wide"],
  [/vertical/, "Upright"],
  [/portrait/, "Portrait"],
  [/^square/, "Square"],
];
const RATIO_AT_END = /_(\d+)x(\d+)$/;
export function shapeName(format) {
  if (RATIO_AT_END.test(format)) {
    return capitalised(named(format.replace(RATIO_AT_END, " $1:$2")));
  }
  return SHAPES.find(([rule]) => rule.test(format))?.[1] ?? named(format);
}

export const plainReason = (reason) => reason.replace(/^\w+(Error|Approval|Busy): /, "");

export async function whileBusy(controls, work) {
  for (const each of controls) each.disabled = true;
  try {
    return await work();
  } finally {
    for (const each of controls) each.disabled = false;
  }
}

export const refreshNow = () => window.dispatchEvent(new Event("pmag:changed"));

export async function change(path, what) {
  const result = await post(path, what);
  if (result) refreshNow();
  return result;
}
