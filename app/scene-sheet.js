import { $, change, button, clock, el, facts, icon, prefersStillness, span } from "./common.js";
import { prepare } from "./notices.js";
import { player } from "./player.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { fileOf, isPhoto, showStill, stillOf } from "./still.js";
import { openTalk } from "./talk.js";
import { partPicker, usedSpan } from "./trim.js";

let sceneOf = null;
let choose = null;
let markDontUse = null;
let clipsComing = null;
let clipCounts = null;
let watchForNews = null;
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

export function sceneSheet(page) {
  return { open: (id) => openScene(id, page), refresh };
}

const isShown = (made) => made === sheetView && openedSheet() === `scene:${made.id}`;

const refresh = () => sheetView && isShown(sheetView) && updateSheet();

function openScene(id, page) {
  ({ sceneOf, choose, markDontUse, clipsComing, clipCounts, watchForNews } = page);
  const scene = sceneOf(id);
  sheetView = buildSheet(scene);
  openSheet(`scene:${id}`, titleOf(scene), id, () => sheetView.nodes);
  updateSheet();
  if (!prefersStillness()) sheetView.video?.play().catch(() => {});
}

const titleOf = (scene) => (scene.several ? span(scene.start, scene.end) : scene.name);

const showsPicture = (scene) => isPhoto(scene) || !scene.proxy;

function shaped(element, scene) {
  element.style.setProperty("--ratio", scene.shape);
  return element;
}

function playerOf(scene) {
  if (showsPicture(scene)) return { picture: shaped(el("img", { className: "big" }), scene) };
  const video = el("video", {
    className: "big",
    src: `/video/${fileOf(scene)}`,
    poster: stillOf(scene),
    controls: true,
    muted: true,
    loop: !scene.several,
    autoplay: !prefersStillness(),
    playsInline: true,
  });
  const playing = player(video, { silent: true });
  if (scene.several) playing.seek(usedSpan(scene)[0]);
  repeatItsSeconds(video, scene.id);
  return { video: shaped(video, scene), player: playing };
}

function repeatItsSeconds(video, id) {
  let last = Infinity;
  const seconds = () => {
    const scene = sceneOf(id);
    return scene?.several ? usedSpan(scene) : null;
  };
  // A browser says timeupdate after a seek and before seeked, so the new place is noted as soon as the seek starts.
  video.onseeking = () => (last = video.currentTime);
  video.ontimeupdate = () => {
    const [start, end] = seconds() ?? [];
    if (!video.paused && !video.seeking && last < end && video.currentTime >= end) video.currentTime = start;
    last = video.currentTime;
  };
  video.onended = () => {
    const [start] = seconds() ?? [];
    if (start === undefined) return;
    video.currentTime = start;
    video.play().catch(() => {});
  };
}

function buildSheet(first) {
  const made = { id: first.id, dragging: null, ...playerOf(first) };
  made.unready = unreadyOf(made);
  made.nodes = choose ? choosingNodes(made, first) : lookingNodes(made, first.about);
  return made;
}

function unreadyOf(made) {
  const { id } = made;
  made.unreadyText = el("p", { className: "soft", role: "status", tabIndex: -1 });
  made.soFar = el("p", { className: "soft" });
  made.getReady = button("plain", "", async () => {
    made.refused = false;
    made.hasNews = () => false;
    const done = prepare({ quietly: () => isShown(made) });
    updateSheet();
    made.unreadyText.focus({ preventScroll: true });
    const worked = await done;
    made.hasNews = watchForNews();
    made.refused = !worked;
    refresh();
  });
  made.askClaude = button("plain", "Ask Claude", () => {
    closeSheet();
    openTalk(`Getting ${sceneOf(id).clip} ready didn’t work. Can you fix it?`);
  });
  made.answers = el("div", { className: "row" }, made.getReady, made.askClaude);
  return el("div", { className: "unready" }, made.unreadyText, made.soFar, made.answers);
}

const lookingNodes = (made, about) => [made.video ?? made.picture, made.unready, el("p", { className: "soft" }, about)];

function choosingNodes(made, first) {
  const { id, length } = first;
  const file = fileOf(first);
  made.clipName = el("p", { className: "soft small" });
  made.ticked = el("input", { type: "checkbox", id: "sheet-in", onchange: () => choose([sceneOf(id)], made.ticked.checked) });
  made.good = button("chip good", "★ Good moment", () => {
    const { clip, start, end, good } = sceneOf(id);
    change("/api/picks/good", { clip, start, end, good: !good });
  });
  made.dontUse = button("chip", icon("crossed"), () => markDontUse(sceneOf(id), !sceneOf(id).dont_use));
  made.dontUse.append(isPhoto(first) ? "Don’t use this photo" : "Don’t use this scene");
  made.why = el("p", {});
  made.words = el("textarea", { id: "sheet-words", rows: 2 });
  made.words.oninput = () => {
    remember(unsaved.words, file, made.words.value, sceneOf(id).description ?? "");
    updateSheet();
  };
  const describe = async (text) => {
    const before = made.words.value;
    if (!(await change("/api/describe", { clip: sceneOf(id).clip, text })) || made.words.value !== before) return;
    unsaved.words.delete(file);
    made.filled = before;
  };
  made.save = button("go", "Save", () => describe(made.words.value));
  made.claudes = button("link", "Use Claude’s words again", () => describe(""));
  made.tags = el("div", { className: "row" });
  made.tag = el("input", { id: "sheet-tag", ariaLabel: "Add a tag", placeholder: "+ tag", maxLength: 30, autocomplete: "off" });
  made.tag.value = unsaved.tag.get(file) ?? "";
  made.tag.oninput = () => remember(unsaved.tag, file, made.tag.value, "");
  const addTag = el("form", { className: "add-tag" }, made.tag);
  addTag.onsubmit = async (event) => {
    event.preventDefault();
    const typed = made.tag.value;
    const tag = typed.trim();
    if (!tag || !(await change("/api/tag", { clip: sceneOf(id).clip, tag, on: true })) || made.tag.value !== typed) return;
    made.tag.value = "";
    unsaved.tag.delete(file);
  };
  made.saw = el("div", { className: "more" });
  made.label = el("label", { htmlFor: "sheet-words" });
  return [
    made.clipName,
    made.video ?? made.picture,
    isPhoto(first) ? made.unready : el("div", { className: "stack" }, partPicker(made, length, { sceneOf, choose }), made.unready),
    el("div", { className: "row choices" }, el("label", { className: "check-row yes" }, made.ticked, "In the video"), made.dontUse, made.good),
    made.why,
    el(
      "div",
      { className: "words" },
      made.label,
      made.words,
      el("div", { className: "row" }, made.save, made.claudes),
    ),
    el("div", { className: "row scene-tags" }, made.tags, addTag),
    el("details", {}, el("summary", {}, "What Claude saw"), made.saw),
  ];
}

function updateSheet() {
  const scene = sceneOf(sheetView.id);
  if (!scene) return closeSheet();
  $("sheet").querySelector("h2").textContent = titleOf(scene);
  if (choose) updateChoices(sheetView, scene);
  updatePicture(scene);
  showUnready(scene);
  sheetView.showPart?.(scene);
  if (choose) renderSaw(scene);
}

function updateChoices(made, scene) {
  made.ticked.checked = scene.ticked;
  made.good.ariaPressed = String(scene.good);
  made.clipName.hidden = !scene.several;
  made.clipName.textContent = scene.several ? scene.name : "";
  made.label.textContent = scene.several
    ? `What is this clip? Your words count for all ${scene.scenes.length} scenes.`
    : "What is this?";
  if (made.video) made.video.loop = !scene.several;
  made.dontUse.ariaPressed = String(scene.dont_use);
  made.why.textContent = scene.dont_use ? "Claude won’t use it in this video." : (scene.why ?? "");
  made.why.hidden = !made.why.textContent;
  const description = scene.description ?? "";
  if (made.filled === undefined) made.words.value = unsaved.words.get(fileOf(scene)) ?? description;
  else if (made.words.value === made.filled) made.words.value = description;
  made.filled = description;
  made.save.disabled = made.words.value.trim() === description.trim();
  made.claudes.hidden = scene.described_by !== "you";
  renderSheetTags(scene);
}

function updatePicture(scene) {
  const made = sheetView;
  if (!made.picture) return;
  if (showsPicture(scene)) return showStill(made.picture, scene);
  const shown = playerOf(scene);
  made.picture.replaceWith(shown.video);
  Object.assign(made, shown, { picture: null });
  handOverFocus(shown.video);
}

function handOverFocus(to) {
  if (sheetView.unready.contains(document.activeElement)) to.focus({ preventScroll: true });
}

function showUnready(scene) {
  const made = sheetView;
  const photo = isPhoto(scene);
  const waiting = photo ? !made.picture.wanted : !made.video;
  if (made.picture) made.picture.alt = photo && waiting ? "" : scene.name;
  if (photo && !waiting) {
    made.picture.tabIndex = -1;
    handOverFocus(made.picture);
  }
  made.waited ||= waiting;
  made.unready.closest(".stack")?.classList.toggle("waiting", waiting);
  made.unready.hidden = !waiting && !(made.waited && (photo || !choose));
  made.unready.style.visibility = waiting ? "" : "hidden";
  if (!waiting) return;
  const coming = clipsComing();
  const news = made.hasNews?.();
  if (news && coming) {
    made.hasNews = null;
    made.refused = false;
  }
  const failed = made.refused || (news && !coming);
  const state = failed ? "failed" : coming || (made.hasNews && !news) ? "coming" : "idle";
  const text = UNREADY[photo ? "photo" : "clip"][state];
  if (made.unreadyText.textContent !== text) made.unreadyText.textContent = text;
  made.soFar.hidden = state !== "coming" || clipCounts().total < 2;
  if (state === "coming") {
    const { ready, total } = clipCounts();
    made.soFar.textContent = `${ready} of ${total} clips are ready.`;
  }
  made.answers.hidden = state === "coming";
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
