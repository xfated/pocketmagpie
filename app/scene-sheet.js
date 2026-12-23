import { $, change, button, clock, el, facts, prefersStillness } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { showStill, stillOf } from "./still.js";
import { partPicker } from "./trim.js";

let sceneOf = null;
let choose = null;
let sheetView = null;

export function sceneSheet(ticking) {
  ({ sceneOf, choose } = ticking);
  return { open: openScene, refresh: () => sheetView && openedSheet() === `scene:${sheetView.id}` && updateSheet() };
}

function openScene(id) {
  const scene = sceneOf(id);
  sheetView = buildSheet(scene);
  openSheet(`scene:${id}`, scene.name, id, () => sheetView.nodes);
  updateSheet();
  if (!prefersStillness()) sheetView.video?.play().catch(() => {});
}

function playerOf(scene) {
  if (!scene.length || !scene.proxy) {
    const picture = el("img", { className: "big", alt: scene.name });
    showStill(picture, scene);
    return { picture };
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
  video.onloadedmetadata = () => video.style.setProperty("--ratio", video.videoWidth / video.videoHeight);
  video.onseeked = () => {
    const next = video.nextSeek;
    video.nextSeek = undefined;
    if (next !== undefined) video.currentTime = next;
  };
  return { video };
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
  made.words = el("textarea", { id: "sheet-words", rows: 2, oninput: () => updateSheet() });
  made.save = button("go", "Save", async () => {
    const text = made.words.value;
    if (await change("/api/describe", { clip: sceneOf(id).clip, text })) made.filled = undefined;
  });
  made.claudes = button("link", "Use Claude's words again", async () => {
    if (await change("/api/describe", { clip: sceneOf(id).clip, text: "" })) made.filled = undefined;
  });
  made.tags = el("div", { className: "row" });
  made.tag = el("input", { id: "sheet-tag", ariaLabel: "Add a tag", placeholder: "+ tag", maxLength: 30, autocomplete: "off" });
  const addTag = el("form", { className: "add-tag" }, made.tag);
  addTag.onsubmit = async (event) => {
    event.preventDefault();
    const tag = made.tag.value.trim();
    if (tag && (await change("/api/tag", { clip: sceneOf(id).clip, tag, on: true }))) made.tag.value = "";
  };
  made.saw = el("div", { className: "more" });
  made.nodes = [
    made.video ?? made.picture,
    length && partPicker(made, length, { sceneOf, choose }),
    el("div", { className: "row" }, el("label", { className: "yes" }, made.ticked, "In the video"), made.good),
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
  const untouched = made.filled === undefined || made.words.value === made.filled;
  if (untouched) made.words.value = made.filled = description;
  made.save.disabled = made.words.value.trim() === description.trim();
  made.claudes.hidden = scene.described_by !== "you";
  renderSheetTags(scene);
  made.showPart?.(scene);
  renderSaw(scene);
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
        ariaLabel: `Take off the tag ${tag}`,
      }),
    ),
  );
  if (focused) sheetView.tag.focus({ preventScroll: true });
}

function seen(scene) {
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
  return el("p", { className: "soft" }, scene.watch_failed ? "Claude couldn't watch this one." : "Claude hasn't watched this one yet.");
}

function renderSaw(scene) {
  const key = JSON.stringify([scene.watched, scene.moments, scene.watch_failed]);
  if (sheetView.saw.drawn === key) return;
  sheetView.saw.drawn = key;
  sheetView.saw.replaceChildren(seen(scene));
}
