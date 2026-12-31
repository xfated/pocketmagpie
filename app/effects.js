import { $, ask, button, draw, el, say } from "./common.js";
import { offlineLine } from "./effect-examples.js";
import { filtered, KINDS, SUBJECTS, TAG_WORDS, tagsOf, TRANSITION_WORDS } from "./effect-search.js";
import { openEffect } from "./effect-sheet.js";
import { idOf, markTile, pictureOf, playInTurn, tileOf } from "./effect-tiles.js";
import { closeSheet, openSheet } from "./sheet.js";

const TILES_AT_A_TIME = 36;
const EVERYTHING = { search: "", kind: "all", tags: [], subject: "", transitionType: "" };

let effects = null;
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

const keyOf = (name) => name.toLowerCase();
const listed = (name) => effects.find((effect) => keyOf(effect.name) === keyOf(name));

export async function refresh() {
  if (!effects) {
    const found = await ask("/api/effects/list");
    if (!found) return false;
    if (!effects) {
      effects = found.effects;
      parts = build();
    }
  }
  return read();
}

async function read() {
  const mine = ++reads;
  const found = await ask("/api/effects");
  if (!found) return false;
  if (mine < applied) return true;
  applied = mine;
  answers = found.answers;
  for (const [key, sent] of sending) if (mine > sent.savedBefore) sending.delete(key);
  show();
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

function show() {
  const rows = withSent();
  drawLiked([...rows.values()]);
  drawChips();
  drawTiles(rows);
}

function hideNotices() {
  offered = null;
  removed = null;
  offer.remove();
  drawRemoved();
}

async function save(effect, choice) {
  const key = keyOf(effect);
  const sent = { effect, choice, savedBefore: Infinity };
  sending.set(key, sent);
  show();
  say("");
  saving = saving.then(() => ask("/api/effects/tap", { effect, choice }));
  const result = await saving;
  if (!result?.saved) {
    if (sending.get(key) === sent) sending.delete(key);
    show();
    return result ? open(effect) : undefined;
  }
  sent.savedBefore = reads;
  await read();
  return true;
}

async function tap(name, choice) {
  hideNotices();
  const answer = withSent().get(keyOf(name));
  if (answer?.holds_more) return open(name);
  const heart = choice === "liked";
  const isPressed = heart ? !answer?.only_rules_out && ["liked", "sometimes"].includes(answer?.choice) : answer?.choice === "disliked";
  const given = isPressed ? "none" : choice;
  const mine = given === "none" ? null : { name };
  offered = mine;
  if ((await save(name, given)) && mine && offered === mine) {
    drawOffer(name, heart ? `You love ${name}.` : `You don’t want ${name}.`, `${heart ? "heart" : "thumb"}-${idOf(name)}`);
  }
}

function drawOffer(name, words, pressed) {
  const sayMore = () => {
    $(pressed).focus({ preventScroll: true });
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
  $("effects").replaceChildren(
    el("h1", {}, "Effects"),
    el("p", {}, "Tap a heart, and Claude uses it in your videos. Thumb down, and it never will. Tap a picture to see it bigger."),
    offlineLine(),
    made.liked,
    search,
    el("div", { className: "row kind-and-subject" }, kinds, el("label", { className: "subject" }, "Good for", subject)),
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
const SECTIONS = [["transition", "Transitions"], ["effect", "Effects"], ["look", "Looks"], ["text", "Text"], OWN];
const isWanted = ({ choice, only_rules_out }) => choice !== "disliked" && !only_rules_out;
const capitalised = (words) => words.charAt(0).toUpperCase() + words.slice(1);
const likedId = (name) => `liked-${idOf(name)}`;
const crossId = (name) => `cross-${idOf(name)}`;

function drawLiked(rows) {
  const wanted = rows.filter(isWanted);
  if (!wanted.length) isEditing = false;
  const held = parts.liked.contains(document.activeElement);
  const changed = draw(parts.liked, [wanted, isEditing], () => likedParts(wanted));
  if (changed && held && !parts.liked.contains(document.activeElement)) $("liked-heading").focus({ preventScroll: true });
}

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
    wanted.length > 0 &&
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
  const empty = el("p", { className: "soft" }, "Nothing here yet. Tap a heart below.");
  return [head, el("div", { className: isEditing ? "liked-row is-editing" : "liked-row" }, ...(wanted.length ? sections : [empty]))];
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
    { className: found?.example ? "" : "text-card" },
    el(
      "button",
      { type: "button", className: "liked-open", id: likedId(effect), onclick: () => open(effect) },
      ...content.filter(Boolean),
      condition && el("span", { className: "soft" }, condition),
      video_types.length && el("span", { className: "soft" }, `Only in ${video_types.join(", ")} videos`),
    ),
    isEditing && button("cross", "×", ({ target }) => cross(row, target), { id: crossId(effect), ariaLabel: `Remove ${name}` }),
  );
}

function focusBeside(cross) {
  const crosses = [...parts.liked.querySelectorAll(".cross")];
  const at = crosses.indexOf(cross);
  const near = [crosses[at + 1], crosses[at - 1]].filter(Boolean).map((each) => each.id);
  return () => ($(near.find((id) => $(id))) ?? $("liked-heading")).focus({ preventScroll: true });
}

function cross(row, pressed) {
  hideNotices();
  const moveFocus = focusBeside(pressed);
  if (row.holds_more) return askToForget(row, moveFocus);
  removed = row.effect;
  drawRemoved();
  save(row.effect, "none");
  moveFocus();
}

function drawRemoved() {
  if (!parts) return;
  const effect = removed;
  const undo = () => {
    removed = null;
    drawRemoved();
    $("liked-heading").focus({ preventScroll: true });
    save(effect, "liked");
  };
  parts.removed.replaceChildren(
    ...(effect ? [el("span", {}, `Removed ${effect}.`), button("plain", "Undo", undo, { id: "effects-undo" })] : []),
  );
}

function askToForget({ effect, condition, video_types, guide }, moveFocus) {
  const lost = [condition && "words", video_types.length && "kinds of video", guide && "how it’s made"].filter(Boolean);
  const isOne = lost.length === 1 && lost[0] === "how it’s made";
  const said = new Intl.ListFormat("en-GB", { type: "conjunction" }).format(lost);
  const remove = async () => {
    if (!(await ask("/api/effects/forget", { effect }))) return;
    closeSheet();
    await read();
    moveFocus();
  };
  openSheet(`forget:${effect}`, "Remove this?", effect, () => [
    el("p", {}, `Claude will forget your answer about ${effect}. Its ${said} ${isOne ? "goes" : "go"} too.`),
    el("div", { className: "row" }, button("go", "Remove", remove), button("plain", "Keep it", closeSheet)),
  ]);
}
