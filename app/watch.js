import { $, ask, button, draw, el, icon, madeVideo, refreshNow, say } from "./common.js";
import { byHandPanel, makingByHand } from "./by-hand.js";
import { drawChanges, readScenes } from "./changes.js";
import { draftTitle, loadVersions, openDrafts, openKeys, refreshDrafts } from "./drafts.js";
import { filmStrip, firstFrameFrom, frameAt, middleOfFrame } from "./film.js";
import { layersPanel } from "./layers.js";
import { noteBox } from "./notes.js";
import { player } from "./player.js";
import { openedSheet } from "./sheet.js";
import { timeline } from "./strip.js";
import { isSameMoment, isWhole } from "./subject.js";
import { talkIsWorking } from "./talk.js";
import { drawNewer, drawNoDraft, drawTop, drawWarnings, drawWork } from "./watch-head.js";

const SPEEDS = [
  [1, "Normal speed"],
  [0.5, "Half speed"],
  [0.25, "Quarter speed"],
];
const NEAR_A_NOTE = 0.5;
const SMALLEST_PICTURE_PIXELS = 220;
const SMALLEST_WIDE_PICTURE_PIXELS = 190;
const WIDE_RATIO = 16 / 9;
const ROOM_FOR_COMMENTS_BESIDE_PIXELS = 1000;
const ROOM_FOR_COMMENTS_BESIDE_A_WIDE_DRAFT_PIXELS = 1280;
const BELOW_WHAT_MUST_BE_SEEN_PIXELS = 8;
const DRIFT_WHILE_PLAYING = 0.3;
// pocketmagpie/comments.py rounds a note's start to 3 places. Change both together.
const HALF_OF_A_NOTES_ROUNDING = 0.0005;

const page = $("watch");
const draftVideo = el("video", { ariaLabel: "Your draft. Tap the picture to point at something." });
const inspoVideo = el("video", { ariaLabel: "Your inspo video at the same moment" });
const draft = player(draftVideo, { silent: false });
const inspo = player(inspoVideo, { silent: true });
const both = [draft, inspo];

let menu = null;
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
let openingNewest = false;
let madeByHand = null;

const bar = el("div", { className: "bar" });
const warnings = el("div", { className: "warnings" });
const newer = el("div", { className: "warnings" });
const empty = el("div", { className: "empty" });
const topRow = el("div", { className: "top" });
const work = el("div", { className: "work-place" });
const spots = el("div", { className: "spots", ariaHidden: "true" });
const draftLabel = el("span", { className: "label" });
const largeButton = button("large", "", toggleLarge);
const draftScreen = el("div", { className: "screen mine" }, draftVideo, spots, draftLabel, largeButton);
const theirs = el("div", { className: "screen theirs", hidden: true }, inspoVideo, el("span", { className: "label" }, "Your inspo"));
const duo = el("div", { className: "duo" }, draftScreen, theirs);
const playButton = button("playpause", "", toggle);
const strip = timeline({ onSeek: seek, onDrag: halt });
const road = el("div", { className: "road" }, playButton, strip.node);
const watching = el("div", { className: "watching" }, duo, road);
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
const byHand = byHandPanel({
  shown: whatIsShown,
  onGo: goTo,
  onChanged() {
    byHand.showList();
    follow();
    refreshNow();
  },
  onTell: (line) => notes.tell(line),
  onEmptied: () => notes.focusTitle(),
});
const layers = layersPanel({
  byHand,
  compared: () => ({ draft: state.shown.name, shot: shotAt(at) + 1, ratio: ratioOf(draftVideo) }),
  sentenceOf: whatTheClipShows,
  onLoad() {
    showNotes();
    follow();
  },
  onPick(part) {
    notes.pick(part);
    follow();
  },
});
const notes = noteBox({ layers, now, onStart: halt, onGo: goTo, onReturn: putVideoAt, onMark: follow });
const keysLink = button("link keys-link", "Keyboard shortcuts", showKeys);
keysLink.append(" ", el("kbd", {}, "?"));
const picture = el("div", { className: "picture" }, watching, line, framesLink, frames);
const viewer = el(
  "div",
  { className: "viewer" },
  picture,
  notes.panel,
  el("div", { className: "below" }, byHand.list, notes.list, keysLink),
);
const stage = el("div", { className: "stage", hidden: true }, topRow, work, viewer);
page.append(bar, warnings, newer, empty, stage);

const linkedDraft = () => {
  const [screen, ...name] = location.hash.slice(1).split("/");
  if (screen !== "watch" || !name.length) return "";
  try {
    return decodeURIComponent(name.join("/"));
  } catch {
    return "";
  }
};

function openDraft(name, newest = menu.found.newest) {
  openingNewest = name === newest;
  const hash = openingNewest ? "#watch" : `#watch/${encodeURIComponent(name)}`;
  if (location.hash !== hash) location.hash = hash;
  else refreshNow();
}

const holding = () => draft.playing || framing || isLarge() || notes.busy;
const staying = () => !linkedDraft() && !openingNewest && loaded;
const review = (video) => ask(`/api/review?${new URLSearchParams(video && { video })}`);

const startedHolding = ({ shown, drafts }) =>
  staying() && shown !== loaded && holding() && drafts?.some(({ name }) => name === loaded);

async function draftToShow() {
  const held = staying();
  const found = await review(linkedDraft() || held);
  if (!held || !found || found.newest === found.shown || holding()) return found;
  return review("");
}

export async function refresh() {
  const asked = location.hash;
  const mine = ++asks;
  const stale = () => mine !== asks || location.hash !== asked;
  const [found, scenes] = await Promise.all([draftToShow(), readScenes()]);
  if (!found || !scenes) return false;
  if (stale() || startedHolding(found)) return true;
  const shown = found.drafts?.find(({ name }) => name === found.shown);
  const data = found.timeline;
  const isBeingChangedByHand = makingByHand() && shown?.number === scenes.next_draft - 1;
  const ofNewestCut = !shown || shown.current || isBeingChangedByHand;
  const ideas = found.drafts && !found.drafts.length ? await ask("/api/pitches") : null;
  useReference(found.reference_facts);
  if (stale()) return true;
  drawChanges(bar, scenes);
  drawWarnings(warnings, found, shown);
  const newest = !linkedDraft() && found.newest !== found.shown && found.drafts?.find(({ name }) => name === found.newest);
  drawNewer(newer, newest, openDraft);
  drawNoDraft(empty, found, ideas);
  bar.hidden = !empty.hidden && Boolean(empty.querySelector(".story-first"));
  stage.hidden = !shown;
  viewer.hidden = !data;
  menu = shown ? { found, shown, scenes, ofNewestCut } : null;
  const names = new Map(scenes.scenes.map(({ id, name }) => [id, name]));
  state = menu && data ? { ...menu, data: { ...data, name: shown.name }, names } : null;
  if (state) {
    showNotes();
    load(shown, data);
  } else {
    leaveLarge();
    unload();
  }
  if (!menu) return true;
  if (found.shown === found.newest) openingNewest = false;
  drawTop(topRow, menu, chooseDraft);
  draftLabel.textContent = draftTitle(shown);
  drawWork(work, found);
  layout();
  refreshDrafts(sheetState());
  tellWhatWasMadeByHand();
  return true;
}

async function openWhatWasMadeByHand({ detail }) {
  const found = await review("");
  if (!found?.drafts) return;
  madeByHand = detail;
  const made = found.drafts.filter(({ number }) => number === detail.number);
  const inTheSameShape = made.find(({ format }) => format === state?.shown.format);
  const waitsHere = ["#scenes", "#watch", "#wishes"].includes(location.hash.split("/")[0]) && !notes.writing;
  if (waitsHere && page.hidden && document.activeElement?.closest(TYPED_IN)) {
    say(`Draft ${detail.number} is ready. You’ll find it under Draft.`);
  } else if (waitsHere) openDraft((inTheSameShape ?? made[0])?.name ?? found.newest, found.newest);
}

function tellWhatWasMadeByHand() {
  if (!state || state.shown.number !== madeByHand?.number) return;
  const { number, isSaidInTheBar } = madeByHand;
  madeByHand = null;
  const wayBack = `Draft ${number - 1} is still there: press “Draft ${number} ▾”.`;
  notes.tell({ lead: isSaidInTheBar ? "" : `Draft ${number} has your changes.`, then: wayBack });
  if (document.activeElement === document.body) notes.focusTitle();
}

function useReference(found) {
  if (found?.name === reference?.name) return;
  uncover();
  reference = found;
  inspo.load(found && `/reference/${encodeURIComponent(found.name)}`);
}

const sheetState = () => ({ drafts: menu.found.drafts, shown: menu.shown, versions, onOpen: openDraft });

async function chooseDraft() {
  halt();
  versions = await loadVersions();
  if (menu) openDrafts(sheetState());
}

function load(shown, data) {
  draftVideo.dataset.format = shown.format;
  if (loaded === shown.name) return;
  const resume = loaded && draft.playing;
  loaded = shown.name;
  draft.load(madeVideo(shown.name));
  draftVideo.defaultPlaybackRate = draftVideo.playbackRate = SPEEDS[speed][0];
  layers.load(shown.name);
  putVideoAt(Math.min(at, data.length));
  notes.draftOpened();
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
  const stillFits = (note) =>
    !note.done && !note.liked && note.alternative === alternative && state.found.same_places.includes(note.revision);
  return state.found.comments.filter((note) => made(note) || made(note.done) || stillFits(note)).sort((a, b) => a.start - b.start);
}

function showNotes() {
  const all = notesShown();
  notes.show(all, state.shown.format);
  byHand.showList();
  strip.show(state.data, all.filter(openNote).filter((note) => !isWhole(note)));
}

function layout() {
  const inspoShown = Boolean(reference);
  const two = inspoShown && framing && beside;
  frames.hidden = !framing;
  framesLink.hidden = framing;
  page.classList.toggle("comments-beside", hasRoomBeside(two));
  besideButton.hidden = !inspoShown;
  besideButton.ariaPressed = String(beside);
  duo.classList.toggle("two", two);
  duo.classList.toggle("peek", Boolean(peeking) && inspoShown);
  theirs.hidden = !two && !(peeking && inspoShown);
  theirs.style.left = peeking ? `${draftScreen.offsetLeft}px` : "";
  theirs.style.width = peeking ? `${draftScreen.offsetWidth}px` : "";
  if (framing && state) {
    const { data, shown } = state;
    const theirsFrames = two && {
      film: reference.film,
      name: reference.name,
      inspo: true,
      fps: reference.fps,
      frames: Math.round(reference.length * reference.fps),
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

function hasRoomBeside(withInspo) {
  const isWide = ratioOf(draftVideo) > 1 || (withInspo && ratioOf(inspoVideo) > 1);
  const besideClaudesPanel = innerWidth - parseFloat(getComputedStyle(document.body).paddingRight);
  return besideClaudesPanel >= (isWide ? ROOM_FOR_COMMENTS_BESIDE_A_WIDE_DRAFT_PIXELS : ROOM_FOR_COMMENTS_BESIDE_PIXELS);
}

function fitPicture() {
  if (isLarge() || page.hidden || stage.hidden || notes.typing || peeking) return;
  const isWide = ratioOf(draftVideo) > 1;
  const lowestOfTheNote = isWide ? notes.form : notes.box;
  const lowest = page.classList.contains("comments-beside") ? picture : lowestOfTheNote;
  const lowestEnd = lowest.getBoundingClientRect().bottom + scrollY;
  const framePadding = draftScreen.offsetHeight - draftVideo.offsetHeight;
  const everythingElse = lowestEnd - duo.offsetHeight + framePadding;
  const spare = Math.floor(innerHeight - everythingElse - BELOW_WHAT_MUST_BE_SEEN_PIXELS);
  page.style.setProperty("--picture", `${Math.max(isWide ? SMALLEST_WIDE_PICTURE_PIXELS : SMALLEST_PICTURE_PIXELS, spare)}px`);
}

function refit() {
  requestAnimationFrame(() => {
    if (state) layout();
  });
}

const ratioOf = (video) => video.videoWidth / video.videoHeight || 0;

function shapeScreen(video) {
  video.parentElement.style.setProperty("--ratio", ratioOf(video) || "");
  refit();
}

function clamped(time) {
  const { fps, frames: total } = state.data;
  return middleOfFrame(Math.max(0, Math.min(frameAt(time, fps), total - 1)), fps);
}

function putVideoAt(time, from) {
  at = clamped(time);
  if (from !== film) film.release();
  for (const each of both) each.seek(at);
}

function seek(time, from) {
  if (!state) return;
  const left = at;
  if (!draft.playing) notes.leaving();
  putVideoAt(time, from);
  if (!isSameMoment(left, at)) notes.moved();
  follow();
}

function halt() {
  if (!draft.playing) return;
  draftVideo.pause();
  putVideoAt(draftVideo.currentTime);
  notes.moved();
  follow();
}

function toggle() {
  if (!state) return;
  if (draft.playing) return halt();
  draft.stopWaking();
  notes.played();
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
  return {
    at,
    draft: state.shown,
    length: state.data.length,
    shot: state.data.clips[shotAt(at)],
    nextDraft: state.scenes.next_draft,
  };
}

function whatIsShown() {
  const { shown, found } = state;
  const newest = found.drafts.find(({ name }) => name === found.newest);
  const isNewest = shown.alternative === newest.alternative && shown.revision === newest.revision;
  const isBeingMade = talkIsWorking() || makingByHand() || found.jobs.some((job) => job.step === "draft" && job.state === "running");
  return { draft: shown, isNewest, isBeingMade, frame: frameOfTheDraft() };
}

function frameOfTheDraft() {
  const { data, shown } = state;
  const chosen = data.clips[shotAt(at)].crops[shown.format]?.mode;
  return { ratio: ratioOf(draftVideo), fillsWithThisClip: (chosen ?? data.framing) === "fill", fillsWithOthers: data.framing === "fill" };
}

function whatTheClipShows({ group, name }) {
  if (group !== "clips") return null;
  const { file, why } = state.data.clips[shotAt(at)];
  return why?.startsWith(name) ? why : state.names.get(file);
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
  if (draft.playing) draftVideo.pause();
  if (!isWhole(note)) putVideoAt(note.start + HALF_OF_A_NOTES_ROUNDING);
  notes.wentTo(note);
  follow();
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
  strip.follow(at, notes.span);
  notes.follow(at, state.data.length, draft.playing);
  page.classList.toggle("writing", notes.writing);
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
  line.hidden = !framing;
  if (!framing) return;
  const { data } = state;
  const n = shotAt(at);
  const { start, length } = data.clips[n];
  const first = firstFrameFrom(start, data.fps);
  const total = firstFrameFrom(start + length, data.fps) - first;
  const words = `Shot ${n + 1}, frame ${frameAt(at, data.fps) - first + 1} of ${total}`;
  if (line.textContent !== words) line.textContent = words;
}

function pictureBox() {
  const { clientWidth, clientHeight, videoWidth, videoHeight, offsetLeft, offsetTop } = draftVideo;
  const scale = Math.min(clientWidth / videoWidth, clientHeight / videoHeight);
  const width = videoWidth * scale;
  const height = videoHeight * scale;
  return { left: offsetLeft + (clientWidth - width) / 2, top: offsetTop + (clientHeight - height) / 2, width, height };
}

function showSpots() {
  const { format } = state.shown;
  const here = (note) => note.x !== null && note.format === format && Math.abs(note.start - at) < NEAR_A_NOTE;
  const found = [...notesShown().filter(openNote), ...(notes.spot ? [notes.spot] : [])].filter(here);
  const box = found.length && draftVideo.videoWidth ? pictureBox() : null;
  draw(spots, [box && found, box], () =>
    (box ? found : []).map(({ x, y }) => {
      const pin = el("i", { className: "pin" });
      pin.style.left = `${box.left + x * box.width}px`;
      pin.style.top = `${box.top + y * box.height}px`;
      return pin;
    }),
  );
}

const isLarge = () => document.fullscreenElement === watching;

function toggleLarge() {
  if (isLarge()) return document.exitFullscreen();
  notes.cancelIfEmpty();
  // An iPhone lets only a video fill the screen, with its own controls.
  if (watching.requestFullscreen) return watching.requestFullscreen().catch(() => {});
  draftVideo.webkitEnterFullscreen?.();
}

async function writeNote() {
  notes.write();
  if (!isLarge()) return;
  await leaveLarge();
  notes.write();
  notes.reveal();
}

async function leaveLarge() {
  if (isLarge()) await document.exitFullscreen();
}

function onLargeChange() {
  largeButton.replaceChildren(icon(isLarge() ? "shrink" : "expand"));
  largeButton.ariaLabel = isLarge() ? "Leave full screen" : "Full screen";
  layout();
  refit();
}

function pressPicture(event) {
  if (isLarge()) toggle();
  else point(event);
}

function point({ clientX, clientY }) {
  if (!state || !draftVideo.videoWidth) return;
  if (draft.waking) draft.stopWaking({ pause: true });
  const box = pictureBox();
  const outer = draftScreen.getBoundingClientRect();
  const x = (clientX - outer.left - draftScreen.clientLeft - box.left) / box.width;
  const y = (clientY - outer.top - draftScreen.clientTop - box.top) / box.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) return document.activeElement.blur();
  halt();
  notes.point({ x, y });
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

// A press must not take the focus from the note box, which would move the picture before the click lands.
draftVideo.addEventListener("mousedown", (event) => event.preventDefault());
draftVideo.addEventListener("click", pressPicture);
document.addEventListener("fullscreenchange", onLargeChange);
onLargeChange();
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
  leaveLarge();
});
window.addEventListener("resize", refit);
window.addEventListener("pmag:making-by-hand", () => notes.tell(null));
window.addEventListener("pmag:made-by-hand", openWhatWasMadeByHand);
window.addEventListener("pmag:sheet", () => page.hidden || halt());
const resized = new ResizeObserver(refit);
for (const each of [page, $("notices"), $("message")]) resized.observe(each);

const SHORTCUTS = [
  ["Space", "Play or pause", { " ": toggle }],
  ["← →", "Back or forward one beat", { ArrowLeft: () => stepBeat(-1), ArrowRight: () => stepBeat(1) }, "repeats"],
  [", .", "Back or forward one frame", { ",": () => stepFrame(-1), ".": () => stepFrame(1) }, "repeats"],
  ["[ ]", "Previous or next shot", { "[": () => stepShot(-1), "]": () => stepShot(1) }, "repeats"],
  ["L", "Full screen on or off", { l: toggleLarge }],
  ["F", "Frame by frame on or off", { f: () => leaveLarge().then(toggleFrames) }],
  ["R", "Hold to see your inspo over the draft", { r: cover }],
  ["C", "Write a note", { c: writeNote }],
  ["X", "Take this shot out", { x: () => leaveLarge().then(notes.takeOut) }],
  ["K", "Keep this bit", { k: () => leaveLarge().then(notes.keep) }],
  ["Esc", "Leave the note box, then what you picked", {}],
  ["?", "This list", { "?": showKeys }],
];
const KEYS = Object.assign({}, ...SHORTCUTS.map(([, , keys]) => keys));
const HELD_DOWN_MAY_REPEAT = SHORTCUTS.filter(([, , , repeats]) => repeats).flatMap(([, , keys]) => Object.keys(keys));
const PRESSED_BY_SPACE = "button, a[href], summary, input:not([type='range'])";
const TYPED_IN = "input:not([type='range']), select, textarea, dialog, #talk";
const MOVES_A_RANGE = /^(Arrow|Home|End|Page)/;

let tabbedTo = null;
// Chrome starts to match :focus-visible on a clicked button at the first key press, so it is read on focus.
document.addEventListener("focusin", ({ target }) => (tabbedTo = target.matches(":focus-visible") ? target : null));
document.addEventListener("pointerdown", () => (tabbedTo = null), true);

function showKeys() {
  openKeys(SHORTCUTS.map(([key, does]) => [key, does]));
}

function escape() {
  if (notes.typing) notes.leave();
  else if (!notes.back() && framing) toggleFrames();
  follow();
}

document.addEventListener("keydown", (event) => {
  const { key, code, target, ctrlKey, metaKey, altKey, repeat, isComposing } = event;
  if (page.hidden || !state || ctrlKey || metaKey || altKey || isComposing || openedSheet()) return;
  if (key === "Escape") {
    if (!event.defaultPrevented && !target.closest("#talk, dialog")) escape();
    return;
  }
  if (target.closest(TYPED_IN) || (target.type === "range" && MOVES_A_RANGE.test(key))) return;
  if (key === " " && target === tabbedTo && target.matches(PRESSED_BY_SPACE)) {
    if (target.matches("a")) {
      event.preventDefault();
      target.click();
    }
    return;
  }
  const name = key.length === 1 ? key.toLowerCase() : key;
  if (!KEYS[name]) return;
  event.preventDefault(); // Space would also press the button that has the focus.
  if (repeat && !HELD_DOWN_MAY_REPEAT.includes(name)) return;
  KEYS[name](code);
});
