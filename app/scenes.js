import { $, ask, button, change, clock, count, el, icon, post, refreshNow, say, shownFolder } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { openTalk, talkIsWorking } from "./talk.js";

const TAGS_SHOWN = 8;
const SHORTEST_PART_SECONDS = 0.3;
const PART_STEP_SECONDS = 0.5;
// The engine refuses a part past the clip's end, and `length` is rounded to 2 places.
const ROUNDING_SECONDS = 0.01;
const FILTERS = { all: "All", in: "In video", good: "★ Good moments" };
const UNTAGGED = "Everything else";

let data = null;
let status = null;
let asked = 0;
let applied = 0;
let view = null;
let shown = "all";
let finding = false;
let byDay = false;
const picked = new Set();
const pending = new Map();
let sending = Promise.resolve();
let folded = null;
let sheetView = null;
const tiles = new Map();
const groups = new Map();

export async function refresh() {
  const mine = ++asked;
  const found = await ask("/api/scenes");
  if (!found) return false;
  if (!found.scenes.length || found.scenes.some((scene) => !scene.proxy)) {
    status = await ask("/api/status");
  }
  if (mine < applied) return true;
  applied = mine;
  data = found;
  for (const [id, wanted] of pending) if (wanted.after !== null && mine > wanted.after) pending.delete(id);
  render();
  return true;
}

const scenes = () => data.scenes.map((scene) => ({ ...scene, ...pending.get(scene.id)?.shown }));
const sceneOf = (id) => scenes().find((scene) => scene.id === id);

function choose(chosen, ticked, part) {
  const changing = chosen.filter((scene) => part || scene.ticked !== ticked);
  if (!changing.length) return;
  const wanted = { shown: part ? { ticked, part } : { ticked }, after: null };
  for (const scene of changing) pending.set(scene.id, wanted);
  render();
  const what = { clips: changing.map((scene) => scene.clip), ticked, part };
  sending = sending.then(async () => {
    const done = await post("/api/picks", what);
    if (done) {
      wanted.after = asked;
      refreshNow();
      return;
    }
    for (const [id, each] of pending) if (each === wanted) pending.delete(id);
    showProblem();
    render();
  });
}

function showProblem() {
  if (sheetView && openedSheet()?.startsWith("scene:")) sheetView.problem.textContent = $("message").textContent;
}

async function changeInSheet(path, what) {
  sheetView.problem.textContent = "";
  const done = await change(path, what);
  if (!done) showProblem();
  return done;
}

const foldKey = () => `folded:${shownFolder()}`;

function foldedGroups() {
  if (folded) return folded;
  try {
    folded = new Set(JSON.parse(localStorage.getItem(foldKey()) ?? "[]"));
  } catch {
    folded = new Set();
  }
  return folded;
}

function fold(names, closed) {
  for (const name of names) foldedGroups()[closed ? "add" : "delete"](name);
  localStorage.setItem(foldKey(), JSON.stringify([...foldedGroups()]));
  render();
}

function build() {
  const bar = el("div", { className: "changes" });
  const barText = el("p", { role: "status" });
  const make = button("go", "", makeDraft);
  bar.append(barText, make);
  const told = el("div", { className: "told" });
  const toldText = el("p", {});
  told.append(
    toldText,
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
  const foldAll = button("chip fold-all", "", () => {
    const names = [...view.groups.children].map((section) => section.dataset.name);
    fold(names, names.some((name) => !foldedGroups().has(name)));
  });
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
  const list = el("div", { className: "groups" });
  const empty = el("div", { className: "empty" });
  const preparing = el("p", { className: "soft preparing", role: "status" });
  const title = el(
    "div",
    {},
    el("h2", {}, "Tick what goes in your video"),
    el("p", { className: "soft" }, "★ is a hint: a good moment, used or not."),
  );
  const tools = el("div", { className: "row filter-row" }, seg, find, foldAll);
  $("scenes").replaceChildren(bar, title, told, tools, findRow, tags, preparing, list, empty);
  return { bar, barText, make, title, told, toldText, tools, filters, find, foldAll, word, sort, findRow, tags, preparing, groups: list, empty };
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

async function makeDraft() {
  view.make.disabled = true;
  await sending;
  if (await change("/api/draft/make")) openTalk();
  else view.make.disabled = false;
}

function render() {
  if (!data) return;
  view ??= build();
  const all = scenes();
  renderBar(all);
  view.toldText.textContent = `Claude changed ${count(data.waiting, "tick")}`;
  view.told.hidden = !data.waiting;
  Object.keys(FILTERS).forEach((name, at) => (view.filters[at].ariaPressed = String(shown === name)));
  view.find.ariaPressed = String(finding);
  view.findRow.hidden = !finding;
  view.sort.ariaPressed = String(byDay);
  const matching = matches(all);
  renderTags(all);
  renderGroups(all, matching);
  renderEmpty(all, matching);
  if (sheetView && openedSheet() === `scene:${sheetView.id}`) updateSheet();
}

function renderBar(all) {
  const notes = data.open_notes;
  const parts = [
    data.added && `${data.added} added`,
    data.taken_out && `${data.taken_out} taken out`,
    notes && count(notes, "note"),
  ].filter(Boolean);
  const first = !data.has_cut && all.some((scene) => scene.ticked);
  if (first) parts.push(`${all.filter((scene) => scene.ticked).length} ticked`);
  view.bar.hidden = !parts.length;
  view.barText.textContent = parts.join(", ");
  view.make.textContent = `Make draft ${data.next_draft}`;
  view.make.disabled = talkIsWorking();
}

const groupOf = (scene) => {
  if (byDay) return scene.day ? `Day ${scene.day}` : "No date";
  return scene.tags[0] ?? UNTAGGED;
};

function matches(all) {
  const word = finding ? view.word.value.trim().toLowerCase() : "";
  return all.filter(
    (scene) =>
      (shown === "all" || (shown === "in" ? scene.ticked : scene.good)) &&
      [...picked].every((tag) => scene.tags.includes(tag)) &&
      (!word || [scene.name, scene.description, ...scene.tags].join(" ").toLowerCase().includes(word)),
  );
}

function renderTags(all) {
  const counts = new Map();
  for (const scene of all) {
    if (![...picked].every((tag) => scene.tags.includes(tag))) continue;
    for (const tag of scene.tags) counts.set(tag, (counts.get(tag) ?? 0) + 1);
  }
  const others = [...counts]
    .filter(([tag]) => !picked.has(tag))
    .sort(([one, many], [two, more]) => more - many || one.localeCompare(two))
    .slice(0, finding ? undefined : TAGS_SHOWN);
  const chips = [...[...picked].map((tag) => [tag, null]), ...others];
  const key = JSON.stringify(chips);
  view.tags.hidden = !chips.length;
  if (view.tags.drawn === key) return;
  view.tags.drawn = key;
  const focused = view.tags.contains(document.activeElement) && document.activeElement.id;
  view.tags.replaceChildren(
    ...chips.map(([tag, number]) =>
      el(
        "button",
        {
          type: "button",
          className: "chip",
          id: `find-tag-${tag}`,
          ariaPressed: String(number === null),
          onclick: () => {
            if (!picked.delete(tag)) picked.add(tag);
            render();
          },
        },
        tag,
        el("small", {}, number === null ? "×" : String(number)),
      ),
    ),
  );
  if (focused) $(focused)?.focus({ preventScroll: true });
}

function ordered(all) {
  const sizes = new Map();
  for (const scene of all) sizes.set(groupOf(scene), (sizes.get(groupOf(scene)) ?? 0) + 1);
  const dayNumber = (name) => Number(name.slice("Day ".length)) || Infinity;
  return [...sizes.keys()].sort((one, two) => {
    if (byDay) return dayNumber(one) - dayNumber(two);
    return (one === UNTAGGED) - (two === UNTAGGED) || sizes.get(two) - sizes.get(one) || one.localeCompare(two);
  });
}

function arrange(parent, wanted) {
  const focused = document.activeElement;
  wanted.forEach((node, at) => {
    if (parent.children[at] !== node) parent.insertBefore(node, parent.children[at] ?? null);
  });
  while (parent.children.length > wanted.length) parent.lastChild.remove();
  if (focused !== document.activeElement && parent.contains(focused)) focused.focus({ preventScroll: true });
}

function renderGroups(all, matching) {
  const found = new Map();
  for (const scene of matching) {
    if (!found.has(groupOf(scene))) found.set(groupOf(scene), []);
    found.get(groupOf(scene)).push(scene);
  }
  const sections = ordered(all)
    .filter((name) => found.has(name))
    .map((name) => updateGroup(name, found.get(name)));
  arrange(view.groups, sections);
  view.foldAll.hidden = !sections.length;
  const open = sections.some((section) => !foldedGroups().has(section.dataset.name));
  view.foldAll.textContent = open ? "Fold all" : "Open all";
}

function newGroup(name) {
  const group = { scenes: [] };
  group.box = el("input", {
    type: "checkbox",
    id: `all-${name}`,
    ariaLabel: `All of ${name} in the video`,
    onchange: () => choose(group.scenes, group.box.checked),
  });
  const toggle = () => fold([name], !foldedGroups().has(name));
  group.count = el("span", { className: "soft small" });
  group.arrow = button("arrow", icon("fold"), toggle, { id: `fold-${name}` });
  group.list = el("ul", { className: "tiles" });
  const head = el("div", { className: "group-head" }, group.box, el("h3", { onclick: toggle }, name), group.count, group.arrow);
  group.section = el("section", { className: "group" }, head, group.list);
  group.section.dataset.name = name;
  return group;
}

function updateGroup(name, mine) {
  if (!groups.has(name)) groups.set(name, newGroup(name));
  const group = groups.get(name);
  group.scenes = mine;
  const on = mine.filter((scene) => scene.ticked).length;
  group.box.checked = on === mine.length;
  group.box.indeterminate = on > 0 && on < mine.length;
  group.count.textContent = `${on} of ${mine.length} in the video`;
  const closed = foldedGroups().has(name);
  group.section.classList.toggle("folded", closed);
  group.arrow.ariaExpanded = String(!closed);
  group.arrow.ariaLabel = `${closed ? "Open" : "Fold"} ${name}`;
  group.list.hidden = closed;
  if (!closed) arrange(group.list, mine.map(updateTile));
  return group.section;
}

const middle = ([start, end]) => (start + end) / 2;

function stillOf(scene) {
  if (!scene.proxy) return `/thumbnail/${scene.id}`;
  const moment = scene.moments[0];
  const span = scene.part ?? (moment ? [moment.start, moment.end] : [0, scene.length ?? 0]);
  return `/still/${scene.id}?at=${middle(span).toFixed(1)}`;
}

function showPicture(picture, scene) {
  const wanted = stillOf(scene);
  if (picture.wanted === wanted) return;
  picture.wanted = wanted;
  picture.onerror = () => {
    picture.onerror = null;
    picture.src = `/thumbnail/${scene.id}`;
  };
  picture.src = wanted;
}

function newTile(id) {
  const tile = {};
  tile.picture = el("img", { alt: "", loading: "lazy", draggable: false });
  tile.changed = el("b", { className: "new" });
  tile.star = el("b", { className: "star", title: "Good moment" }, "★");
  tile.name = el("span", {});
  tile.see = button("see", "", () => openScene(id), { id: `see-${id}` });
  tile.see.replaceChildren(tile.picture, tile.changed, tile.star, tile.name);
  tile.box = el("input", { type: "checkbox", id: `in-${id}`, onchange: () => choose([sceneOf(id)], tile.box.checked) });
  tile.word = el("span", { ariaHidden: "true" }, "In video");
  tile.item = el("li", { className: "scene" }, tile.see, el("label", { className: "tick" }, tile.box, tile.word));
  return tile;
}

function updateTile(scene) {
  if (!tiles.has(scene.id)) tiles.set(scene.id, newTile(scene.id));
  const tile = tiles.get(scene.id);
  const stamp = JSON.stringify([scene.name, scene.ticked, scene.good, scene.changed, stillOf(scene)]);
  if (tile.stamp === stamp) return tile.item;
  tile.stamp = stamp;
  showPicture(tile.picture, scene);
  tile.item.classList.toggle("on", scene.ticked);
  tile.changed.hidden = !scene.changed;
  tile.changed.textContent = scene.changed === "added" ? "Claude added" : "Claude took out";
  tile.changed.classList.toggle("gone", scene.changed === "taken_out");
  tile.star.hidden = !scene.good;
  tile.name.textContent = scene.name;
  tile.see.title = scene.name;
  tile.see.ariaLabel = `Look at ${scene.name}${scene.good ? ", a good moment" : ""}`;
  tile.box.checked = scene.ticked;
  tile.box.ariaLabel = `${scene.name} is in the video`;
  tile.word.hidden = !scene.ticked;
  return tile.item;
}

function renderEmpty(all, matching) {
  const unready = all.filter((scene) => !scene.proxy).length;
  view.preparing.hidden = !unready;
  view.preparing.textContent = `Still preparing ${count(unready, "clip")}. You can tick them already.`;
  view.title.hidden = view.tools.hidden = !all.length;
  if (!all.length) view.tags.hidden = view.findRow.hidden = true;
  const clips = status?.project.clips;
  const looking = !all.length && (status?.steps.scan.status === "missing" || clips?.working || status?.project.ours);
  const kind = all.length ? (matching.length ? "" : "nothing") : looking ? "looking" : "none";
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
  looking: () => [
    el("h2", {}, "Looking through your folder"),
    el("p", {}, "Your clips are still being prepared. They show up here as soon as they're found."),
  ],
  none: () => [
    el("h2", {}, "No clips yet"),
    el("p", {}, "Put your videos and photos in this trip's folder, then look again."),
    el(
      "div",
      { className: "row" },
      button("go", "Open the folder", () => change("/api/clips/show")),
      button("plain", "Look for new clips", () => change("/api/prepare")),
    ),
  ],
};

function openScene(id) {
  const scene = sceneOf(id);
  sheetView = buildSheet(scene);
  openSheet(`scene:${id}`, scene.name, id, () => sheetView.nodes);
  updateSheet();
  sheetView.video?.play().catch(() => {});
}

function playerOf(scene) {
  if (!scene.length || !scene.proxy) {
    const picture = el("img", { className: "big", alt: scene.name });
    showPicture(picture, scene);
    return { picture };
  }
  const video = el("video", {
    className: "big",
    src: `/video/${scene.id}`,
    poster: stillOf(scene),
    controls: true,
    muted: true,
    loop: true,
    autoplay: true,
    playsInline: true,
  });
  video.onseeked = () => {
    const next = video.nextSeek;
    video.nextSeek = undefined;
    if (next !== undefined) video.currentTime = next;
  };
  return { video };
}

function seek(video, at) {
  if (video.seeking) video.nextSeek = at;
  else video.currentTime = at;
}

function buildSheet(first) {
  const { id, length } = first;
  const made = { id, dragging: null, ...playerOf(first) };
  made.ticked = el("input", { type: "checkbox", id: "sheet-in", onchange: () => choose([sceneOf(id)], made.ticked.checked) });
  made.good = button("chip", "★ Good moment", () => {
    const { clip, good } = sceneOf(id);
    changeInSheet("/api/picks/good", { clip, good: !good });
  });
  made.why = el("p", {});
  made.words = el("textarea", { id: "sheet-words", rows: 2, oninput: () => updateSheet() });
  made.save = button("plain", "Save", async () => {
    const text = made.words.value;
    if (await changeInSheet("/api/describe", { clip: sceneOf(id).clip, text })) made.filled = undefined;
  });
  made.claudes = button("link", "Use Claude's words again", async () => {
    if (await changeInSheet("/api/describe", { clip: sceneOf(id).clip, text: "" })) made.filled = undefined;
  });
  made.problem = el("p", { className: "problem", role: "alert" });
  made.tags = el("div", { className: "row" });
  made.tag = el("input", { id: "sheet-tag", ariaLabel: "Add a tag", placeholder: "+ tag", maxLength: 30, autocomplete: "off" });
  const addTag = el("form", { className: "add-tag" }, made.tag);
  addTag.onsubmit = async (event) => {
    event.preventDefault();
    const tag = made.tag.value.trim();
    if (tag && (await changeInSheet("/api/tag", { clip: sceneOf(id).clip, tag, on: true }))) made.tag.value = "";
  };
  made.saw = el("div", { className: "more" });
  made.nodes = [
    made.video ?? made.picture,
    length && partPicker(made, length),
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
    made.problem,
    el("details", {}, el("summary", {}, "What Claude saw"), made.saw),
  ];
  return made;
}

function partPicker(made, length) {
  const end = Math.max(0, length - ROUNDING_SECONDS);
  const fill = el("i", {});
  const handles = ["Where the part starts", "Where the part ends"].map((name) =>
    el("button", { type: "button", role: "slider", ariaLabel: name, ariaValueMin: "0", ariaValueMax: String(length) }),
  );
  const bar = el("div", { className: "trim" }, fill, ...handles);
  const hint = el("p", { className: "soft small" });
  const at = (event) => {
    const { left, width } = bar.getBoundingClientRect();
    return Math.min(end, Math.max(0, ((event.clientX - left) / width) * length));
  };
  const show = ([start, stop]) => {
    fill.style.left = `${(start / length) * 100}%`;
    fill.style.width = `${((stop - start) / length) * 100}%`;
    [start, stop].forEach((value, which) => {
      handles[which].style.left = `${(value / length) * 100}%`;
      handles[which].ariaValueNow = value.toFixed(1);
      handles[which].ariaValueText = clock(value);
    });
  };
  const keep = (part) => {
    made.dragging = null;
    choose([sceneOf(made.id)], true, part.map((value) => Number(value.toFixed(3))));
    if (!made.video) return;
    made.video.nextSeek = undefined;
    made.video.currentTime = part[0];
    made.video.play().catch(() => {});
  };
  const move = (from, to) => {
    made.dragging = [Math.min(from, to), Math.max(from, to)];
    show(made.dragging);
    hint.textContent = `Using ${clock(made.dragging[0])} to ${clock(made.dragging[1])}`;
    if (made.video) seek(made.video, to);
  };
  let from = null;
  bar.onpointerdown = (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    bar.setPointerCapture(event.pointerId);
    const [start, stop] = partOf(sceneOf(made.id), end);
    const grabbed = handles.indexOf(event.target);
    from = grabbed < 0 ? at(event) : grabbed ? start : stop;
    made.video?.pause();
    move(from, at(event));
  };
  bar.onpointermove = (event) => from !== null && move(from, at(event));
  bar.onpointerup = () => {
    if (from === null) return;
    from = null;
    const [start, stop] = made.dragging;
    if (stop - start >= SHORTEST_PART_SECONDS) return keep(made.dragging);
    made.dragging = null;
    updateSheet();
  };
  bar.onpointercancel = () => {
    from = made.dragging = null;
    updateSheet();
  };
  handles.forEach((handle, which) => {
    handle.onkeydown = (event) => {
      const way = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key];
      if (!way) return;
      event.preventDefault();
      const part = [...(made.dragging ?? partOf(sceneOf(made.id), end))];
      const low = which ? part[0] + SHORTEST_PART_SECONDS : 0;
      const high = which ? end : part[1] - SHORTEST_PART_SECONDS;
      part[which] = Math.min(high, Math.max(low, part[which] + way * PART_STEP_SECONDS));
      made.video?.pause();
      made.dragging = part;
      show(part);
      hint.textContent = `Using ${clock(part[0])} to ${clock(part[1])}`;
      if (made.video) seek(made.video, part[which]);
    };
    const settle = () => made.dragging && from === null && keep(made.dragging);
    handle.onkeyup = settle;
    handle.onblur = settle;
  });
  made.showPart = (scene) => {
    if (made.dragging) return;
    show(partOf(scene, end));
    bar.classList.toggle("off", !scene.ticked);
    const [start, stop] = partOf(scene, end);
    hint.textContent = scene.part
      ? `Using ${clock(start)} to ${clock(stop)} of ${clock(length)}. Slide along the bar to pick another part.`
      : "Slide along the bar to pick the part to use.";
  };
  return el("div", { className: "part" }, bar, hint);
}

const partOf = (scene, end) => scene.part ?? [0, end];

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
      button("chip", `${tag} ×`, () => changeInSheet("/api/tag", { clip: scene.clip, tag, on: false }), {
        ariaLabel: `Take off the tag ${tag}`,
      }),
    ),
  );
  if (focused) sheetView.tag.focus({ preventScroll: true });
}

function seen(scene) {
  const notes = scene.watched.map((part) => part.notes);
  const joined = (read) => [...new Set(notes.flatMap(read).filter(Boolean))].join(" ");
  const facts = [
    ["What happens", joined((each) => each.action_arc)],
    ["Camera", joined((each) => each.camera)],
    ["Mood", joined((each) => each.mood)],
    ["Light", joined((each) => each.light)],
    ["Watch out for", joined((each) => (each.awkward ?? []).map((spot) => spot.why && `${clock(spot.at)} ${spot.why}.`))],
    ["Good moments", scene.moments.map((each) => `${clock(each.start)} ${each.text}`).join(". ")],
  ].filter(([, text]) => text);
  if (facts.length) return el("dl", { className: "facts" }, ...facts.flatMap(([name, text]) => [el("dt", {}, name), el("dd", {}, text)]));
  return el("p", { className: "soft" }, scene.watch_failed ? "Claude couldn't watch this one." : "Claude hasn't watched this one yet.");
}

function renderSaw(scene) {
  const key = JSON.stringify([scene.watched, scene.moments, scene.watch_failed]);
  if (sheetView.saw.drawn === key) return;
  sheetView.saw.drawn = key;
  sheetView.saw.replaceChildren(seen(scene));
}
