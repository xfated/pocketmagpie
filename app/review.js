import { $, ask, count, cutName, draftLabel, draw, el, seconds, shownFolder } from "./common.js";
import { exportFinal, work } from "./reel.js";

const video = $("draft");
let now = null;
let wanted = null;
let part = null;
let spot = null;
let remarks = [];
let drafts = [];

function decoded(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return "";
  }
}

function linkedDraft() {
  const [screen, name] = location.hash.slice(1).split("/");
  if (screen === "review" && name) wanted = decoded(name) || wanted;
}

window.addEventListener("hashchange", linkedDraft);
linkedDraft();

export async function refresh() {
  const asked = location.hash;
  const askedDraft = wanted;
  const query = new URLSearchParams(wanted && { video: wanted });
  const found = await ask(`/api/review?${query}`);
  if (!found) return false;
  if (location.hash !== asked || wanted !== askedDraft) return true;
  if (wanted === found.newest) wanted = null;
  const choices = (found.drafts ?? []).map((draft) => [draft.name, choice(draft, found.comments, found.vetting)]);
  draw($("review-which"), choices, () => which(choices));
  if (choices.length) $("review-which").firstChild.value = found.shown;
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
  show(shown);
  const place = drafts.findIndex(({ name }) => name === shown);
  const draft = drafts[place];
  const { current } = draft;
  draw($("draft-work"), [jobs, clips, ours, current], () => [
    clips.working && work(found),
    !current && el("p", { className: "quiet" }, "This draft is of an earlier cut."),
  ]);
  $("export").hidden = !current;
  draw($("clips"), now.clips, () => now.clips.map(card));
  draw($("song"), now.song, () => (now.song ? [bands(now.song), wave(now.song)] : []));
  remarks = found.comments.filter(sameCut(draft));
  $("comments-on").textContent = `Comments on revision ${cutName(draft)}`;
  $("earlier").disabled = place === drafts.length - 1;
  $("newer").disabled = place === 0;
  draw($("comments"), remarks, () => remarks.map(remark));
  follow();
  return true;
}

const sameCut = (one) => (other) => one.revision === other.revision && one.alternative === other.alternative;

function openDraft(name) {
  wanted = name;
  refresh();
}

function stepDraft(by) {
  const from = drafts.find(({ name }) => name === wanted) ?? onScreen();
  const next = drafts[drafts.indexOf(from) + by];
  if (next) openDraft(next.name);
}

function checkedWord({ not_vetted, bad }) {
  if (not_vetted) return "not checked yet";
  return bad ? "has a place judged bad" : "checked";
}

function choice(draft, comments, vetting) {
  const open = comments.filter(sameCut(draft)).filter(({ done }) => !done).length;
  const checked = draft.current && vetting && checkedWord(vetting);
  return [draftLabel(draft), open && count(open, "open comment"), checked].filter(Boolean).join(", ");
}

function which(choices) {
  if (!choices.length) return [];
  const options = choices.map(([value, text]) => el("option", { value }, text));
  const picker = el("select", { ariaLabel: "Draft" }, ...options);
  picker.addEventListener("change", () => openDraft(picker.value));
  return [picker];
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
  const here = ({ done, x, start, format }) =>
    !done && x !== null && format === draft.format && Math.abs(start - at) < 0.5;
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

function remark(comment) {
  const { id, start, end, text, x, format, done } = comment;
  const moments = end === null ? seconds(start) : `${seconds(start)} to ${seconds(end)}`;
  const about = x === null ? moments : `${moments}, on a spot`;
  const go = () => {
    const pointedOn = drafts.find((draft) => sameCut(comment)(draft) && draft.format === format);
    if (pointedOn) {
      wanted = pointedOn.name;
      show(pointedOn.name);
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
$("earlier").addEventListener("click", () => stepDraft(1));
$("newer").addEventListener("click", () => stepDraft(-1));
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
  const leaving = key === "Escape" && target === $("words") && !event.isComposing;
  if (!leaving && target.closest("input, select, textarea, dialog")) return;
  const write = () => {
    video.pause();
    $("words").focus();
  };
  const leave = () => {
    choose(null);
    $("words").blur();
    follow();
  };
  const act = { Escape: leave, " ": toggle, ArrowLeft: () => step(-1), ArrowRight: () => step(1), c: write, C: write }[key];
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
