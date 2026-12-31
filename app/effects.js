import { $, ask, button, draw, el, say } from "./common.js";
import { fetchAgainWhatTheAppMissed, offlineLine } from "./effect-examples.js";
import { filtered, KINDS, SUBJECTS, TAG_WORDS, tagsOf, TRANSITION_WORDS } from "./effect-search.js";
import { alsoForgotten, capitalised, keyOf, listedEffects, openEffect, videoTypesLine } from "./effect-sheet.js";
import { idOf, markTile, pictureOf, playInTurn, tileOf } from "./effect-tiles.js";
import { learnStyle } from "./learn-style.js";
import { closeSheet, openSheet } from "./sheet.js";

const TILES_AT_A_TIME = 36;
const EVERYTHING = { search: "", kind: "all", tags: [], subject: "", transitionType: "" };

let effects = null;
let byName = null;
let crossed = null;
let answers = [];
let parts = null;
let filters = { ...EVERYTHING };
let tilesShown = TILES_AT_A_TIME;
let isEditing = false;
let offered = null;
let removed = null;
let reads = 0;
let applied = 0;
let saving = Promise.resolve();
const sending = new Map();
const tiles = new Map();
const offer = el("div", { className: "offer", role: "status" });

const listed = (name) => byName.get(keyOf(name));

export async function refresh() {
  if (!effects) {
    const found = await listedEffects();
    if (!found) return false;
    if (!effects) {
      byName = found;
      effects = [...found.values()];
      parts = build();
    }
  }
  return read();
}

async function read(pressed) {
  const mine = ++reads;
  const found = await ask("/api/effects");
  if (!found) return false;
  fetchAgainWhatTheAppMissed();
  if (mine < applied) return true;
  applied = mine;
  answers = found.answers;
  for (const [key, sent] of sending) if (mine > sent.savedBefore) sending.delete(key);
  keptInPlace(pressed, show);
  return true;
}

function withSent() {
  const rows = new Map(answers.map((answer) => [keyOf(answer.effect), answer]));
  for (const [key, { effect, choice }] of sending) {
    const before = rows.get(key);
    if (choice === "none") rows.delete(key);
    else {
      const fresh = { effect, condition: "", video_types: [], guide: "", is_own: false, holds_more: false, look: null };
      rows.set(key, { ...fresh, ...before, choice, only_rules_out: false });
    }
  }
  return rows;
}

function keptInPlace(pressed, change) {
  if (!pressed?.isConnected || $("effects").hidden) return change();
  const top = () => pressed.getBoundingClientRect().top;
  const before = top();
  change();
  scrollBy(0, top() - before);
}

function show() {
  const rows = withSent();
  drawLiked([...rows.values()]);
  drawChips();
  drawTiles(rows);
}

function hideNotices() {
  offered = null;
  removed = null;
  crossed = null;
  offer.remove();
  drawRemoved();
}

async function save(effect, choice, pressed) {
  const key = keyOf(effect);
  const sent = { effect, choice, savedBefore: Infinity };
  sending.set(key, sent);
  const showInPlace = () => keptInPlace(pressed, show);
  showInPlace();
  say("");
  saving = saving.then(() => ask("/api/effects/tap", { effect, choice }));
  const result = await saving;
  if (!result?.saved) {
    if (sending.get(key) === sent) sending.delete(key);
    showInPlace();
    return result ? open(effect) : undefined;
  }
  sent.savedBefore = reads;
  await read(pressed);
  return true;
}

async function tap(name, choice) {
  const heart = choice === "liked";
  const pressedId = `${heart ? "heart" : "thumb"}-${idOf(name)}`;
  const pressed = $(pressedId);
  keptInPlace(pressed, hideNotices);
  const answer = withSent().get(keyOf(name));
  if (answer?.holds_more) return open(name);
  const isPressed = heart ? !answer?.only_rules_out && ["liked", "sometimes"].includes(answer?.choice) : answer?.choice === "disliked";
  const given = isPressed ? "none" : choice;
  const mine = given === "none" ? null : { name };
  offered = mine;
  if ((await save(name, given, pressed)) && mine && offered === mine) {
    drawOffer(name, heart ? `You love ${name}.` : `You don’t want ${name}.`, pressedId);
  }
}

function drawOffer(name, words, pressedId) {
  const sayMore = () => {
    $(pressedId).focus({ preventScroll: true });
    open(name, { focusWords: true });
  };
  tiles.get(name).tile.append(offer);
  offer.replaceChildren(el("span", {}, words), button("link", "Say when or why", sayMore, { id: "effect-say-more" }));
}

function open(name, options) {
  hideNotices();
  return openEffect(name, options);
}

function change(to) {
  hideNotices();
  filters = { ...filters, ...to };
  tilesShown = TILES_AT_A_TIME;
  show();
}

function chooseKind(kind) {
  if (kind === filters.kind) return;
  change({ kind, transitionType: "", tags: kind === "transition" ? [] : filters.tags });
}

function showAll() {
  change(EVERYTHING);
  parts.search.value = "";
  parts.subject.value = "";
  $("kind-all").focus();
}

function showMore() {
  const first = tilesShown;
  tilesShown += TILES_AT_A_TIME;
  show();
  parts.grid.children[first]?.querySelector(".see-effect").focus();
}

function build() {
  const search = el("input", { id: "effects-search", type: "search", placeholder: "Find an effect", ariaLabel: "Find an effect" });
  search.oninput = () => change({ search: search.value });
  const kinds = el(
    "div",
    { className: "seg kinds", role: "group", ariaLabel: "Which kind to show" },
    ...KINDS.map(([kind, words]) => button("", words, () => chooseKind(kind), { id: `kind-${kind}` })),
  );
  const subject = el(
    "select",
    { id: "effects-subject" },
    el("option", { value: "" }, "Anything you filmed"),
    ...Object.entries(SUBJECTS).map(([value, words]) => el("option", { value }, words)),
  );
  subject.onchange = () => change({ subject: subject.value });
  const made = {
    search,
    subject,
    kinds,
    filterRow: el(
      "div",
      { className: "row filter-row" },
      search,
      kinds,
      el("label", { className: "subject" }, "Good for", subject),
    ),
    liked: el("section", { className: "liked", ariaLabel: "Liked" }),
    chips: el("div", { className: "chips", role: "group" }),
    found: el("p", { className: "hidden-text", role: "status" }),
    none: el(
      "div",
      { className: "none", hidden: true },
      el("p", { className: "soft" }, "Nothing matches."),
      button("plain", "Show all", showAll, { id: "effects-show-all" }),
    ),
    grid: el("ul", { className: "grid" }),
    more: button("plain more-tiles", "", showMore, { id: "effects-more" }),
    removed: el("div", { className: "removed", role: "status" }),
  };
  made.intro = el(
    "p",
    {},
    "Tap a heart, and Claude uses it where it fits. Thumb down, and it leaves it out. Tap a picture to see it bigger.",
  );
  $("effects").replaceChildren(
    el("h1", {}, "Effects"),
    made.intro,
    learnStyle(),
    offlineLine(() => search.focus({ preventScroll: true })),
    made.liked,
    made.filterRow,
    made.chips,
    made.found,
    made.none,
    made.grid,
    made.more,
    made.removed,
  );
  return made;
}

function drawChips() {
  const { kind, tags, transitionType } = filters;
  const isTransitions = kind === "transition";
  const ofAnyType = filtered(effects, isTransitions ? { ...filters, transitionType: "" } : filters).filter((effect) => effect.example);
  const words = isTransitions ? TRANSITION_WORDS : TAG_WORDS;
  const isChosen = (each) => (isTransitions ? each === transitionType : tags.includes(each));
  const has = (effect, each) => (isTransitions ? effect.transition_types : tagsOf(effect)).includes(each);
  const shown = Object.keys(words).filter((each) => isChosen(each) || ofAnyType.some((effect) => has(effect, each)));
  const toggle = (each) => {
    if (isTransitions) return change({ transitionType: isChosen(each) ? "" : each });
    change({ tags: isChosen(each) ? tags.filter((tag) => tag !== each) : [...tags, each] });
  };
  parts.chips.ariaLabel = isTransitions ? "Find by how it changes" : "Find by what it’s like";
  for (const each of parts.kinds.children) each.ariaPressed = String(each.id === `kind-${kind}`);
  draw(parts.chips, [isTransitions, shown, tags, transitionType], () =>
    shown.map((each) =>
      button("chip", words[each], () => toggle(each), { id: `chip-${each}`, ariaPressed: String(isChosen(each)) }),
    ),
  );
}

function tileFor(effect) {
  if (!tiles.has(effect.name)) tiles.set(effect.name, tileOf(effect, { open, tap }));
  return tiles.get(effect.name);
}

function drawTiles(rows) {
  const matching = filtered(effects, filters).filter((effect) => effect.example);
  const shown = matching.slice(0, tilesShown);
  const left = matching.length - shown.length;
  const changed = draw(parts.grid, shown.map((effect) => effect.name), () => shown.map((effect) => tileFor(effect).tile));
  for (const effect of shown) markTile(tileFor(effect), rows.get(keyOf(effect.name)));
  if (changed) playInTurn();
  parts.none.hidden = matching.length > 0;
  parts.more.hidden = !left;
  parts.more.textContent = `Show ${Math.min(left, TILES_AT_A_TIME)} more`;
  const found = `${matching.length} found`;
  if (parts.found.textContent !== found) parts.found.textContent = found;
}

const OWN = ["own", "Your own"];
const SECTIONS = [...KINDS.filter(([kind]) => kind !== "all"), OWN];
const isWanted = ({ choice, only_rules_out }) => choice !== "disliked" && !only_rules_out;
const likedId = (name) => `liked-${idOf(name)}`;
const crossId = (name) => `cross-${idOf(name)}`;

function drawLiked(rows) {
  const wanted = rows.filter(isWanted);
  if (!wanted.length) isEditing = false;
  const held = parts.liked.contains(document.activeElement);
  parts.liked.hidden = !wanted.length;
  parts.intro.hidden = wanted.length > 0;
  const changed = draw(parts.liked, [wanted, isEditing], () => (wanted.length ? likedParts(wanted) : []));
  if (changed && held && !parts.liked.contains(document.activeElement)) focusLiked();
}

const focusLiked = () => (parts.liked.hidden ? parts.search : $("liked-heading")).focus({ preventScroll: true });

function likedParts(wanted) {
  const edit = () => {
    isEditing = !isEditing;
    hideNotices();
    show();
  };
  const head = el(
    "div",
    { className: "liked-top" },
    el("h2", { id: "liked-heading", tabIndex: -1 }, "Liked"),
    button("chip", isEditing ? "Done" : "Edit", edit, {
      id: "liked-edit",
      ariaLabel: isEditing ? "Done editing liked effects" : "Edit liked effects",
    }),
  );
  const sections = SECTIONS.map(([kind, title]) => {
    const rows = wanted.filter((row) => (listed(row.effect)?.kind ?? OWN[0]) === kind);
    if (!rows.length) return null;
    return el(
      "div",
      { className: "liked-section" },
      el("h3", { id: `liked-kind-${kind}` }, title),
      el("ul", { ariaLabel: title }, ...rows.map(likedTile)),
    );
  }).filter(Boolean);
  return [head, el("div", { className: isEditing ? "liked-row is-editing" : "liked-row" }, ...sections)];
}

function likedTile(row) {
  const { effect, condition, video_types, guide } = row;
  const found = listed(effect);
  const name = capitalised(effect);
  const content = found?.example
    ? [pictureOf(found.example, { isStill: true }), el("b", {}, name)]
    : [el("b", {}, name), guide && el("span", { className: "about" }, capitalised(guide.replace(/^\s*the idea:\s*/i, ""))), el("span", { className: "soft" }, "No example yet")];
  return el(
    "li",
    { className: !found?.example ? "text-card" : [found.kind === "text" && "has-words", condition && "has-note"].filter(Boolean).join(" ") },
    el(
      "button",
      { type: "button", className: "liked-open", id: likedId(effect), onclick: () => open(effect) },
      ...content.filter(Boolean),
      condition && el("span", { className: "soft" }, condition),
      video_types.length && el("span", { className: "soft" }, videoTypesLine(video_types, row.choice)),
    ),
    isEditing && button("cross", "×", ({ target }) => cross(row, target), { id: crossId(effect), ariaLabel: `Remove ${name}` }),
  );
}

function focusBeside(cross) {
  const crosses = [...parts.liked.querySelectorAll(".cross")];
  const at = crosses.indexOf(cross);
  const near = [crosses[at + 1], crosses[at - 1]].filter(Boolean).map((each) => each.id);
  return () => {
    const beside = $(near.find((id) => $(id)));
    if (beside) beside.focus({ preventScroll: true });
    else focusLiked();
  };
}

async function cross(row, pressed) {
  hideNotices();
  const moveFocus = focusBeside(pressed);
  if (row.holds_more || row.is_own) return askToForget(row, moveFocus);
  const mine = (crossed = row.effect);
  const saved = save(row.effect, "none");
  moveFocus();
  if (!(await saved) || crossed !== mine) return;
  removed = mine;
  drawRemoved();
}

function drawRemoved() {
  const effect = removed;
  const undo = () => {
    removed = null;
    drawRemoved();
    save(effect, "liked");
    focusLiked();
  };
  parts.removed.replaceChildren(
    ...(effect ? [el("span", {}, `Removed ${effect}.`), button("plain", "Undo", undo, { id: "effects-undo" })] : []),
  );
}

function askToForget(row, moveFocus) {
  const { effect } = row;
  const remove = async () => {
    if (!(await ask("/api/effects/forget", { effect }))) return;
    closeSheet();
    await read();
    moveFocus();
  };
  openSheet(`forget:${effect}`, "Remove this?", effect, () => [
    el("p", {}, `Claude will forget your answer about ${effect}. ${alsoForgotten(row)}`),
    el("div", { className: "row" }, button("go", "Remove", remove), button("plain", "Keep it", closeSheet)),
  ]);
}
