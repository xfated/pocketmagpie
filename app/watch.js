import { $, ask, button, draw, el, icon } from "./common.js";
import { drawChanges } from "./changes.js";
import { draftTitle, loadVersions, openDrafts, openKeys, refreshDrafts } from "./drafts.js";
import { filmStrip, firstFrameFrom, frameAt, middleOfFrame } from "./film.js";
import { noteBox } from "./notes.js";
import { player } from "./player.js";
import { openedSheet } from "./sheet.js";
import { timeline } from "./strip.js";
import { drawNoDraft, drawTop, drawWarnings, drawWork } from "./watch-head.js";

const SPEEDS = [
  [1, "Normal speed"],
  [0.5, "Half speed"],
  [0.25, "Quarter speed"],
];
const NEAR_A_NOTE = 0.5;
const SMALLEST_PICTURE_PIXELS = 220;
const WIDE_RATIO = 16 / 9;
const BELOW_THE_NOTE_BOX_PIXELS = 8;
const DRIFT_WHILE_PLAYING = 0.3;

const page = $("watch");
const draftVideo = el("video", { ariaLabel: "Your draft. Tap the picture to point at something." });
const inspoVideo = el("video", { ariaLabel: "Your inspo video at the same moment" });
const draft = player(draftVideo, { silent: false });
const inspo = player(inspoVideo, { silent: true });
const both = [draft, inspo];

let state = null;
let reference = null;
let versions = [];
let at = 0;
let loaded = "";
let speed = 0;
let framing = false;
let beside = true;
let peeking = null;
let frameRequest = 0;
let asks = 0;

const bar = el("div", { className: "bar" });
const told = el("div", { className: "warnings" });
const empty = el("div", { className: "empty" });
const topRow = el("div", { className: "top" });
const work = el("div", { className: "work-place" });
const spots = el("div", { className: "spots", ariaHidden: "true" });
const draftScreen = el("div", { className: "screen mine" }, draftVideo, spots, el("span", { className: "label" }));
const theirs = el("div", { className: "screen theirs", hidden: true }, inspoVideo, el("span", { className: "label" }, "Your inspo"));
const duo = el("div", { className: "duo" }, draftScreen, theirs);
const playButton = button("playpause", "", toggle);
const strip = timeline({ onSeek: seek, onDrag: halt });
const road = el("div", { className: "road" }, playButton, strip.node);
const line = el("p", { className: "shot" });
const film = filmStrip({ onFrame: (frame) => seek(middleOfFrame(frame, state.data.fps), film), onGrab: halt });
const speedButton = button("chip", SPEEDS[0][1], () => setSpeed((speed + 1) % SPEEDS.length));
const besideButton = button("chip", "Beside my inspo", () => {
  beside = !beside;
  layout();
  wake();
});
const frames = el(
  "section",
  { className: "frames", ariaLabel: "Frame by frame", hidden: true },
  el(
    "div",
    { className: "reel" },
    button("arrow", "‹", () => stepFrame(-1), { ariaLabel: "Back one frame" }),
    film.node,
    button("arrow", "›", () => stepFrame(1), { ariaLabel: "Forward one frame" }),
  ),
  el("div", { className: "row" }, speedButton, besideButton, button("chip done", "Done", () => toggleFrames())),
);
const framesLink = button("link frames-link", "Frame by frame", () => toggleFrames());
framesLink.append(" ", el("kbd", {}, "F"));
const notes = noteBox({ now, onStart: halt, onGo: goTo, onMark: follow });
const keysLink = button("link keys-link", "Keyboard shortcuts", openKeys);
keysLink.append(" ", el("kbd", {}, "?"));
const stage = el(
  "div",
  { className: "stage", hidden: true },
  topRow,
  work,
  duo,
  road,
  el("div", { className: "under-road" }, line, framesLink),
  frames,
  notes.quick,
  notes.form,
  notes.list,
  keysLink,
);
page.append(bar, told, empty, stage);

const linkedDraft = () => {
  const [screen, ...name] = location.hash.slice(1).split("/");
  if (screen !== "watch" || !name.length) return "";
  try {
    return decodeURIComponent(name.join("/"));
  } catch {
    return "";
  }
};

function openDraft(name) {
  const hash = name === state.found.newest ? "#watch" : `#watch/${encodeURIComponent(name)}`;
  if (location.hash !== hash) location.hash = hash;
}

export async function refresh() {
  const asked = location.hash;
  const mine = ++asks;
  const stale = () => mine !== asks || location.hash !== asked;
  const query = new URLSearchParams(linkedDraft() && { video: linkedDraft() });
  const [found, scenes] = await Promise.all([ask(`/api/review?${query}`), ask("/api/scenes")]);
  if (!found || !scenes) return false;
  if (stale()) return true;
  const shown = found.drafts?.find(({ name }) => name === found.shown);
  const data = found.timeline;
  const ofNewestCut = !shown || shown.current || (await isTheCut(shown));
  const ideas = found.drafts && !found.drafts.length ? await ask("/api/pitches") : null;
  await offer(found.reference);
  if (stale()) return true;
  drawChanges(bar, scenes);
  drawWarnings(told, found, shown);
  drawNoDraft(empty, found, ideas);
  stage.hidden = !data || !shown;
  if (stage.hidden) {
    unload();
    state = null;
    return true;
  }
  const names = new Map(scenes.scenes.map(({ id, name }) => [id, name]));
  state = { found, shown, data: { ...data, name: shown.name }, names, scenes, ofNewestCut };
  showNotes();
  load(shown, data);
  drawTop(topRow, state, chooseDraft);
  draftScreen.lastChild.textContent = draftTitle(shown);
  drawWork(work, found);
  layout();
  refreshDrafts(sheetState());
  return true;
}

async function isTheCut({ alternative, revision }) {
  const status = await ask("/api/status");
  const cut = status?.project?.cut;
  return cut?.alternative === alternative && cut?.revision === revision;
}

async function offer(found) {
  const given = typeof found === "string" ? { name: found } : found;
  const name = given?.name ?? null;
  if (name === (reference?.name ?? null)) return;
  uncover();
  reference = name ? { ...given } : null;
  inspo.load(name && `/reference/${encodeURIComponent(name)}`);
  if (!name) return;
  if (reference.fps && reference.duration) return;
  const project = await ask("/api/project");
  const listed = Array.isArray(project?.references) && project.references.find((each) => each.name === name);
  if (listed && reference?.name === name) reference = { ...listed, ...reference };
}

const sheetState = () => ({ drafts: state.found.drafts, shown: state.shown, versions, onOpen: openDraft });

async function chooseDraft() {
  halt();
  versions = await loadVersions();
  if (state) openDrafts(sheetState());
}

function load(shown, data) {
  draftVideo.dataset.format = shown.format;
  if (loaded === shown.name) return;
  const resume = loaded && draft.playing;
  loaded = shown.name;
  notes.clear();
  draft.load(`/made/${encodeURIComponent(shown.name)}`);
  draftVideo.defaultPlaybackRate = draftVideo.playbackRate = SPEEDS[speed][0];
  seek(Math.min(at, data.length));
  if (resume) toggle();
}

function unload() {
  if (!loaded) return;
  loaded = "";
  draft.load(null);
}

const openNote = ({ done, liked, sort }) => !done && (!liked || sort?.keep);

function notesShown() {
  const { alternative, revision } = state.shown;
  const made = (one) => one?.alternative === alternative && one?.revision === revision;
  return state.found.comments.filter((note) => made(note) || made(note.done)).sort((a, b) => a.start - b.start);
}

function showNotes() {
  const all = notesShown();
  notes.show(all);
  strip.show(state.data, all.filter(openNote));
}

function layout() {
  const inspoShown = Boolean(reference);
  const two = inspoShown && framing && beside;
  frames.hidden = !framing;
  framesLink.hidden = framing;
  besideButton.hidden = !inspoShown;
  besideButton.ariaPressed = String(beside);
  duo.classList.toggle("two", two);
  duo.classList.toggle("peek", Boolean(peeking) && inspoShown);
  theirs.hidden = !two && !(peeking && inspoShown);
  theirs.style.left = peeking ? `${draftScreen.offsetLeft}px` : "";
  theirs.style.width = peeking ? `${draftScreen.offsetWidth}px` : "";
  if (framing && state) {
    const { data, shown } = state;
    const seconds = reference.duration ?? reference.length;
    const theirsFrames = two && reference.fps && seconds && {
      film: reference.film ?? data.film,
      name: reference.name,
      inspo: true,
      fps: reference.fps,
      frames: Math.round(seconds * reference.fps),
    };
    film.show(
      { film: data.film, name: shown.name, fps: data.fps, frames: data.frames },
      theirsFrames || null,
      data.clips.slice(1).map(({ start }) => firstFrameFrom(start, data.fps)),
      Math.max(ratioOf(draftVideo), two ? ratioOf(inspoVideo) : 0) || WIDE_RATIO,
    );
  }
  fitPicture();
  follow();
}

function fitPicture() {
  if (page.hidden || stage.hidden || notes.typing || peeking) return;
  const gap = parseFloat(getComputedStyle(stage).rowGap) || 0;
  const quickNotes = notes.quick.hidden ? 0 : notes.quick.offsetHeight + gap;
  const noteBoxEnd = notes.form.getBoundingClientRect().bottom + scrollY - quickNotes;
  const framePadding = draftScreen.offsetHeight - draftVideo.offsetHeight;
  const everythingElse = noteBoxEnd - duo.offsetHeight + framePadding;
  const spare = Math.floor(innerHeight - everythingElse - BELOW_THE_NOTE_BOX_PIXELS);
  page.style.setProperty("--picture", `${Math.max(SMALLEST_PICTURE_PIXELS, spare)}px`);
}

function refit() {
  requestAnimationFrame(() => {
    fitPicture();
    follow();
  });
}

const ratioOf = (video) => video.videoWidth / video.videoHeight || 0;

function shapeScreen(video) {
  video.parentElement.style.setProperty("--ratio", ratioOf(video) || "");
  if (framing) layout();
  refit();
}

function clamped(time) {
  const { fps, frames: total } = state.data;
  return middleOfFrame(Math.max(0, Math.min(frameAt(time, fps), total - 1)), fps);
}

function seek(time, from) {
  if (!state) return;
  at = clamped(time);
  if (from !== film) film.release();
  if (notes.spot && Math.abs(notes.spot.at - at) > 0.01) notes.unpoint();
  for (const each of both) each.seek(at);
  follow();
}

function halt() {
  if (!draft.playing) return;
  draftVideo.pause();
  seek(draftVideo.currentTime);
}

function toggle() {
  if (!state) return;
  if (draft.playing) return halt();
  draft.stopWaking();
  notes.unpoint();
  film.release();
  if (frameAt(at, state.data.fps) >= state.data.frames - 1) at = 0;
  draftVideo.currentTime = at;
  draftVideo.play().catch(() => {});
  animate();
}

function animate() {
  cancelAnimationFrame(frameRequest);
  if (draft.playing) at = Math.min(draftVideo.currentTime, state.data.length);
  follow();
  if (draft.playing) frameRequest = requestAnimationFrame(animate);
}

function shotAt(time) {
  const { clips, fps } = state.data;
  return Math.max(0, clips.findLastIndex(({ start }) => firstFrameFrom(start, fps) <= frameAt(time, fps)));
}

function now() {
  if (!state) return { at, draft: null };
  return { at, draft: state.shown, length: state.data.length, shot: state.data.clips[shotAt(at)] };
}

function step(times, by) {
  const next = by > 0 ? times.find((time) => time > at + 0.05) : times.findLast((time) => time < at - 0.05);
  seek(next ?? (by > 0 ? state.data.length : 0));
}

const starts = () => state.data.clips.map(({ start }) => start);
const stepBeat = (by) => step(state.data.song ? state.data.song.beats : starts(), by);

function stepShot(by) {
  const to = state.data.clips[shotAt(at) + by];
  if (to) seek(middleOfFrame(firstFrameFrom(to.start, state.data.fps), state.data.fps));
}

function stepFrame(by) {
  halt();
  seek(middleOfFrame(frameAt(at, state.data.fps) + by, state.data.fps));
}

function setSpeed(chosen) {
  speed = chosen;
  const [rate, name] = SPEEDS[speed];
  speedButton.textContent = name;
  for (const { video } of both) video.defaultPlaybackRate = video.playbackRate = rate;
}

function toggleFrames() {
  framing = !framing;
  if (!framing) setSpeed(0);
  else halt();
  film.release();
  layout();
  wake();
}

function goTo(note) {
  halt();
  notes.clear();
  seek(note.start);
}

function wake() {
  for (const each of both) each.wake(() => each.seek(at));
}

function keepInStep() {
  if (inspo.waking) return;
  const end = inspoVideo.duration || Infinity;
  const playing = draft.playing && !theirs.hidden && at < end;
  if (!playing) {
    if (!inspoVideo.paused) {
      inspoVideo.pause();
      inspo.seek(at);
    }
    return;
  }
  if (Math.abs(inspoVideo.currentTime - at) > DRIFT_WHILE_PLAYING) inspo.seek(at);
  if (inspoVideo.paused) inspoVideo.play().catch(() => {});
}

function follow() {
  if (!state) return;
  keepInStep();
  const marked = notes.part();
  strip.follow(at, marked);
  notes.follow(at);
  showPlayButton();
  showLine();
  showSpots();
  if (framing) film.centre(frameAt(at, state.data.fps));
}

function showPlayButton() {
  const label = draft.playing ? "Pause" : "Play";
  if (playButton.ariaLabel === label) return;
  playButton.ariaLabel = label;
  playButton.replaceChildren(icon(label.toLowerCase()));
}

function showLine() {
  const { data, names } = state;
  const n = shotAt(at);
  const { file, why, start, length } = data.clips[n];
  const name = names.get(file) ?? `Shot ${n + 1}`;
  const first = firstFrameFrom(start, data.fps);
  const total = firstFrameFrom(start + length, data.fps) - first;
  const words = framing ? `Shot ${n + 1}, frame ${frameAt(at, data.fps) - first + 1} of ${total}` : (why ?? "");
  draw(line, [name, words], () => [el("b", {}, name), " ", el("span", { className: "soft" }, words)]);
}

function picture() {
  const { clientWidth, clientHeight, videoWidth, videoHeight, offsetLeft, offsetTop } = draftVideo;
  const scale = Math.min(clientWidth / videoWidth, clientHeight / videoHeight);
  const width = videoWidth * scale;
  const height = videoHeight * scale;
  return { left: offsetLeft + (clientWidth - width) / 2, top: offsetTop + (clientHeight - height) / 2, width, height };
}

function showSpots() {
  const { format } = state.shown;
  const here = (note) => note.x !== null && note.format === format && Math.abs(note.start - at) < NEAR_A_NOTE;
  const found = [...notesShown().filter(openNote).filter(here), ...(notes.spot ? [notes.spot] : [])];
  const box = found.length && draftVideo.videoWidth ? picture() : null;
  draw(spots, [box && found, box], () =>
    (box ? found : []).map(({ x, y }) => {
      const pin = el("i", { className: "pin" });
      pin.style.left = `${box.left + x * box.width}px`;
      pin.style.top = `${box.top + y * box.height}px`;
      return pin;
    }),
  );
}

function point({ clientX, clientY }) {
  if (!state || !draftVideo.videoWidth || draft.waking) return;
  const box = picture();
  const outer = draftScreen.getBoundingClientRect();
  const x = (clientX - outer.left - draftScreen.clientLeft - box.left) / box.width;
  const y = (clientY - outer.top - draftScreen.clientTop - box.top) / box.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) return;
  halt();
  notes.point({ x, y, at });
  follow();
  notes.write();
}

function cover(code) {
  if (!reference) return;
  peeking = code;
  layout();
  inspo.seek(at);
}

function uncover() {
  if (!peeking) return;
  peeking = null;
  layout();
}

draftVideo.addEventListener("click", point);
draftVideo.addEventListener("play", () => draft.waking || animate());
draftVideo.addEventListener("pause", () => draft.waking || follow());
draftVideo.addEventListener("timeupdate", () => {
  if (!state || !draft.playing) return;
  at = Math.min(draftVideo.currentTime, state.data.length);
  follow();
});
draftVideo.addEventListener("ended", () => state && seek(state.data.length));
draftVideo.addEventListener("loadedmetadata", () => shapeScreen(draftVideo));
draftVideo.addEventListener("loadeddata", follow);
inspoVideo.addEventListener("loadedmetadata", () => {
  shapeScreen(inspoVideo);
  inspo.seek(at);
});
page.addEventListener("pointerdown", ({ pointerType }) => pointerType !== "mouse" && wake(), true);

for (const released of ["blur", "pagehide", "hashchange", "visibilitychange"]) window.addEventListener(released, uncover);
document.addEventListener("keyup", ({ code, key }) => {
  if (code === peeking || key === "Meta") uncover();
});
window.addEventListener("hashchange", () => {
  if (location.hash.slice(1).split("/")[0] === "watch") return;
  halt();
  notes.leave();
});
window.addEventListener("resize", refit);
const resized = new ResizeObserver(refit);
for (const each of [page, $("notices"), $("message")]) resized.observe(each);

const KEYS = {
  " ": toggle,
  ArrowLeft: () => stepBeat(-1),
  ArrowRight: () => stepBeat(1),
  ",": () => stepFrame(-1),
  ".": () => stepFrame(1),
  "[": () => stepShot(-1),
  "]": () => stepShot(1),
  f: toggleFrames,
  c: () => notes.write(),
  x: () => notes.takeOut(),
  k: () => notes.keep(),
  "?": openKeys,
};
const HELD_DOWN_MAY_REPEAT = ["ArrowLeft", "ArrowRight", ",", ".", "[", "]"];

function escape() {
  if (notes.typing || notes.spot || notes.part()) notes.leave();
  else if (framing) toggleFrames();
  follow();
}

document.addEventListener("keydown", (event) => {
  const { key, code, target, ctrlKey, metaKey, altKey, repeat, isComposing } = event;
  if (page.hidden || !state || ctrlKey || metaKey || altKey || isComposing || openedSheet()) return;
  if (key === "Escape") {
    if (!target.closest("#talk, dialog")) escape();
    return;
  }
  if (target.closest("input, select, textarea, dialog, #talk")) return;
  const name = key.length === 1 ? key.toLowerCase() : key;
  if (name !== "r" && !KEYS[name]) return;
  event.preventDefault(); // Space would also press the button that has the focus.
  if (repeat && !HELD_DOWN_MAY_REPEAT.includes(name)) return;
  if (name === "r") cover(code);
  else KEYS[name]();
});
