import { $, ask, button, clock, count, draw, el, longDate, post } from "./common.js";
import { readScenes } from "./changes.js";
import { LOOKING, clipsAreComing, countNew, foundClips, idsOf, isLooking, lookForNewClips, lookingThroughFolder, noClips, notReady, prepare, progressWords, sayFound } from "./notices.js";
import { arrange, keepingFocus, mostAreUpright } from "./scene-groups.js";
import { sceneSheet } from "./scene-sheet.js";
import { isPhoto, showStill, stillOf } from "./still.js";

let data = null;
let status = null;
let asked = 0;
let applied = 0;
let view = null;
let knownWhenAdding = null;
let lookingForNew = false;
let newCount = null;
let countedAmong = null;
const tiles = new Map();
const days = new Map();

export async function refresh() {
  const mine = ++asked;
  const [read, now] = await Promise.all([readScenes(), ask("/api/status")]);
  if (!read || !now) return false;
  if (mine < applied) return true;
  applied = mine;
  data = read.error && !read.scenes.length && data ? { ...data, error: read.error } : read;
  status = now;
  render();
  return true;
}

const dateOf = (scene) => scene.taken && longDate(`${scene.taken.slice(0, 10)}T00:00`);
const lengthOf = (scene) => (isPhoto(scene) ? "Photo" : clock(scene.length));

function sceneOf(id) {
  const scene = data.scenes.find((each) => each.id === id);
  return scene && { ...scene, name: scene.file, about: [dateOf(scene), lengthOf(scene)].filter(Boolean).join(", ") };
}

const clipsComing = () => status && clipsAreComing(status);
const clipCounts = () => status.project.clips;
const watchForNews = () => {
  const before = asked;
  return () => applied > before;
};
const sheet = sceneSheet({ sceneOf, clipsComing, clipCounts, watchForNews });

async function addClips() {
  await refresh();
  if (!(await post("/api/clips/show"))) return;
  knownWhenAdding = idsOf(data?.scenes ?? []);
  newCount = null;
  render();
}

const focusTheHeading = () => view.head.querySelector("h2").focus();

async function look() {
  focusTheHeading();
  lookingForNew = true;
  newCount = null;
  const answer = lookForNewClips(knownWhenAdding);
  render();
  const number = await answer;
  await refresh();
  lookingForNew = false;
  if (number !== null) {
    knownWhenAdding = null;
    keepCount(number);
    if ($("clips").hidden) sayFound(number);
  }
  render();
}

const folderChanged = () => status.steps.scan.status === "stale";

function keepCount(number) {
  newCount = number;
  countedAmong = idsOf(data.scenes);
}

function forgetAnOutdatedCount() {
  if (newCount !== null && (folderChanged() || countNew(data.scenes, countedAmong))) newCount = null;
}

function stopAskingOnceTheyAreHere(scenes) {
  const arrived = knownWhenAdding && !lookingForNew ? countNew(scenes, knownWhenAdding) : 0;
  if (!arrived) return;
  knownWhenAdding = null;
  keepCount(arrived);
}

function getTheRest() {
  focusTheHeading();
  prepare();
  render();
}

function build() {
  const problem = el("p", { className: "warning", role: "alert" });
  const head = el("div", { className: "head" }, el("h2", { tabIndex: -1 }, "Your clips"), button("plain", "Add clips", addClips, { id: "add-clips" }));
  const lead = el("p", { className: "soft" });
  const progress = el("div", { className: "more", role: "status" });
  const said = el("p", { role: "status" });
  const lookButton = button("go", "Look for new clips", look, { id: "look" });
  const newClips = el("div", { className: "row new-clips" }, said, lookButton);
  const list = el("div", { className: "days" });
  const next = el("p", { className: "next" }, el("a", { href: "#scenes" }, "Next: pick the ones for your video"));
  const empty = el("div", { className: "empty" });
  const unusable = el("div");
  list.addEventListener(
    "load",
    () => list.classList.toggle("upright", mostAreUpright([...tiles.values()].map(({ picture }) => picture))),
    true,
  );
  $("clips").replaceChildren(problem, head, lead, progress, newClips, list, next, empty, unusable);
  return { problem, head, lead, progress, newClips, said, lookButton, list, next, empty, unusable };
}

function render() {
  if (!data) return;
  view ??= build();
  const { scenes } = data;
  const coming = clipsAreComing(status);
  view.problem.hidden = !data.error;
  view.problem.textContent = data.error ?? "";
  view.head.hidden = view.lead.hidden = view.next.hidden = !scenes.length;
  forgetAnOutdatedCount();
  stopAskingOnceTheyAreHere(scenes);
  renderLead(scenes);
  const canLook = renderNewClips(scenes, coming);
  renderProgress(scenes, coming, canLook);
  renderDays(scenes, coming);
  renderEmpty(scenes);
  renderUnusable(status.project.unusable);
  sheet.refresh();
}

function renderLead(scenes) {
  const photos = scenes.filter(isPhoto).length;
  const videos = scenes.length - photos;
  const held = [videos && count(videos, "video"), photos && count(photos, "photo")].filter(Boolean).join(" and ");
  draw(view.lead, held, () => [`${held}. Choose what goes in your video in `, el("a", { href: "#scenes" }, "Scenes"), "."]);
}

function renderProgress(scenes, coming, canLook) {
  const unready = scenes.filter((scene) => !scene.proxy).length;
  const ready = scenes.length - unready;
  draw(view.progress, [ready, unready, coming, canLook, lookingForNew], () => {
    if (!unready || (!coming && (canLook || lookingForNew))) return [];
    if (!coming) {
      return [el("div", { className: "row" }, el("p", {}, notReady(unready)), button("go", "Get the rest ready", getTheRest, { id: "get-rest" }))];
    }
    return [
      el("progress", { value: ready, max: scenes.length, ariaLabel: "Clips ready" }),
      el("p", { className: "soft" }, progressWords({ ready, total: scenes.length })),
    ];
  });
}

function newClipsWords(scenes, coming) {
  if (!scenes.length) return {};
  if (lookingForNew) return { words: LOOKING };
  if (!knownWhenAdding && !folderChanged()) return { words: newCount === null ? "" : foundClips(newCount) };
  if (coming) {
    const unready = scenes.some((scene) => !scene.proxy);
    return {
      words: unready
        ? "Look for new clips once these are ready."
        : "PocketMagpie is still busy. Look for new clips once it’s done.",
    };
  }
  const words = knownWhenAdding ? "Put your clips in the folder that opened, then look for them." : "Something changed in your folder.";
  return { words, canLook: true };
}

function renderNewClips(scenes, coming) {
  const { words = "", canLook = false } = newClipsWords(scenes, coming);
  if (view.said.textContent !== words) view.said.textContent = words;
  view.lookButton.hidden = !canLook;
  return canLook;
}

function newTile(id) {
  const picture = el("img", { alt: "", loading: "lazy", draggable: false });
  const name = el("span", {});
  const about = el("small", {});
  const see = button("see", "", () => sheet.open(id), { id: `clip-${id}` });
  see.replaceChildren(picture, name, about);
  return { picture, name, about, see, item: el("li", { className: "clip" }, see) };
}

function updateTile(scene, coming) {
  if (!tiles.has(scene.id)) tiles.set(scene.id, newTile(scene.id));
  const tile = tiles.get(scene.id);
  const unready = !scene.proxy ? (coming ? "getting ready" : "not ready yet") : "";
  const about = [lengthOf(scene), unready].filter(Boolean).join(", ");
  const stamp = JSON.stringify([scene.file, scene.kind, about, stillOf(scene)]);
  if (tile.stamp === stamp) return tile.item;
  tile.stamp = stamp;
  showStill(tile.picture, scene);
  tile.name.textContent = scene.file;
  tile.about.textContent = about;
  tile.see.title = scene.file;
  tile.see.ariaLabel = `${isPhoto(scene) ? "Look at" : "Play"} ${scene.file}, ${about}`;
  return tile.item;
}

const filmedAt = (scene) => (scene.taken ? Date.parse(scene.taken) : Infinity);
const dayOf = (scene) => scene.day ?? Infinity;
const inFilmingOrder = (one, two) =>
  dayOf(one) - dayOf(two) || filmedAt(one) - filmedAt(two) || one.file.localeCompare(two.file, undefined, { numeric: true });
const headingOf = (scene) => (scene.day ? `Day ${scene.day}, ${dateOf(scene)}` : "No date");

function newDay(name) {
  const list = el("ul", { className: "tiles" });
  return { list, section: el("section", {}, el("h3", {}, name), list) };
}

function renderDays(scenes, coming) {
  keepingFocus(view.list, () => arrangeDays(scenes, coming));
}

function arrangeDays(scenes, coming) {
  const sections = [...Map.groupBy([...scenes].sort(inFilmingOrder), headingOf)].map(([name, mine]) => {
    if (!days.has(name)) days.set(name, newDay(name));
    const day = days.get(name);
    arrange(
      day.list,
      mine.map((scene) => updateTile(scene, coming)),
    );
    return day.section;
  });
  arrange(view.list, sections);
}

const EMPTY = { looking: lookingThroughFolder, none: noClips };

function renderEmpty(scenes) {
  const kind = scenes.length || data.error ? "" : isLooking(status) ? "looking" : "none";
  view.empty.hidden = !kind;
  draw(view.empty, kind, () => EMPTY[kind]?.() ?? []);
}

function renderUnusable(names) {
  draw(view.unusable, names, () => {
    if (!names.length) return [];
    return [
      el(
        "details",
        { id: "unusable" },
        el("summary", {}, `${count(names.length, "file")} can’t be used`),
        el("ul", { className: "lines" }, ...names.map((name) => el("li", {}, name))),
        el("p", { className: "soft" }, "PocketMagpie can’t open these. They stay in your folder."),
      ),
    ];
  });
}
