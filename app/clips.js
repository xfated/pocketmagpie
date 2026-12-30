import { $, ask, button, clock, count, draw, el, longDate, post, say } from "./common.js";
import { readScenes } from "./changes.js";
import { clipsAreComing, isLooking, lookForNewClips, lookingThroughFolder, noClips, notReady, prepare } from "./notices.js";
import { arrange, mostAreUpright } from "./scene-groups.js";
import { sceneSheet } from "./scene-sheet.js";
import { showStill, stillOf } from "./still.js";

let data = null;
let status = null;
let asked = 0;
let applied = 0;
let view = null;
let adding = false;
let looking = false;
const tiles = new Map();
const days = new Map();

export async function refresh() {
  const mine = ++asked;
  const [found, now] = await Promise.all([readScenes(), ask("/api/status")]);
  if (!found || !now) return false;
  if (mine < applied) return true;
  applied = mine;
  data = found.error && !found.scenes.length && data ? { ...data, error: found.error } : found;
  status = now;
  render();
  return true;
}

const dateOf = (scene) => scene.taken && longDate(`${scene.taken.slice(0, 10)}T00:00`);
const lengthOf = (scene) => (scene.kind === "photo" ? "Photo" : clock(scene.length));

function sceneOf(id) {
  const scene = data.scenes.find((each) => each.id === id);
  return scene && { ...scene, name: scene.file, about: [dateOf(scene), lengthOf(scene)].filter(Boolean).join(", ") };
}

const clipsComing = () => status && clipsAreComing(status);
const sheet = sceneSheet({ sceneOf, clipsComing });

async function addClips() {
  if (!(await post("/api/clips/show"))) return;
  adding = true;
  render();
}

async function look() {
  looking = true;
  say("Looking. This can take a few minutes.");
  render();
  if (await lookForNewClips()) adding = false;
  looking = false;
  render();
}

function build() {
  const problem = el("p", { className: "warning", role: "alert" });
  const head = el("div", { className: "head" }, el("h2", {}, "Your clips"), button("plain", "Add clips", addClips, { id: "add-clips" }));
  const lead = el("p", { className: "soft" });
  const coming = el("div", { className: "more", role: "status" });
  const added = el("div", { className: "more" });
  const list = el("div", { className: "days" });
  const empty = el("div", { className: "empty" });
  const unusable = el("div");
  list.addEventListener(
    "load",
    () => list.classList.toggle("upright", mostAreUpright([...tiles.values()].map(({ picture }) => picture))),
    true,
  );
  $("clips").replaceChildren(problem, head, lead, coming, added, list, empty, unusable);
  return { problem, head, lead, coming, added, list, empty, unusable };
}

function render() {
  if (!data) return;
  view ??= build();
  const { scenes } = data;
  const coming = clipsAreComing(status);
  view.problem.hidden = !data.error;
  view.problem.textContent = data.error ?? "";
  view.head.hidden = view.lead.hidden = !scenes.length;
  renderLead(scenes);
  renderComing(scenes, coming);
  renderAdded(scenes, coming);
  renderDays(scenes, coming);
  renderEmpty(scenes);
  renderUnusable(status.project.unusable);
  sheet.refresh();
}

function renderLead(scenes) {
  const photos = scenes.filter((scene) => scene.kind === "photo").length;
  const videos = scenes.length - photos;
  const held = [videos && count(videos, "video"), photos && count(photos, "photo")].filter(Boolean).join(" and ");
  draw(view.lead, held, () => [`${held}. Pick the ones for your video in `, el("a", { href: "#scenes" }, "Scenes"), "."]);
}

function renderComing(scenes, coming) {
  const unready = scenes.filter((scene) => !scene.proxy).length;
  const ready = scenes.length - unready;
  draw(view.coming, [ready, unready, coming], () => {
    if (!unready) return [];
    if (!coming) {
      return [el("div", { className: "row" }, el("p", {}, notReady(unready)), button("go", "Get the rest ready", prepare, { id: "get-rest" }))];
    }
    return [
      el("progress", { value: ready, max: scenes.length, ariaLabel: "Clips ready" }),
      el("p", { className: "soft" }, `${ready} of ${scenes.length} ready. It carries on if you look around.`),
    ];
  });
}

function renderAdded(scenes, coming) {
  const changed = status.steps.scan.status === "stale";
  const wanted = Boolean(scenes.length) && (adding || changed);
  const waiting = coming && !looking && scenes.some((scene) => !scene.proxy);
  draw(view.added, [wanted, waiting, adding, looking], () => {
    if (!wanted) return [];
    if (waiting) return [el("p", {}, "Look for new clips once these are ready.")];
    const words = adding ? "Put your clips in the folder that opened, then look for them." : "Something changed in your folder.";
    return [el("div", { className: "row" }, el("p", {}, words), button("go", "Look for new clips", look, { id: "look", disabled: looking }))];
  });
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
  const unready = !scene.proxy && scene.kind !== "photo" ? (coming ? "getting ready" : "not ready yet") : "";
  const about = [lengthOf(scene), unready].filter(Boolean).join(", ");
  const stamp = JSON.stringify([scene.file, scene.kind, about, stillOf(scene)]);
  if (tile.stamp === stamp) return tile.item;
  tile.stamp = stamp;
  showStill(tile.picture, scene);
  tile.name.textContent = scene.file;
  tile.about.textContent = about;
  tile.see.title = scene.file;
  tile.see.ariaLabel = `${scene.kind === "photo" ? "Look at" : "Play"} ${scene.file}`;
  return tile.item;
}

const filmedAt = (scene) => (scene.taken ? Date.parse(scene.taken) : Infinity);
const inFilmingOrder = (one, two) => filmedAt(one) - filmedAt(two) || one.file.localeCompare(two.file, undefined, { numeric: true });
const headingOf = (scene) => (scene.day ? `Day ${scene.day}, ${dateOf(scene)}` : "No date");

function newDay(name) {
  const list = el("ul", { className: "tiles" });
  return { list, section: el("section", {}, el("h3", {}, name), list) };
}

function renderDays(scenes, coming) {
  const found = new Map();
  for (const scene of [...scenes].sort(inFilmingOrder)) {
    const name = headingOf(scene);
    if (!found.has(name)) found.set(name, []);
    found.get(name).push(scene);
  }
  const sections = [...found].map(([name, mine]) => {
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

function renderEmpty(scenes) {
  const kind = scenes.length || data.error ? "" : isLooking(status) ? "looking" : "none";
  view.empty.hidden = !kind;
  draw(view.empty, kind, () => (kind === "looking" ? lookingThroughFolder() : kind === "none" ? noClips() : []));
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
