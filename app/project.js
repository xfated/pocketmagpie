import { $, ask, count, day, draw, el, named, time, who } from "./common.js";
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

let filter = "all";
let shown = null;

export async function refresh() {
  const found = await ask("/api/project");
  if (!found) return false;
  shown = found;
  const place = $("project");
  if (!place.firstChild) place.append(contents(), ...SECTIONS.map(([name]) => frame(name)));
  draw($("contents"), SECTIONS.map(([name]) => total(name, found[name])), () => chips(found));
  for (const [name, title] of SECTIONS) {
    draw($(`section-${name}`), [found[name], name === "clips" ? filter : null], () =>
      section(name, title, found[name]),
    );
  }
  return true;
}

const contents = () => el("nav", { id: "contents", className: "chips", ariaLabel: "Project contents" });
const frame = (name) => el("section", { id: `section-${name}`, className: "card inventory" });

const total = (name, part) => {
  if (!part || part.error) return null;
  if (name === "pitches") return part.items.length;
  return Array.isArray(part) ? part.length : part ? 1 : 0;
};

const COUNTED = ["clips", "references", "pitches", "videos", "sheets"];

function chips(found) {
  return SECTIONS.map(([name, title]) => {
    const number = total(name, found[name]);
    const go = () => $(`section-${name}`).scrollIntoView({ behavior: "smooth", block: "start" });
    const small = COUNTED.includes(name) && number !== null ? ` ${number}` : "";
    return el("button", { className: "chip", onclick: go }, title, el("span", { className: "quiet" }, small));
  });
}

function section(name, title, part) {
  const number = total(name, part);
  const head = el(
    "div",
    { className: "heading" },
    el("h2", {}, title),
    el("span", { className: "quiet" }, labelOf(name, number)),
  );
  if (part?.error) return [head, el("p", { className: "failed" }, part.error)];
  if (!number) return [head, el("p", { className: "quiet" }, EMPTY[name])];
  return [head, ...BODIES[name](part)];
}

const labelOf = (name, number) => {
  if (number === null) return "";
  if (name === "brief" || name === "song") return number ? "" : "none";
  const nouns = { clips: "clip", references: "reference", pitches: "pitch", videos: "video", sheets: "sheet" };
  return name === "pitches" ? `${number} ${number === 1 ? "pitch" : "pitches"}` : count(number, nouns[name]);
};

const seconds = (number) => `${number.toFixed(1)} s`;
const clock = (number) => `${Math.floor(number / 60)}:${String(Math.round(number % 60)).padStart(2, "0")}`;
const when = (at) => `${day(at.slice(0, 10))}, ${time(at)}`;

function briefBody(brief) {
  const rows = Object.entries(BRIEF_FIELDS).flatMap(([field, title]) => {
    const value = Array.isArray(brief[field]) ? brief[field].join(", ") : brief[field];
    return value ? [el("dt", {}, title), el("dd", {}, value)] : [];
  });
  return [el("dl", {}, ...rows)];
}

function songBody(song) {
  const facts = [
    song.kept && ["File", song.kept],
    song.from_reference && ["Taken from", song.from_reference],
    song.tempo && ["Tempo", `${song.tempo} beats a minute`],
    song.length && ["Length", clock(song.length)],
    song.bars && ["Bars", `${song.bars}`],
  ].filter(Boolean);
  const rows = facts.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]);
  return [
    el("audio", { controls: true, preload: "none", src: "/song" }),
    rows.length ? el("dl", {}, ...rows) : el("p", { className: "quiet" }, "Not analysed yet."),
  ];
}

const hasNotes = (clip) => Boolean(clip.note) || clip.watched.length > 0;

function clipsBody(clips) {
  const choices = { all: "All", noted: "With notes", bare: "Without notes" };
  const tabs = Object.entries(choices).map(([name, text]) =>
    el(
      "button",
      {
        className: name === filter ? "chip active" : "chip",
        ariaPressed: String(name === filter),
        onclick: () => {
          filter = name;
          draw($("section-clips"), [shown.clips, filter], () => section("clips", "Clips", shown.clips));
        },
      },
      text,
    ),
  );
  const kept = clips.filter((clip) => filter === "all" || hasNotes(clip) === (filter === "noted"));
  return [
    el("div", { className: "tools" }, ...tabs),
    kept.length
      ? el("ul", { className: "clips" }, ...kept.map((clip) => el("li", {}, clipButton(clip))))
      : el("p", { className: "quiet" }, "No clips here."),
  ];
}

function clipButton(clip) {
  const marks = [
    clip.proxy && mark("Copy ready"),
    clip.note && mark("Note"),
    clip.watched.length > 0 && mark(`Watched ${clip.watched.length}`),
    clip.moments.length > 0 && mark(`Moments ${clip.moments.length}`),
  ];
  return el(
    "button",
    { className: "clip", onclick: () => openClip(clip), ariaLabel: `Open ${clip.clip}` },
    thumbnail(clip.id),
    el("b", {}, clip.clip ?? clip.id),
    el("span", { className: "quiet" }, clip.length ? seconds(clip.length) : ""),
    el("span", { className: "marks" }, ...marks),
  );
}

const mark = (text) => el("span", { className: "mark" }, text);

function thumbnail(id) {
  const made = el("img", { src: `/thumbnail/${id}`, loading: "lazy", alt: "" });
  made.onerror = () => made.classList.add("missing");
  return made;
}

function referencesBody(references) {
  return [
    el(
      "ul",
      { className: "references" },
      ...references.map((reference) =>
        el(
          "li",
          {},
          el("video", { controls: true, preload: "none", src: `/reference/${encodeURIComponent(reference.name)}` }),
          el(
            "div",
            {},
            el("b", {}, reference.name),
            el("p", { className: "quiet" }, `${seconds(reference.length)} · ${reference.width} × ${reference.height}`),
            reference.sheet && sheetButton({ name: reference.sheet }, "Look at its sheet"),
          ),
        ),
      ),
    ),
  ];
}

const STATE_NAMES = { open: "Open", chosen: "Chosen", sent_back: "Sent back" };

function pitchesBody({ items }) {
  const rows = items.map((pitch) =>
    el(
      "li",
      {},
      el("b", {}, `Pitch ${pitch.id}: ${pitch.title}`),
      el("span", { className: pitch.state === "chosen" ? "who final" : "who" }, STATE_NAMES[pitch.state]),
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
  return Object.entries(SHEET_GROUPS).flatMap(([group, title]) => {
    const found = sheets.filter((sheet) => sheet.group === group);
    if (!found.length) return [];
    return [
      el("h3", {}, title, el("span", { className: "quiet" }, ` ${found.length}`)),
      el("ul", { className: "sheets" }, ...found.map((sheet) => el("li", {}, sheetButton(sheet)))),
    ];
  });
}

const sheetUrl = (name) => `/sheet/${encodeURIComponent(name)}`;

function sheetButton(sheet, text) {
  const open = () => inspect(el("h2", {}, sheet.name), [el("img", { className: "large", src: sheetUrl(sheet.name), alt: sheet.name })]);
  if (text) return el("button", { className: "link", onclick: open }, text);
  return el(
    "button",
    { className: "sheet", onclick: open, ariaLabel: `Open ${sheet.name}` },
    el("img", { src: sheetUrl(sheet.name), loading: "lazy", alt: "" }),
    el("span", { className: "quiet" }, sheet.name.replace(/[.]jpg$/, "")),
  );
}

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
    el(
      "div",
      { className: "heading" },
      title,
      el("form", { method: "dialog" }, el("button", {}, "Close")),
    ),
    ...children,
  );
  dialog.showModal();
}

export function closeInspect() {
  const dialog = $("inspect");
  for (const video of dialog.querySelectorAll("video")) video.pause();
  dialog.replaceChildren();
}

function openClip(clip) {
  const picture = clip.proxy
    ? el("video", { controls: true, preload: "metadata", playsinline: true, src: `/video/${clip.id}` })
    : thumbnail(clip.id);
  picture.className = "clip-picture";
  inspect(el("h2", {}, clip.clip ?? clip.id), [
    picture,
    el("h3", {}, "Claude's note"),
    clip.note
      ? el("div", {}, el("p", {}, clip.note.text), el("p", { className: "quiet" }, who(clip.note.actor), ` ${when(clip.note.at)}`))
      : el("p", { className: "quiet" }, "No note yet. Claude saves one with pmag notes."),
    el("h3", {}, "What the video model saw"),
    ...(clip.watched.length
      ? clip.watched.map(watchedPart)
      : [el("p", { className: "quiet" }, "Nothing yet. Claude asks for it with pmag watch.")]),
    el("h3", {}, "Moments"),
    ...(clip.moments.length
      ? [el("ul", { className: "rows" }, ...clip.moments.map(moment))]
      : [el("p", { className: "quiet" }, "No moments saved.")]),
    clip.scenes && el("h3", {}, "Scenes"),
    clip.scenes && el("img", { className: "large", src: sheetUrl(clip.scenes), loading: "lazy", alt: "Scenes of the clip" }),
  ]);
}

function watchedPart({ start, end, notes }) {
  const best = notes.best_in !== null && notes.best_out !== null ? `${seconds(notes.best_in)} to ${seconds(notes.best_out)}` : null;
  const facts = [
    ["Action", notes.action_arc],
    ["Camera", notes.camera],
    ["Mood", notes.mood],
    ["Best part", best],
    ["Reveal", notes.reveal_at === null ? null : seconds(notes.reveal_at)],
    ["Awkward", notes.awkward.map(({ at, why }) => `${seconds(at)} ${why}`).join("; ")],
  ].filter(([, value]) => value);
  return el(
    "div",
    { className: "part" },
    el("p", { className: "quiet" }, `${seconds(start)} to ${seconds(end)}`),
    el("dl", {}, ...facts.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)])),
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
