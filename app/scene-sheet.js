import { $, change, button, clock, el, facts, prefersStillness } from "./common.js";
import { prepare } from "./notices.js";
import { player } from "./player.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { showStill, stillOf } from "./still.js";
import { openTalk } from "./talk.js";
import { partPicker } from "./trim.js";

let sceneOf = null;
let choose = null;
let clipsComing = null;
let clipCounts = null;
let sheetView = null;
const unsaved = { words: new Map(), tag: new Map() };

const UNREADY = {
  clip: {
    coming: "This clip is still getting ready. You can watch it here as soon as it is.",
    idle: "This clip isn’t ready to play.",
    failed: "We couldn’t get this clip ready.",
  },
  photo: {
    coming: "This photo is still getting ready. It shows up here as soon as it is.",
    idle: "This photo isn’t ready.",
    failed: "We couldn’t get this photo ready.",
  },
};

function remember(kept, id, typed, saved) {
  if (typed === saved) kept.delete(id);
  else kept.set(id, typed);
}

export function sceneSheet(scenesPage) {
  ({ sceneOf, choose, clipsComing, clipCounts } = scenesPage);
  return { open: openScene, refresh };
}

const refresh = () => sheetView && openedSheet() === `scene:${sheetView.id}` && updateSheet();

function openScene(id) {
  const scene = sceneOf(id);
  sheetView = buildSheet(scene);
  openSheet(`scene:${id}`, scene.name, id, () => sheetView.nodes);
  updateSheet();
  if (!prefersStillness()) sheetView.video?.play().catch(() => {});
}

const isPhoto = (scene) => scene.kind === "photo";
function shaped(element, scene) {
  element.style.setProperty("--ratio", scene.shape);
  return element;
}

function playerOf(scene) {
  if (isPhoto(scene) || !scene.proxy) {
    return { picture: shaped(el("img", { className: "big", alt: isPhoto(scene) ? "" : scene.name }), scene) };
  }
  const video = el("video", {
    className: "big",
    src: `/video/${scene.id}`,
    poster: stillOf(scene),
    controls: true,
    muted: true,
    loop: true,
    autoplay: !prefersStillness(),
    playsInline: true,
  });
  return { video: shaped(video, scene), player: player(video, { silent: true }) };
}

function buildSheet(first) {
  const { id, length } = first;
  const made = { id, dragging: null, ...playerOf(first) };
  made.ticked = el("input", { type: "checkbox", id: "sheet-in", onchange: () => choose([sceneOf(id)], made.ticked.checked) });
  made.good = button("chip", "★ Good moment", () => {
    const { clip, good } = sceneOf(id);
    change("/api/picks/good", { clip, good: !good });
  });
  made.why = el("p", {});
  made.words = el("textarea", { id: "sheet-words", rows: 2 });
  made.words.oninput = () => {
    remember(unsaved.words, id, made.words.value, sceneOf(id).description ?? "");
    updateSheet();
  };
  const describe = async (text) => {
    const before = made.words.value;
    if (!(await change("/api/describe", { clip: sceneOf(id).clip, text })) || made.words.value !== before) return;
    unsaved.words.delete(id);
    made.filled = before;
  };
  made.save = button("go", "Save", () => describe(made.words.value));
  made.claudes = button("link", "Use Claude’s words again", () => describe(""));
  made.tags = el("div", { className: "row" });
  made.tag = el("input", { id: "sheet-tag", ariaLabel: "Add a tag", placeholder: "+ tag", maxLength: 30, autocomplete: "off" });
  made.tag.value = unsaved.tag.get(id) ?? "";
  made.tag.oninput = () => remember(unsaved.tag, id, made.tag.value, "");
  const addTag = el("form", { className: "add-tag" }, made.tag);
  addTag.onsubmit = async (event) => {
    event.preventDefault();
    const typed = made.tag.value;
    const tag = typed.trim();
    if (!tag || !(await change("/api/tag", { clip: sceneOf(id).clip, tag, on: true })) || made.tag.value !== typed) return;
    made.tag.value = "";
    unsaved.tag.delete(id);
  };
  made.saw = el("div", { className: "more" });
  made.unreadyText = el("p", { className: "soft", role: "status" });
  made.unreadyText.tabIndex = -1;
  made.soFar = el("p", { className: "soft" });
  made.getReady = button("plain", "", async () => {
    made.asked = true;
    made.refused = false;
    const done = prepare({ quietly: true });
    updateSheet();
    made.unreadyText.focus({ preventScroll: true });
    if (await done) return;
    made.refused = true;
    refresh();
  });
  made.askClaude = button("plain", "Ask Claude", () => {
    closeSheet();
    openTalk(`Getting ${sceneOf(id).clip} ready didn’t work. Can you fix it?`);
  });
  const answers = el("div", { className: "row" }, made.getReady, made.askClaude);
  made.unready = el("div", { className: "unready" }, made.unreadyText, made.soFar, answers);
  const stacked = (shown) => el("div", { className: "stack" }, shown, made.unready);
  made.nodes = [
    isPhoto(first) ? stacked(made.picture) : (made.video ?? made.picture),
    !isPhoto(first) && stacked(partPicker(made, length, { sceneOf, choose })),
    el("div", { className: "row" }, el("label", { className: "check-row yes" }, made.ticked, "In the video"), made.good),
    made.why,
    el(
      "div",
      { className: "words" },
      el("label", { htmlFor: "sheet-words" }, "What is this?"),
      made.words,
      el("div", { className: "row" }, made.save, made.claudes),
    ),
    el("div", { className: "row scene-tags" }, made.tags, addTag),
    el("details", {}, el("summary", {}, "What Claude saw"), made.saw),
  ];
  return made;
}

function updateSheet() {
  const scene = sceneOf(sheetView.id);
  if (!scene) return closeSheet();
  const made = sheetView;
  $("sheet").querySelector("h2").textContent = scene.name;
  made.ticked.checked = scene.ticked;
  made.good.ariaPressed = String(scene.good);
  made.why.textContent = scene.why ?? "";
  made.why.hidden = !scene.why;
  const description = scene.description ?? "";
  if (made.filled === undefined) made.words.value = unsaved.words.get(made.id) ?? description;
  else if (made.words.value === made.filled) made.words.value = description;
  made.filled = description;
  made.save.disabled = made.words.value.trim() === description.trim();
  made.claudes.hidden = scene.described_by !== "you";
  renderSheetTags(scene);
  updatePicture(scene);
  showUnready(scene);
  made.showPart?.(scene);
  renderSaw(scene);
}

function updatePicture(scene) {
  const made = sheetView;
  if (!made.picture) return;
  if (isPhoto(scene) || !scene.proxy) return showStill(made.picture, scene);
  const shown = playerOf(scene);
  const wasWaitedFor = made.unready.contains(document.activeElement);
  made.picture.replaceWith(shown.video);
  Object.assign(made, shown, { picture: null });
  if (wasWaitedFor) shown.video.focus({ preventScroll: true });
}

function showUnready(scene) {
  const made = sheetView;
  const photo = isPhoto(scene);
  const waiting = photo ? !made.picture.wanted : !made.video;
  made.unready.parentElement.classList.toggle("waiting", waiting);
  made.unready.hidden = !waiting;
  if (photo) made.picture.alt = waiting ? "" : scene.name;
  if (!waiting) return;
  const coming = clipsComing();
  const failed = made.refused || (made.asked && !coming);
  const state = failed ? "failed" : coming ? "coming" : "idle";
  const text = UNREADY[photo ? "photo" : "clip"][state];
  if (made.unreadyText.textContent !== text) made.unreadyText.textContent = text;
  made.soFar.hidden = state !== "coming";
  if (state === "coming") {
    const { ready, total } = clipCounts();
    made.soFar.textContent = `${ready} of ${total} clips are ready.`;
  }
  made.getReady.parentElement.hidden = state === "coming";
  made.getReady.textContent = failed ? "Try again" : "Get it ready";
  made.askClaude.hidden = !failed;
}

function renderSheetTags(scene) {
  const place = sheetView.tags;
  const key = JSON.stringify(scene.tags);
  if (place.drawn === key) return;
  place.drawn = key;
  const focused = place.contains(document.activeElement);
  place.replaceChildren(
    ...scene.tags.map((tag) =>
      button("chip", `${tag} ×`, () => change("/api/tag", { clip: scene.clip, tag, on: false }), {
        ariaLabel: `Remove the tag ${tag}`,
      }),
    ),
  );
  if (focused) sheetView.tag.focus({ preventScroll: true });
}

function whatClaudeSaw(scene) {
  const notes = scene.watched.map((part) => part.notes);
  const joined = (read) => [...new Set(notes.flatMap(read).filter(Boolean))].join(" ");
  const found = [
    ["What happens", joined((each) => each.action_arc)],
    ["Camera", joined((each) => each.camera)],
    ["Mood", joined((each) => each.mood)],
    ["Light", joined((each) => each.light)],
    ["Watch out for", joined((each) => (each.awkward ?? []).map((spot) => spot.why && `${clock(spot.at)} ${spot.why}.`))],
    ["Good moments", scene.moments.map((each) => `${clock(each.start)} ${each.text}`).join(". ")],
  ].filter(([, text]) => text);
  if (found.length) return facts(found);
  return el("p", { className: "soft" }, scene.watch_failed ? "Claude couldn’t watch this one." : "Claude hasn’t watched this one yet.");
}

function renderSaw(scene) {
  const key = JSON.stringify([scene.watched, scene.moments, scene.watch_failed]);
  if (sheetView.saw.drawn === key) return;
  sheetView.saw.drawn = key;
  sheetView.saw.replaceChildren(whatClaudeSaw(scene));
}
