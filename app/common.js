/** What every screen uses. */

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

/** Ask the server. If it can't do it, show its explanation and return nothing. */
export async function ask(path, change) {
  try {
    const headers = { "Pmag-Key": localStorage.getItem("key") ?? "" };
    const options = change && { method: "POST", headers, body: JSON.stringify(change) };
    const answer = await fetch(path, options);
    const unexpected = "Something went wrong. The terminal that runs pmag app says why.";
    const result = await answer.json().catch(() => ({ error: unexpected }));
    if (answer.ok) return result;
    say(result.error, true);
  } catch {
    say("The app isn't running. Fix: pmag app, then use the page that it opens.", true);
  }
}

/** The same, for something short. Nothing else can be clicked until it is done. */
export async function askAndWait(path, change) {
  document.body.inert = true;
  try {
    return await ask(path, change);
  } finally {
    document.body.inert = false;
  }
}

/** Fill an element again only when its data changed, so that focus and pictures stay. */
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

/** A card for each item. Only the cards whose data changed are filled again. */
export function drawAll(place, items, make) {
  while (place.children.length > items.length) place.lastChild.remove();
  items.forEach((item, n) => {
    if (!place.children[n]) place.append(el("section", { className: "card" }));
    draw(place.children[n], item, () => make(item));
  });
}

export const title = (outing) => outing.label || day(outing.date);
export const day = (date) =>
  new Date(`${date}T12:00`).toLocaleDateString("en", {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
export const count = (number, noun) => `${number} ${noun}${number === 1 ? "" : "s"}`;
// The time on the camera's own clock, so not converted to this Mac's time zone.
export const clock = (file) => file.taken?.slice(11, 16);

/** The time on this Mac of something that PocketMagpie did. */
export const time = (at) =>
  new Date(at).toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

const WHO = { "you-ui": "You, here", "you-terminal": "You, in a terminal", claude: "Claude" };
export const who = (actor) => el("span", { className: `who ${actor}` }, WHO[actor] ?? actor);

/** The names of formats and looks, without underscores. */
export const named = (name) => name.replaceAll("_", " ");

/** The reason without the kind of error, which only helps programmers. */
export const why = (reason) =>
  reason.startsWith("KeyboardInterrupt") ? "stopped" : reason.replace(/^\w+(Error|Approval|Busy): /, "");
