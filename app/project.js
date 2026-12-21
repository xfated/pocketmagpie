import { $, ask, day, draw, el, named, seconds, time, who } from "./common.js";
import { play } from "./reel.js";

const SECTIONS = [
  ["brief", "Brief"],
  ["song", "Song"],
  ["clips", "Clips"],
  ["references", "References"],
  ["pitches", "Pitches"],
  ["videos", "Videos"],
  ["sheets", "Sheets"],
];
const SHEET_GROUPS = {
  contact: "Contact sheets",
  scenes: "Scenes",
  reference: "References",
  comment: "Comments",
  grade: "Grade",
  storyboard: "Storyboards",
  frames: "Frames",
};
const BRIEF_FIELDS = {
  occasion: "Occasion",
  audience: "Audience",
  people: "People",
  good_moments: "Good moments",
  mood: "Mood",
  length: "Length",
  formats: "Formats",
  song: "Song",
  avoid: "Avoid",
  reference: "Reference",
  from_reference: "From the reference",
};
const EMPTY = {
  brief: "Not set yet. Claude saves it with pmag brief set.",
  song: "No song yet. Claude adds one with pmag song <file>.",
  clips: "No clips yet. Choose a folder with videos and run pmag scan.",
  references: "No reference videos. Claude adds one with pmag reference add <file>.",
  pitches: "No pitches yet. Ask Claude for ideas in the chat.",
  videos: "Nothing is rendered yet. Claude makes a draft with pmag render --draft.",
  sheets: "No sheets yet. Claude makes them when it looks at the footage.",
};

let clipFilter = "all";
let sheetFilter = "all";
let shown = null;
const players = new Map();

export async function refresh() {
  const found = await ask("/api/project");
  if (!found) return false;
  shown = found;
  const place = $("project");
  if (!place.firstChild) place.append(contents(), ...SECTIONS.map(([name]) => frame(name)));
  render();
  return true;
}

function render() {
  draw($("contents"), SECTIONS.map(([name]) => total(shown[name])), () => chips(shown));
  for (const [name, title] of SECTIONS) {
    draw($(`section-${name}`), [shape(name, shown[name]), filterOf(name)], () =>
      section(name, title, shown[name]),
    );
  }
  drawFacts(shown);
}

const filterOf = (name) => ({ clips: clipFilter, sheets: sheetFilter })[name];

// A redraw that removed the player would stop the song, so players keep to what is listed.
const shape = (name, part) => {
  if (part?.error) return part.error;
  if (name === "song") return part?.version ?? false;
  if (name === "references") return part.map(({ name }) => name);
  return part;
};

function drawFacts({ song, references }) {
  if (song && !song.error) draw($("song-facts"), song, () => [songFacts(song)]);
  if (!Array.isArray(references)) return;
  for (const reference of references) {
    draw($(`reference-${reference.name}`), reference, () => [referenceFacts(reference)]);
  }
}

const contents = () => el("nav", { id: "contents", className: "chips", ariaLabel: "Project contents" });
const frame = (name) => el("section", { id: `section-${name}`, className: "card inventory" });

const quiet = (text) => el("p", { className: "quiet" }, text);

const total = (part) => (Array.isArray(part) ? part.length : null);

function chips(found) {
  return SECTIONS.map(([name, title]) => {
    const number = total(found[name]);
    const go = () => $(`section-${name}`).scrollIntoView({ behavior: "smooth", block: "start" });
    return el("button", { className: "chip", onclick: go }, number === null ? title : `${title} ${number}`);
  });
}

const chip = (text, active, onclick) =>
  el("button", { className: active ? "chip active" : "chip", ariaPressed: String(active), onclick }, text);

function section(name, title, part) {
  const head = el("div", { className: "heading" }, el("h2", {}, title));
  if (part?.error) return [head, el("p", { className: "failed" }, part.error)];
  const empty = Array.isArray(part) ? part.length === 0 : !part;
  if (empty) return [head, quiet(EMPTY[name])];
  return [head, ...BODIES[name](part)];
}

const clock = (length) => {
  const whole = Math.round(length);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
};
const when = (at) => `${day(at.slice(0, 10))}, ${time(at)}`;

function facts(pairs) {
  const known = pairs.filter(([, value]) => value);
  if (!known.length) return null;
  return el("dl", {}, ...known.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]));
}

const filters = (choices, current, pick) =>
  el("div", { className: "tools" }, ...Object.entries(choices).map(([name, text]) => chip(text, name === current, () => pick(name))));

const briefBody = (brief) => [
  facts(Object.entries(BRIEF_FIELDS).map(([field, title]) => [title, [brief[field]].flat().join(", ")])),
];

function player(tag, src, props = {}) {
  if (!players.has(src)) players.set(src, el(tag, { controls: true, preload: "none", src, ...props }));
  return players.get(src);
}

const songBody = (song) => [player("audio", `/song?v=${song.version}`), el("div", { id: "song-facts" })];

const songFacts = (song) =>
  facts([
    ["File", song.kept],
    ["Taken from", song.from_reference],
    ["Tempo", song.tempo && `${song.tempo} beats a minute`],
    ["Length", song.length && clock(song.length)],
    ["Bars", song.bars && `${song.bars}`],
  ]) ?? quiet("Not analysed yet.");

const hasNotes = (clip) => Boolean(clip.note) || clip.watched.length > 0;

function watchState(clip) {
  if (clip.left_out) return "Left out";
  if (clip.watch_failed) return "Watch failed";
  return clip.watched.length ? null : "Not watched yet";
}

function clipsBody(clips) {
  const choices = { all: "All", noted: "With notes", bare: "Without notes" };
  const kept = clips.filter((clip) => clipFilter === "all" || hasNotes(clip) === (clipFilter === "noted"));
  return [
    filters(choices, clipFilter, (name) => {
      clipFilter = name;
      render();
    }),
    kept.length
      ? el("ul", { className: "tiles" }, ...kept.map((clip) => el("li", {}, clipTile(clip))))
      : quiet("No clips here."),
  ];
}

function clipTile(clip) {
  const tags = [
    clip.proxy && "Copy ready",
    clip.note && "Note",
    clip.watched.length > 0 && `Watched ${clip.watched.length}`,
    watchState(clip),
    clip.moments.length > 0 && `Moments ${clip.moments.length}`,
  ];
  return el(
    "button",
    { className: "tile", onclick: () => openClip(clip), ariaLabel: `Open ${clip.clip}` },
    thumbnail(`/thumbnail/${clip.id}`),
    el("b", {}, clip.clip ?? clip.id),
    el("span", { className: "quiet" }, clip.length ? seconds(clip.length) : ""),
    el("span", { className: "tags" }, ...tags.filter(Boolean).map((text) => el("span", { className: "tag" }, text))),
  );
}

function thumbnail(src) {
  const made = el("img", { className: "thumb", src, loading: "lazy", alt: "" });
  made.onerror = () => made.classList.add("missing");
  return made;
}

const referencesBody = (references) => [
  el(
    "ul",
    { className: "references" },
    ...references.map(({ name }) =>
      el(
        "li",
        {},
        player("video", `/reference/${encodeURIComponent(name)}`),
        el("div", { id: `reference-${name}` }),
      ),
    ),
  ),
];

const referenceFacts = (reference) =>
  el(
    "div",
    {},
    el("b", {}, reference.name),
    quiet(`${seconds(reference.length)} · ${reference.width} × ${reference.height}`),
    reference.sheet && el("button", { className: "link", onclick: () => openSheet(reference.sheet) }, "Look at its sheet"),
  );

function pitchesBody(pitches) {
  const rows = pitches.map((pitch) =>
    el(
      "li",
      {},
      el("b", {}, `Pitch ${pitch.id}: ${pitch.title}`),
      el("span", { className: pitch.state === "chosen" ? "who final" : "who" }, named(pitch.state)),
      el("span", { className: "quiet" }, `${pitch.length} s · ${pitch.formats.map(named).join(", ")}`),
    ),
  );
  return [el("ul", { className: "rows" }, ...rows), link("#pitches", "Open the pitches")];
}

function videosBody(videos) {
  const rows = videos.map((video) =>
    el(
      "li",
      {},
      el("span", { className: video.final ? "who final" : "who" }, video.final ? "Final" : "Draft"),
      el("b", {}, named(video.format)),
      el("span", { className: "quiet" }, `revision ${video.revision}, ${when(video.at)}`),
      video.current && el("span", { className: "quiet" }, "current cut"),
      el(
        "button",
        { onclick: () => play(`/made/${encodeURIComponent(video.name)}`), ariaLabel: `Play ${video.name}` },
        "Play",
      ),
    ),
  );
  return [
    el("ul", { className: "rows" }, ...rows),
    el("div", { className: "tools" }, link("#review", "Review the draft"), link("#exports", "Open the exports")),
  ];
}

const link = (hash, text) => el("a", { href: hash }, text);

function sheetsBody(sheets) {
  const present = Object.fromEntries(
    Object.entries(SHEET_GROUPS).filter(([group]) => sheets.some((sheet) => sheet.group === group)),
  );
  if (!(sheetFilter in present)) sheetFilter = "all";
  const kept = sheets.filter((sheet) => sheetFilter === "all" || sheet.group === sheetFilter);
  return [
    filters({ all: "All", ...present }, sheetFilter, (name) => {
      sheetFilter = name;
      render();
    }),
    el("ul", { className: "tiles" }, ...kept.map((sheet) => el("li", {}, sheetTile(sheet.name)))),
  ];
}

const sheetUrl = (name) => `/sheet/${encodeURIComponent(name)}`;

const sheetTile = (name) =>
  el(
    "button",
    { className: "tile", onclick: () => openSheet(name), ariaLabel: `Open ${name}` },
    thumbnail(sheetUrl(name)),
    el("span", { className: "quiet" }, name.replace(/[.]jpg$/, "")),
  );

const openSheet = (name) =>
  inspect(el("h2", {}, name), [el("img", { className: "large", src: sheetUrl(name), alt: name })]);

const BODIES = {
  brief: briefBody,
  song: songBody,
  clips: clipsBody,
  references: referencesBody,
  pitches: pitchesBody,
  videos: videosBody,
  sheets: sheetsBody,
};

function inspect(title, children) {
  const dialog = $("inspect");
  dialog.replaceChildren(
    el("div", { className: "heading" }, title, el("form", { method: "dialog" }, el("button", {}, "Close"))),
    ...children,
  );
  dialog.showModal();
}

function closeInspect() {
  for (const video of $("inspect").querySelectorAll("video")) video.pause();
  $("inspect").replaceChildren();
}

function openClip(clip) {
  const picture = clip.proxy
    ? el("video", { controls: true, preload: "metadata", playsInline: true, src: `/video/${clip.id}` })
    : thumbnail(`/thumbnail/${clip.id}`);
  picture.className = "clip-picture";
  inspect(el("h2", {}, clip.clip ?? clip.id), [
    picture,
    el("h3", {}, "Note"),
    clip.note
      ? el("div", {}, el("p", {}, clip.note.text), el("p", { className: "byline quiet" }, who(clip.note.actor), when(clip.note.at)))
      : quiet("No note yet. Claude saves one with pmag notes."),
    el("h3", {}, "What the video model saw"),
    ...(clip.left_out ? [quiet("This clip is left out, so the video model doesn't watch it.")] : []),
    ...(clip.watch_failed ? [quiet(`The video model couldn't watch all of it: ${clip.watch_failed}`)] : []),
    ...(clip.watched.length || clip.left_out ? clip.watched.map(watchedPart) : [quiet("Nothing yet. Claude asks for it with pmag watch.")]),
    el("h3", {}, "Moments"),
    clip.moments.length ? el("ul", { className: "rows" }, ...clip.moments.map(moment)) : quiet("No moments saved."),
    clip.scenes && el("h3", {}, "Scenes"),
    clip.scenes &&
      el(
        "button",
        { className: "scenes", onclick: () => openSheet(clip.scenes), ariaLabel: "Open the scenes large" },
        el("img", { src: sheetUrl(clip.scenes), loading: "lazy", alt: "Scenes of the clip" }),
      ),
  ]);
}

function watchedPart({ start, end, notes }) {
  const events = notes.events
    .map(({ start, end, what, sure }) => `${seconds(start)} to ${seconds(end)} ${what}${sure ? "" : " (unsure)"}`)
    .join("; ");
  return el(
    "div",
    { className: "part" },
    quiet(`${seconds(start)} to ${seconds(end)}`),
    facts([
      ["Action", notes.action_arc],
      ["Camera", notes.camera],
      ["Mood", notes.mood],
      ["Events", events],
      ["Awkward", notes.awkward.map(({ at, why }) => `${seconds(at)} ${why}`).join("; ")],
    ]),
  );
}

function moment({ start, end, tags, people, text }) {
  return el(
    "li",
    {},
    el("span", { className: "quiet" }, `${seconds(start)} to ${seconds(end)}`),
    el("span", { className: "tags" }, ...[...tags, ...people].map((tag) => el("span", { className: "tag" }, tag))),
    el("span", {}, text),
  );
}

$("inspect").addEventListener("close", closeInspect);
