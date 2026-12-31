import { $, ask, button, change, count, el, icon, post, refreshNow } from "./common.js";
import { drawChanges, readScenes } from "./changes.js";
import { clipsAreComing, isLooking, lookingThroughFolder, noClips, notReady } from "./notices.js";
import { sceneGroups, tileTimes } from "./scene-groups.js";
import { sceneSheet } from "./scene-sheet.js";
import { drawTagChips } from "./scene-tags.js";
import { tilesOf, wholeClip } from "./scene-tiles.js";
import { isPhoto } from "./still.js";

const FILTERS = { all: "All", ticked: "In video", good: "★ Good moments", dont_use: "Don’t use" };

let data = null;
let status = null;
let asked = 0;
let applied = 0;
let statusAt = 0;
let view = null;
let shown = "all";
let finding = false;
let byDay = false;
const picked = new Set();
const pending = new Map();
const whole = new Set();
const shownByScene = new Set();
let sending = Promise.resolve();

export async function refresh() {
  const mine = ++asked;
  const found = await readScenes();
  if (!found) return false;
  const changing = !found.scenes.length || whole.size || found.scenes.some((clip) => !clip.proxy || !clip.split);
  const newStatus = changing && (await ask("/api/status"));
  if (mine < applied) return true;
  applied = mine;
  if (newStatus) {
    status = newStatus;
    statusAt = mine;
    if (!status.project.scenes.working) whole.clear();
  }
  data = found.error && !found.scenes.length && data ? { ...data, error: found.error } : found;
  keepUnfoundClipsWhole();
  for (const [id, wanted] of pending) if (wanted.after !== null && mine > wanted.after) pending.delete(id);
  render();
  return true;
}

function keepUnfoundClipsWhole() {
  const working = status?.project.scenes.working;
  for (const clip of data.scenes) {
    if (!clip.split || (working && !shownByScene.has(clip.id))) whole.add(clip.id);
    else if (!whole.has(clip.id)) shownByScene.add(clip.id);
  }
}

const withPending = (scene) => ({ ...scene, ...pending.get(scene.id)?.shown });
const scenes = () => tilesOf(data.scenes, whole).map(withPending);

function sceneOf(id) {
  const tile = scenes().find((scene) => scene.id === id);
  if (tile) return tile;
  const clip = data.scenes.find((each) => each.id === id);
  return clip && withPending(wholeClip(clip));
}
const clipsComing = () => status && clipsAreComing(status);
const clipCounts = () => status?.project.clips ?? { ready: 0, total: 0 };
const watchForNews = () => {
  const before = asked;
  return () => statusAt > before;
};
const sheet = sceneSheet({ sceneOf, choose, clipsComing, clipCounts, watchForNews });

function choose(chosen, ticked, part) {
  const changing = chosen.filter((scene) => part || scene.ticked !== ticked);
  if (!changing.length) return;
  const wanted = { shown: { ticked, parts: part ? [part] : [], ...(ticked && { dont_use: false }) }, after: null };
  for (const scene of changing) pending.set(scene.id, wanted);
  render();
  const what = { scenes: changing.map(({ clip, start, end }) => ({ clip, start, end })), ticked, part };
  sending = sending.then(async () => {
    const done = await post("/api/picks", what);
    if (done) {
      wanted.after = asked;
      refreshNow();
      return;
    }
    for (const [id, each] of pending) if (each === wanted) pending.delete(id);
    render();
  });
}

function build() {
  const bar = el("div", { className: "bar" });
  const problem = el("p", { className: "warning", role: "alert" });
  const claudeChanges = el("div", { className: "told" });
  const claudeChangesText = el("p", {});
  claudeChanges.append(
    claudeChangesText,
    button("plain", "Undo", () => change("/api/picks/undo")),
    button("plain", "OK", () => change("/api/picks/seen")),
  );
  const seg = el("div", { className: "seg", role: "group", ariaLabel: "Which scenes to show" });
  const filters = Object.entries(FILTERS).map(([name, text]) =>
    button("", text, () => {
      shown = name;
      render();
    }),
  );
  seg.append(...filters);
  const find = button("arrow", icon("find"), toggleFinding, { ariaLabel: "Find or sort" });
  const groups = sceneGroups({ choose, sceneOf, open: sheet.open, changed: render });
  const foldAll = button("chip fold-all", "", groups.foldAll);
  const word = el("input", {
    id: "scene-word",
    type: "search",
    ariaLabel: "Find a scene",
    placeholder: "Find a scene",
    autocomplete: "off",
    oninput: () => render(),
  });
  const sort = button("chip", "By day", () => {
    byDay = !byDay;
    render();
  });
  const findRow = el("div", { className: "row find-row" }, word, sort);
  const tags = el("div", { className: "tag-row", role: "group", ariaLabel: "Find by tag" });
  const empty = el("div", { className: "empty" });
  const preparing = el("p", { className: "soft preparing", role: "status" });
  const splitting = el("p", { className: "soft splitting", role: "status" });
  const title = el(
    "div",
    {},
    el("h2", {}, "Tick your favorites"),
    el("p", { className: "soft" }, "Claude can choose the rest. ★ marks a good moment."),
  );
  const tools = el("div", { className: "row filter-row" }, seg, find, foldAll);
  $("scenes").replaceChildren(bar, problem, title, claudeChanges, tools, findRow, tags, preparing, splitting, groups.list, empty);
  return { bar, problem, title, claudeChanges, claudeChangesText, tools, filters, find, foldAll, word, sort, findRow, tags, preparing, splitting, groups, empty };
}

function toggleFinding() {
  finding = !finding;
  if (!finding) {
    view.word.value = "";
    byDay = false;
  }
  render();
  if (finding) view.word.focus();
}

function render() {
  if (!data) return;
  view ??= build();
  const all = scenes();
  const unwanted = all.some((scene) => scene.dont_use);
  if (!unwanted && shown === "dont_use") shown = "all";
  const ticked = all.filter((scene) => scene.ticked).length;
  drawChanges(view.bar, data, { ticked, ticksSaved: () => sending });
  view.problem.hidden = !data.error;
  view.problem.textContent = data.error ?? "";
  view.claudeChangesText.textContent = `Claude changed ${count(data.waiting, "scene")}`;
  view.claudeChanges.hidden = !data.waiting;
  Object.keys(FILTERS).forEach((name, at) => (view.filters[at].ariaPressed = String(shown === name)));
  view.filters[Object.keys(FILTERS).indexOf("dont_use")].hidden = !unwanted;
  view.find.ariaPressed = String(finding);
  view.findRow.hidden = !finding;
  view.sort.ariaPressed = String(byDay);
  const matching = matches(all);
  drawTagChips(view.tags, all, { picked, all: finding, onToggle: toggleTag });
  view.groups.show(all, matching, byDay);
  view.foldAll.hidden = !matching.length;
  view.foldAll.textContent = view.groups.anyOpen() ? "Fold all" : "Open all";
  renderEmpty(all, matching);
  sheet.refresh();
}

function toggleTag(tag) {
  if (!picked.delete(tag)) picked.add(tag);
  render();
}

function matches(all) {
  const word = finding ? view.word.value.trim().toLowerCase() : "";
  return all.filter(
    (scene) =>
      (shown === "all" || scene[shown]) &&
      [...picked].every((tag) => scene.tags.includes(tag)) &&
      (!word || searchedText(scene).includes(word)),
  );
}

function searchedText(scene) {
  const { name, clip, file, description, tags } = scene;
  const { times, used } = tileTimes(scene);
  return [name, clip, file, description, times, used, ...tags].join(" ").toLowerCase();
}

function renderEmpty(all, matching) {
  const unready = data.scenes.filter((clip) => !clip.proxy).length;
  const videos = data.scenes.filter((clip) => !isPhoto(clip));
  const done = videos.filter((clip) => clip.split).length;
  const working = status?.project.scenes.working;
  view.splitting.hidden = !working;
  view.splitting.textContent = working
    ? `Finding the scenes in your clips. ${done} of ${videos.length} are done. Tick a clip now to use all of it.`
    : "";
  view.preparing.hidden = !unready;
  view.preparing.textContent = clipsComing()
    ? `Still getting ${count(unready, "clip")} ready. You can tick ${unready === 1 ? "it" : "them"} now.`
    : notReady(unready);
  view.title.hidden = view.tools.hidden = !all.length;
  if (!all.length) view.tags.hidden = view.findRow.hidden = true;
  const looking = !all.length && status && isLooking(status);
  const kind = all.length ? (matching.length ? "" : "nothing") : data.error ? "" : looking ? "looking" : "none";
  view.empty.hidden = !kind;
  if (view.empty.drawn === kind) return;
  view.empty.drawn = kind;
  view.empty.replaceChildren(...(EMPTY[kind]?.() ?? []));
}

function showEverything() {
  shown = "all";
  picked.clear();
  view.word.value = "";
  render();
}

const EMPTY = {
  nothing: () => [el("p", {}, "No scenes like that."), button("plain", "Show everything", showEverything)],
  looking: lookingThroughFolder,
  none: () => noClips(),
};
