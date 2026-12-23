export const $ = (id) => document.getElementById(id);

// Only the tab that `pmag app` opened gets the key, which every change needs.
const given = location.hash.match(/^#key=(.+)$/);
if (given) {
  localStorage.setItem("key", given[1]);
  history.replaceState(null, "", "/");
}

/** Make an element. Text is never read as HTML, so file names can't do anything. */
export function el(tag, props, ...children) {
  const made = Object.assign(document.createElement(tag), props);
  made.append(...children.filter(Boolean));
  return made;
}

export function say(text, failed = false) {
  $("message").textContent = text;
  $("message").classList.toggle("failed", failed);
}

export const APP_STOPPED = "The app isn't running. Fix: pmag app, then use the page that it opens.";
export const UNEXPECTED = "Something went wrong. The terminal that runs pmag app says why.";

export async function ask(path, change) {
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

export function draw(place, data, make) {
  const text = JSON.stringify(data);
  if (place.drawn === text) return;
  place.drawn = text;
  const opened = [...place.querySelectorAll("details")].map(({ open }) => open);
  place.replaceChildren(...make().filter(Boolean));
  place.querySelectorAll("details").forEach((part, n) => (part.open = opened[n] ?? part.open));
}

/** Changes name it, so that they can't end up in a folder that was opened since. */
export const shownFolder = () => $("folder").textContent;

export function drawAll(place, items, make) {
  while (place.children.length > items.length) place.lastChild.remove();
  items.forEach((item, n) => {
    if (!place.children[n]) place.append(el("section", { className: "card" }));
    draw(place.children[n], item, () => make(item));
  });
}

export const day = (date) =>
  new Date(`${date}T12:00`).toLocaleDateString("en", {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
export const count = (number, noun) => `${number} ${noun}${number === 1 ? "" : "s"}`;

export const time = (at) =>
  new Date(at).toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

export const cutName = ({ revision, alternative }) => `${revision}${alternative === "a" ? "" : alternative}`;

export const draftLabel = (draft) =>
  `Revision ${cutName(draft)}, ${draft.format.replaceAll("_", " ")}, ${time(draft.at)}`;

const WHO = { "you-ui": "You, here", "you-terminal": "You, in a terminal", claude: "Claude" };
export const who = (actor) => el("span", { className: `who ${actor}` }, WHO[actor] ?? actor);

export const seconds = (length) => `${length.toFixed(1)} s`;

export const named = (name) => name.replaceAll("_", " ");

export const why = (reason) =>
  reason.startsWith("KeyboardInterrupt") ? "stopped" : reason.replace(/^\w+(Error|Approval|Busy): /, "");

export async function openRecent(path) {
  if (await askAndWait("/api/folder/open", { path })) {
    say("");
    location.reload();
  }
}
