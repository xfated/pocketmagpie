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

export function icon(name) {
  const SVG = "http://www.w3.org/2000/svg";
  const drawn = document.createElementNS(SVG, "svg");
  const use = document.createElementNS(SVG, "use");
  drawn.setAttribute("aria-hidden", "true");
  drawn.setAttribute("class", `icon ${name}`);
  use.setAttribute("href", `#${name}`);
  if (name === "mark") drawn.setAttribute("viewBox", $("mark").getAttribute("viewBox"));
  drawn.append(use);
  return drawn;
}

export const picture = (src) => el("img", { src, alt: "", loading: "lazy", draggable: false });

export function say(text, failed = false) {
  for (const place of [$("message"), $("sheet").open && $("sheet-said")]) {
    if (!place) continue;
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

export const APP_STOPPED = "PocketMagpie isn't running. Start it again, then use the page that it opens.";
export const UNEXPECTED = "Something went wrong in PocketMagpie. Try again, or ask Claude about it.";

export async function ask(path, change) {
  if (change) forgetSheetProblem();
  try {
    const headers = { "Pmag-Key": localStorage.getItem("key") ?? "" };
    const options = change && { method: "POST", headers, body: JSON.stringify(change) };
    const answer = await fetch(path, options);
    const result = await answer.json().catch(() => ({ error: UNEXPECTED }));
    if (answer.ok) return result;
    say(result.error, true);
  } catch {
    say(APP_STOPPED, true);
  }
}

export async function askAndWait(path, change) {
  document.body.inert = true;
  try {
    return await ask(path, change);
  } finally {
    document.body.inert = false;
  }
}

let folder = "";
export const shownFolder = () => folder;
export const showFolder = (path) => (folder = path);

export const post = (path, change = {}) => ask(path, { folder, ...change });

export function draw(place, data, make) {
  const text = JSON.stringify(data);
  if (place.drawn === text) return false;
  place.drawn = text;
  const focused = place.contains(document.activeElement) && document.activeElement.id;
  const opened = new Map([...place.querySelectorAll("details[id]")].map(({ id, open }) => [id, open]));
  place.replaceChildren(...make().filter(Boolean));
  for (const [id, open] of opened) if ($(id)) $(id).open = open;
  if (focused) $(focused)?.focus({ preventScroll: true });
  return true;
}

export const count = (number, noun) => `${number} ${noun}${number === 1 ? "" : "s"}`;

export const clock = (seconds) => {
  const whole = Math.floor(seconds + 1e-6);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
};

export const named = (name) => name.replaceAll("_", " ");

export const why = (reason) =>
  reason.startsWith("KeyboardInterrupt") ? "stopped" : reason.replace(/^\w+(Error|Approval|Busy): /, "");

export const refreshNow = () => window.dispatchEvent(new Event("pmag:changed"));

export async function change(path, what) {
  const result = await post(path, what);
  if (result) refreshNow();
  return result;
}
