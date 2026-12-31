import { $, button, el, icon, shownFolder, span } from "./common.js";
import { tagCounts } from "./scene-tags.js";
import { showStill, stillOf } from "./still.js";
import { spans } from "./trim.js";

const NARROWEST_TILE_PIXELS = 172;
const FEWEST_COLUMNS = 2;

const foldKey = () => `folded:${shownFolder()}`;

function savedFolds() {
  try {
    return new Set(JSON.parse(localStorage.getItem(foldKey()) ?? "[]"));
  } catch {
    return new Set();
  }
}

const mostShared = (counts, untagged) => (scene) =>
  scene.tags.reduce((best, tag) => (counts.get(tag) > counts.get(best) ? tag : best), scene.tags[0]) ?? untagged;

const dayOf = (scene) => (scene.day ? `Day ${scene.day}` : "No date");
const dayNumber = (name) => Number(name.slice("Day ".length)) || Infinity;

function ordered(names, byDay, untagged) {
  const sizes = new Map();
  for (const name of names) sizes.set(name, (sizes.get(name) ?? 0) + 1);
  return [...sizes.keys()].sort((one, two) => {
    if (byDay) return dayNumber(one) - dayNumber(two);
    return (one === untagged) - (two === untagged) || sizes.get(two) - sizes.get(one) || one.localeCompare(two);
  });
}

export function mostAreUpright(pictures) {
  const loaded = pictures.filter((picture) => picture.naturalWidth);
  const upright = loaded.filter((picture) => picture.naturalHeight > picture.naturalWidth);
  return upright.length * 2 > loaded.length;
}

export function keepingFocus(parent, move) {
  const focused = document.activeElement;
  move();
  if (focused !== document.activeElement && parent.contains(focused)) focused.focus({ preventScroll: true });
}

export const arrange = (parent, wanted) =>
  keepingFocus(parent, () => {
    wanted.forEach((node, at) => {
      if (parent.children[at] !== node) parent.insertBefore(node, parent.children[at] ?? null);
    });
    while (parent.children.length > wanted.length) parent.lastChild.remove();
  });

const usable = (scenes) => scenes.filter((scene) => !scene.dont_use);

export function tileTimes({ several, start, end, parts }) {
  if (!several) return { times: "", used: "" };
  return { times: span(start, end), used: parts.length ? `Using ${spans(parts)}` : "" };
}

export function sceneGroups({ choose, sceneOf, open, openedScene, changed, focusElsewhere }) {
  const list = el("div", { className: "groups" });
  const tiles = new Map();
  const groups = new Map();
  let folded = null;
  let leftWhileOpen = null;
  const folds = () => (folded ??= savedFolds());

  function fold(names, closed) {
    for (const name of names) folds()[closed ? "add" : "delete"](name);
    localStorage.setItem(foldKey(), JSON.stringify([...folds()]));
    changed();
  }

  function fillRows() {
    if (!list.clientWidth) return;
    const gap = parseFloat(getComputedStyle(list).columnGap) || 0;
    const fitting = Math.floor((list.clientWidth + gap) / (NARROWEST_TILE_PIXELS + gap));
    const columns = Math.max(FEWEST_COLUMNS, fitting);
    list.style.setProperty("--columns", columns);
    for (const section of list.children) {
      const group = groups.get(section.dataset.name);
      section.style.setProperty("--span", folds().has(section.dataset.name) ? 1 : Math.min(group.scenes.length, columns));
    }
  }

  const shownIds = () => [...list.querySelectorAll(".tiles:not([hidden]) > .scene")].map((item) => item.dataset.id);

  function focusNearest(ids) {
    const shown = new Set(shownIds());
    const near = ids.find((id) => shown.has(id));
    if (near) $(`see-${near}`).focus();
    else focusElsewhere();
  }

  function keepFocusNearby(before, focused, opened) {
    const id = focused ?? opened;
    const at = before.indexOf(id);
    if (at < 0 || shownIds().includes(id)) return;
    const nearby = [...before.slice(at + 1), ...before.slice(0, at).reverse()];
    if (focused) focusNearest(nearby);
    else leftWhileOpen = { id, nearby };
  }

  $("sheet").addEventListener("close", () => {
    if (leftWhileOpen && document.activeElement === document.body) focusNearest([leftWhileOpen.id, ...leftWhileOpen.nearby]);
    leftWhileOpen = null;
  });

  new ResizeObserver(() => requestAnimationFrame(fillRows)).observe(list);
  list.addEventListener("load", shapeTiles, true);

  function shapeTiles() {
    list.classList.toggle("upright", mostAreUpright([...tiles.values()].map(({ picture }) => picture)));
  }

  function newGroup(name) {
    const group = { scenes: [] };
    group.box = el("input", {
      type: "checkbox",
      id: `all-${name}`,
      ariaLabel: `All of ${name} in the video`,
      onchange: () => choose(usable(group.scenes), group.box.checked),
    });
    const toggle = () => fold([name], !folds().has(name));
    group.count = el("span", { className: "soft small" });
    group.arrow = button("arrow", icon("fold"), toggle, { id: `fold-${name}` });
    group.list = el("ul", { className: "tiles" });
    const head = el("div", { className: "group-head" }, group.box, el("h3", { onclick: toggle, title: name }, name), group.count, group.arrow);
    group.section = el("section", { className: "group" }, head, group.list);
    group.section.dataset.name = name;
    return group;
  }

  function updateGroup(name, mine) {
    if (!groups.has(name)) groups.set(name, newGroup(name));
    const group = groups.get(name);
    group.scenes = mine;
    const on = mine.filter((scene) => scene.ticked).length;
    const tickable = usable(mine).length;
    group.box.hidden = !tickable;
    group.count.style.visibility = tickable ? "" : "hidden";
    group.box.checked = tickable > 0 && on === tickable;
    group.box.indeterminate = on > 0 && on < tickable;
    group.count.textContent = `${on} of ${tickable} in the video`;
    const closed = folds().has(name);
    group.section.classList.toggle("folded", closed);
    group.arrow.ariaExpanded = String(!closed);
    group.arrow.ariaLabel = `${closed ? "Open" : "Fold"} ${name}`;
    group.list.hidden = closed;
    if (!closed) arrange(group.list, mine.map(updateTile));
    return group.section;
  }

  function newTile(id) {
    const tile = {};
    tile.picture = el("img", { alt: "", loading: "lazy", draggable: false });
    tile.changed = el("b", { className: "new" });
    tile.star = el("b", { className: "star", title: "Good moment" }, "★");
    tile.unwanted = el("b", { className: "unwanted" }, icon("crossed"), "Don’t use");
    tile.title = el("span", {});
    tile.under = el("small", {});
    tile.see = button("see", "", () => open(id), { id: `see-${id}` });
    tile.see.replaceChildren(tile.picture, tile.changed, tile.star, tile.unwanted, tile.title, tile.under);
    tile.box = el("input", { type: "checkbox", id: `in-${id}`, onchange: () => choose([sceneOf(id)], tile.box.checked) });
    tile.word = el("span", { ariaHidden: "true" }, "In video");
    tile.item = el("li", { className: "scene" }, tile.see, el("label", { className: "tick" }, tile.box, tile.word));
    tile.item.dataset.id = id;
    return tile;
  }

  function updateTile(scene) {
    if (!tiles.has(scene.id)) tiles.set(scene.id, newTile(scene.id));
    const tile = tiles.get(scene.id);
    const { times, used } = tileTimes(scene);
    const title = used || times || scene.name;
    const stamp = JSON.stringify([scene.name, times, title, scene.ticked, scene.dont_use, scene.good, scene.changed, stillOf(scene)]);
    if (tile.stamp === stamp) return tile.item;
    tile.stamp = stamp;
    showStill(tile.picture, scene);
    tile.item.classList.toggle("on", scene.ticked);
    tile.item.classList.toggle("off", scene.dont_use);
    tile.changed.hidden = !scene.changed;
    tile.changed.textContent = scene.changed === "added" ? "Claude added" : "Claude took out";
    tile.changed.classList.toggle("gone", scene.changed === "taken_out");
    tile.star.hidden = !scene.good || scene.dont_use;
    tile.unwanted.hidden = !scene.dont_use;
    tile.title.textContent = title;
    tile.under.textContent = scene.name;
    tile.under.hidden = !scene.several;
    tile.see.title = scene.name;
    const called = [scene.name, times, used.toLowerCase()].filter(Boolean).join(", ");
    const unwanted = scene.dont_use ? ", don’t use" : "";
    tile.see.ariaLabel = `Look at ${called}${scene.good ? ", a good moment" : ""}${unwanted}`;
    tile.box.checked = scene.ticked;
    tile.box.ariaLabel = `${called} is in the video${unwanted}`;
    tile.word.hidden = !scene.ticked;
    return tile.item;
  }

  return {
    list,
    anyOpen: () => [...list.children].some((section) => !folds().has(section.dataset.name)),
    foldAll() {
      const names = [...list.children].map((section) => section.dataset.name);
      fold(names, names.some((name) => !folds().has(name)));
    },
    show(all, matching, byDay) {
      const before = shownIds();
      const focused = document.activeElement?.closest("#scenes .scene")?.dataset.id;
      const untagged = all.some((scene) => scene.tags.length) ? "The rest" : "All clips";
      const groupOf = byDay ? dayOf : mostShared(tagCounts(all), untagged);
      const found = new Map();
      for (const scene of matching) {
        if (!found.has(groupOf(scene))) found.set(groupOf(scene), []);
        found.get(groupOf(scene)).push(scene);
      }
      const names = ordered(all.map(groupOf), byDay, untagged).filter((name) => found.has(name));
      arrange(list, names.map((name) => updateGroup(name, found.get(name))));
      fillRows();
      keepFocusNearby(before, focused, openedScene());
    },
  };
}
