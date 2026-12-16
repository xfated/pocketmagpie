/** The Review screen: plays a draft of a reel, with its clips and its song on a timeline. */

import { $, ask, day, draw, el, time, title } from "./common.js";
import { exportFinal, work } from "./reel.js";

const video = $("draft");
let now = null; // The timeline of the draft that shows.
let outing = null; // Whose draft that is.
let wanted = null; // An earlier draft that was picked. Without one, the newest plays.

const address = () => location.hash.split("/")[1];

export async function refresh() {
  const asked = location.hash;
  const id = address();
  if ((id ?? outing) !== outing) leave(); // An address without one keeps it.
  const query = new URLSearchParams({ ...(id && { id }), ...(wanted && { video: wanted }) });
  const found = await ask(`/api/review?${query}`);
  if (!found) return false;
  if (location.hash !== asked) return true; // Another outing was chosen meanwhile.
  outing = found.id;
  draw($("review-which"), [found.outings, found.id, found.drafts, found.shown, found.newest], () => which(found));
  now = found.timeline ?? null;
  $("cut").hidden = !now;
  draw($("review-empty"), [found.id, found.error, found.shown, found.clips?.working], () => empty(found));
  if (!now) {
    video.removeAttribute("src");
    video.load();
    return true;
  }
  const { drafts, shown, jobs, clips, ours } = found;
  show(shown);
  const current = drafts.find(({ name }) => name === shown).current;
  draw($("draft-work"), [found.id, jobs, clips, ours, current], () => [
    clips.working && work(found),
    !current && el("p", { className: "quiet" }, "This draft is of an earlier cut."),
  ]);
  $("export").hidden = !current;
  draw($("clips"), now.clips, () => now.clips.map(card));
  draw($("song"), now.song, () => (now.song ? [bands(now.song), wave(now.song)] : []));
  follow();
  return true;
}

/** Nothing of the last outing may stay while the next one is asked for. */
function leave() {
  wanted = null;
  now = null;
  $("cut").hidden = true;
  video.pause();
}

function which({ outings, id, drafts, shown, newest }) {
  if (!outings.length) {
    return [el("p", {}, "No outings yet. ", el("a", { href: "#outings" }, "Look for clips in Outings"), ".")];
  }
  const menu = el(
    "select",
    { ariaLabel: "Outing" },
    ...outings.map((each) =>
      el("option", { value: each.id }, each.label ? `${each.label}, ${day(each.date)}` : title(each)),
    ),
  );
  menu.value = id ?? "";
  menu.addEventListener("change", () => (location.hash = `#review/${menu.value}`));
  if (!drafts?.length) return [menu];
  const earlier = el(
    "select",
    { ariaLabel: "Draft" },
    ...drafts.map(({ name, revision, alternative, format, at }) =>
      el(
        "option",
        { value: name },
        `Revision ${revision}${alternative === "a" ? "" : alternative}, ${format.replaceAll("_", " ")}, ${time(at)}`,
      ),
    ),
  );
  earlier.value = shown;
  earlier.addEventListener("change", () => {
    wanted = earlier.value === newest ? null : earlier.value;
  });
  return [menu, earlier];
}

function empty({ id, error, shown, clips }) {
  if (error) return [el("p", { className: "card failed" }, error)];
  if (!id || shown) return [];
  const why = clips.working ? "A draft is being made." : "Ask Claude for a draft, or render one in Exports.";
  return [el("p", { className: "card" }, "There is no draft yet. ", why)];
}

/** Play from the same moment as the draft before. */
function show(name) {
  const source = `/made/${encodeURIComponent(name)}`;
  if (video.getAttribute("src") === source) return;
  const { currentTime, paused } = video;
  video.src = source;
  video.currentTime = currentTime;
  if (!paused) video.play();
}

const wide = (part, length) => {
  part.style.width = `${(100 * length) / now.length}%`;
  return part;
};

function card(clip) {
  // The timeline knows where the mouse clicked. The keyboard goes to the start.
  const onclick = ({ detail }) => detail || seek(clip.start);
  const src = `/still/${clip.file}?at=${(clip.in + clip.out) / 2}`;
  const shown = el("button", { onclick, ariaLabel: `Clip ${clip.slot}, ${clip.shot}` }, el("img", { src, alt: "" }));
  return wide(el("li", {}, shown), clip.length);
}

const bands = ({ bands }) =>
  el("ol", { className: "bands" }, ...bands.map(({ band, start, end }) => wide(el("li", { className: band }, band), end - start)));

function wave({ peaks, peaks_per_second: rate, beats, downbeats }) {
  const svg = (tag, values, ...children) => {
    const made = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(values)) made.setAttribute(name, value);
    made.append(...children);
    return made;
  };
  const top = peaks.map((peak, n) => `L${n / rate} ${100 - 85 * peak}`).join("");
  const lines = (times, from) => times.map((at) => `M${at} ${from}V100`).join("");
  return svg(
    "svg",
    { viewBox: `0 0 ${now.length} 100`, preserveAspectRatio: "none", "aria-hidden": true },
    svg("path", { class: "peaks", d: `M0 100${top}V100Z` }),
    svg("path", { class: "beats", d: lines(beats, 80) }),
    svg("path", { class: "downbeats", d: lines(downbeats, 0) }),
  );
}

/** Show where the draft is, and the clip that plays there. */
function follow() {
  if (!now) return;
  const at = Math.min(video.currentTime, now.length);
  const clip = now.clips.findLast(({ start }) => start <= at + 1e-3) ?? now.clips[0];
  $("playhead").style.left = `${(100 * at) / now.length}%`;
  $("clock").textContent = `${at.toFixed(1)} / ${now.length.toFixed(1)} s`;
  [...$("clips").children].forEach((part, n) => part.classList.toggle("here", now.clips[n] === clip));
  draw($("clip"), clip, () => facts(clip));
}

function facts({ slot, shot, in: start, out, speed, why }) {
  return [
    el("b", {}, `Clip ${slot}: ${shot}`),
    el("span", {}, `${start.toFixed(2)} to ${out.toFixed(2)} s`),
    speed !== 1 && el("span", {}, `${speed}× speed`),
    el("span", { className: "quiet" }, why),
  ];
}

function seek(at) {
  video.currentTime = Math.max(0, Math.min(at, now.length));
  follow();
}

/** To the beat before or after this moment. */
function step(by) {
  const beats = now.song ? now.song.beats : now.clips.map(({ start }) => start);
  const at = video.currentTime;
  const next = by > 0 ? beats.find((beat) => beat > at + 0.05) : beats.findLast((beat) => beat < at - 0.05);
  seek(next ?? (by > 0 ? now.length : 0));
}

const toggle = () => (video.paused ? video.play() : video.pause());

function animate() {
  follow();
  if (!video.paused) requestAnimationFrame(animate);
}

/** The final of this cut, after the same question as in Exports. */
async function finish() {
  const status = await ask("/api/status");
  const found = status?.outings.find(({ id }) => id === outing);
  if (found?.cut) exportFinal(found);
}

video.addEventListener("click", toggle);
$("play").addEventListener("click", toggle);
$("export").addEventListener("click", finish);
video.addEventListener("play", () => {
  $("play").textContent = "Pause";
  animate();
});
video.addEventListener("pause", () => ($("play").textContent = "Play"));
video.addEventListener("seeked", follow);
document.addEventListener("keydown", (event) => {
  const { key, target, ctrlKey, metaKey, altKey } = event;
  if ($("review").hidden || !now || ctrlKey || metaKey || altKey) return;
  if (target.closest("input, select, textarea, dialog")) return;
  const act = { " ": toggle, ArrowLeft: () => step(-1), ArrowRight: () => step(1) }[key];
  if (!act) return;
  event.preventDefault(); // Space would also press the button that has the focus.
  act();
});
$("timeline").addEventListener("click", ({ detail, clientX }) => {
  if (!detail) return;
  const { left, width } = $("timeline").getBoundingClientRect();
  seek(((clientX - left) / width) * now.length);
});
