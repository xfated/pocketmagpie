import { $, ask, draw, el, seconds, shownFolder, time } from "./common.js";
import { exportFinal, work } from "./reel.js";

const video = $("draft");
let now = null;
let wanted = null;
let part = null;
let spot = null;
let remarks = [];
let drafts = [];
let newest = null;

let linked = null;

function decoded(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return "";
  }
}

function linkedDraft() {
  const name = decoded(location.hash.slice(1).split("/")[1] ?? "");
  if (name === linked) return;
  linked = name;
  if (name) wanted = name;
}

export const draftLabel = ({ revision, alternative, format, at }) =>
  `Revision ${revision}${alternative === "a" ? "" : alternative}, ${format.replaceAll("_", " ")}, ${time(at)}`;

export async function refresh() {
  const asked = location.hash;
  linkedDraft();
  const query = new URLSearchParams(wanted && { video: wanted });
  const found = await ask(`/api/review?${query}`);
  if (!found) return false;
  if (location.hash !== asked) return true;
  draw($("review-which"), [found.drafts, found.shown, found.newest], () => which(found));
  now = found.timeline ?? null;
  $("cut").hidden = !now;
  draw($("review-empty"), [found.error, found.shown, found.clips?.working], () => empty(found));
  if (!now) {
    video.removeAttribute("src");
    video.load();
    return true;
  }
  const { shown, jobs, clips, ours } = found;
  drafts = found.drafts;
  newest = found.newest;
  show(shown);
  const current = drafts.find(({ name }) => name === shown).current;
  draw($("draft-work"), [jobs, clips, ours, current], () => [
    clips.working && work(found),
    !current && el("p", { className: "quiet" }, "This draft is of an earlier cut."),
  ]);
  $("export").hidden = !current;
  draw($("grade"), [now.graded, current, shown], () => [
    now.graded && current && el("img", { src: `/grade-sheet?draft=${shown}`, alt: "Each clip before and after its grade" }),
  ]);
  draw($("clips"), now.clips, () => now.clips.map(card));
  draw($("song"), now.song, () => (now.song ? [bands(now.song), wave(now.song)] : []));
  remarks = found.comments;
  draw($("comments"), found.comments, () => found.comments.map(remark));
  follow();
  return true;
}

function which({ drafts, shown, newest }) {
  if (!drafts?.length) return [];
  const earlier = el(
    "select",
    { ariaLabel: "Draft" },
    ...drafts.map((draft) => el("option", { value: draft.name }, draftLabel(draft))),
  );
  earlier.value = shown;
  earlier.addEventListener("change", () => {
    wanted = earlier.value === newest ? null : earlier.value;
  });
  return [earlier];
}

function empty({ error, shown, clips }) {
  if (error) return [el("p", { className: "card failed" }, error)];
  if (shown) return [];
  const why = clips.working ? "A draft is being made." : "Ask Claude for a draft, or render one in Exports.";
  return [el("p", { className: "card" }, "There is no draft yet. ", why)];
}

const made = (name) => `/made/${encodeURIComponent(name)}`;

function show(name) {
  const source = made(name);
  if (video.getAttribute("src") === source) return;
  choose(null);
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
  const onclick = ({ detail }) => detail || seek(clip.start);
  const src = `/still/${clip.file}?at=${(clip.in + clip.out) / 2}`;
  const shown = el("button", { onclick, ariaLabel: `Clip ${clip.slot}, ${clip.shot}` }, el("img", { src, alt: "", draggable: false }));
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

const moment = () => part ?? [spot?.at ?? Math.min(video.currentTime, now.length), null];

const onScreen = () => drafts.find(({ name }) => video.getAttribute("src") === made(name));

function picture() {
  const { clientWidth, clientHeight, videoWidth, videoHeight } = video;
  const scale = Math.min(clientWidth / videoWidth, clientHeight / videoHeight);
  const width = videoWidth * scale;
  const height = videoHeight * scale;
  const left = video.offsetLeft + (clientWidth - width) / 2;
  return { left, top: video.offsetTop + (clientHeight - height) / 2, width, height };
}

function point({ clientX, clientY }) {
  if (!now || !video.videoWidth || !onScreen()) return;
  const box = picture();
  const outer = $("screen").getBoundingClientRect();
  const x = (clientX - outer.left - box.left) / box.width;
  const y = (clientY - outer.top - box.top) / box.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) return;
  video.pause();
  choose(null, { x, y, at: Math.min(video.currentTime, now.length) });
  follow();
  $("words").focus();
}

function markers(at) {
  const draft = onScreen();
  if (!draft || !video.videoWidth) return [];
  const here = ({ done, x, start, revision, alternative, format }) =>
    !done &&
    x !== null &&
    revision === draft.revision &&
    alternative === draft.alternative &&
    format === draft.format &&
    Math.abs(start - at) < 0.5;
  return [...remarks.filter(here), ...(spot ? [spot] : [])];
}

function mark({ x, y, text }, box) {
  const marker = el("span", { title: text ?? "New comment" });
  marker.style.left = `${box.left + x * box.width}px`;
  marker.style.top = `${box.top + y * box.height}px`;
  return marker;
}

function choose(chosen, pointed = null) {
  part = chosen;
  spot = pointed;
  $("part").hidden = !part;
  if (!part) return;
  const [start, end] = part;
  $("part").style.left = `${(100 * start) / now.length}%`;
  $("part").style.width = `${(100 * (end - start)) / now.length}%`;
}

function remark({ id, start, end, revision, alternative, text, x, format, done }) {
  const moments = end === null ? seconds(start) : `${seconds(start)} to ${seconds(end)}`;
  const about = x === null ? moments : `${moments}, on a spot`;
  const go = () => {
    const same = drafts.filter((each) => each.revision === revision && each.alternative === alternative);
    const draft = same.find((each) => each.format === format) ?? same[0];
    if (draft) {
      wanted = draft.name === newest ? null : draft.name;
      show(draft.name);
    }
    video.pause();
    video.currentTime = start;
    refresh();
  };
  const reopen = () => ask("/api/reopen", { folder: shownFolder(), id }).then(refresh);
  return el(
    "li",
    { className: done ? "done" : "" },
    el("button", { className: "link", onclick: go }, about),
    el("span", { className: "quiet" }, `Revision ${revision}${alternative === "a" ? "" : alternative}`),
    el("span", { className: "words" }, text),
    done ? el("span", { className: "quiet" }, `Done: ${done.note}`) : el("b", {}, "Open"),
    done && el("button", { onclick: reopen }, "Open again"),
  );
}

async function comment(event) {
  event.preventDefault();
  const draft = onScreen();
  if (!draft) return;
  const [start, end] = moment();
  const about = { text: $("words").value, start, end, alternative: draft.alternative, revision: draft.revision };
  if (spot) about.spot = { x: spot.x, y: spot.y, format: draft.format };
  if (!(await ask("/api/comment", { folder: shownFolder(), ...about }))) return;
  $("comment").reset();
  choose(null);
  $("words").blur();
  refresh();
}

function follow() {
  if (!now) return;
  const at = Math.min(video.currentTime, now.length);
  const clip = now.clips.findLast(({ start }) => start <= at + 1e-3) ?? now.clips[0];
  $("playhead").style.left = `${(100 * at) / now.length}%`;
  $("clock").textContent = `${at.toFixed(1)} / ${now.length.toFixed(1)} s`;
  const single = spot ? `At ${seconds(spot.at)}, on this spot` : `At ${seconds(at)}`;
  $("moment").textContent = part ? `From ${seconds(part[0])} to ${seconds(part[1])}` : single;
  const found = markers(at);
  const box = found.length ? picture() : null;
  draw($("spots"), [found, box], () => found.map((each) => mark(each, box)));
  [...$("clips").children].forEach((item, n) => item.classList.toggle("here", now.clips[n] === clip));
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

async function finish() {
  const status = await ask("/api/status");
  if (status?.project.cut) exportFinal(status.project);
}

video.addEventListener("click", point);
$("play").addEventListener("click", toggle);
$("export").addEventListener("click", finish);
video.addEventListener("play", () => {
  spot = null;
  $("play").textContent = "Pause";
  animate();
});
video.addEventListener("pause", () => ($("play").textContent = "Play"));
video.addEventListener("seeked", () => {
  if (spot && Math.abs(video.currentTime - spot.at) > 0.01) spot = null;
  follow();
});
video.addEventListener("loadeddata", follow);
window.addEventListener("resize", follow);
document.addEventListener("keydown", (event) => {
  const { key, target, ctrlKey, metaKey, altKey } = event;
  if ($("review").hidden || !now || ctrlKey || metaKey || altKey) return;
  if (target.closest("input, select, textarea, dialog")) return;
  const write = () => {
    video.pause();
    $("words").focus();
  };
  const act = { " ": toggle, ArrowLeft: () => step(-1), ArrowRight: () => step(1), c: write, C: write }[key];
  if (!act) return;
  event.preventDefault(); // Space would also press the button that has the focus.
  act();
});
const at = (x) => {
  const { left, width } = $("timeline").getBoundingClientRect();
  return Math.max(0, Math.min(((x - left) / width) * now.length, now.length));
};
let pressed = null;
$("timeline").addEventListener("pointerdown", ({ clientX, button }) => {
  if (button === 0) pressed = clientX;
});
window.addEventListener("pointercancel", () => (pressed = null));
window.addEventListener("pointerup", ({ clientX }) => {
  if (pressed === null || !now) return;
  const from = pressed;
  pressed = null;
  if (Math.abs(clientX - from) < 5) {
    choose(null);
    seek(at(clientX));
    return;
  }
  const chosen = [at(from), at(clientX)].sort((a, b) => a - b);
  video.pause();
  seek(chosen[0]);
  choose(chosen);
  follow();
  $("words").focus();
});
$("comment").addEventListener("submit", comment);
