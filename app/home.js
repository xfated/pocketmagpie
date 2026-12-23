import { $, ask, askAndWait, button, change, count, draw, el, icon, named, post, refreshNow, say, shownFolder } from "./common.js";
import { openSheet } from "./sheet.js";
import { lastWords, openTalk, talkIsWorking } from "./talk.js";

const SVG = "http://www.w3.org/2000/svg";
const SCENES_EVERY = 5;
const NARROW_PIXELS = 700;
const WORDS_SHOWN = 160;

let preparedFor = null;
let view = null;
let scenes = null;
let seen = "";
let turns = 0;
let stops = [];

export function prepareWhenNeeded({ folder, steps, project }) {
  const { clips, ours } = project;
  const missing = steps.scan.status === "missing" || clips.ready < clips.total;
  if (preparedFor === folder || !missing || ours || clips.working) return;
  preparedFor = folder;
  post("/api/prepare").then(refreshNow);
}

export async function refresh({ folder, recent }) {
  view ??= build();
  view.trips.hidden = !folder;
  if (!folder) {
    announce("Hello! Let's make a video of your trip.", "Pick the folder with your clips. Nothing in it is moved or changed.", [
      ["Choose a folder", choose],
    ], null, recent);
    placeStops([]);
    return true;
  }
  const status = await ask("/api/status");
  if (!status) return false;
  const stamp = JSON.stringify([status.project.videos, status.project.clips, status.steps]);
  if (!scenes || stamp !== seen || turns++ % SCENES_EVERY === 0) {
    const found = await ask("/api/scenes");
    if (!found) return false;
    scenes = found;
    seen = stamp;
  }
  const pitches = await ask("/api/pitches");
  if (!pitches) return false;
  const videos = [...status.project.videos].sort((one, two) => two.at.localeCompare(one.at));
  const drafts = videos.filter((video) => !video.final);
  const finals = videos.filter((video) => video.final);
  const now = happening(status, pitches.pitches, videos);
  announce(now.title, now.text, now.buttons, now.progress);
  placeStops(stopsFor(drafts[0], finals[0]));
  return true;
}

const draftNumber = () => scenes.next_draft - 1;

function changesSince() {
  const { added, taken_out: out, open_notes: notes, waiting } = scenes;
  if (waiting) return `Claude changed ${count(waiting, "tick")}. Have a look in Scenes.`;
  const picks = [added && `${added} added`, out && `${out} taken out`, notes && count(notes, "note")].filter(Boolean);
  if (picks.length) return `${picks.join(", ")} since then.`;
  return "Have a look, then tell Claude what to change.";
}

function happening(status, pitches, videos) {
  const { clips, ours } = status.project;
  const toScenes = ["See your scenes", () => (location.hash = "#scenes")];
  if (status.steps.scan.status === "missing" || clips.working || (ours && clips.ready < clips.total)) {
    return {
      title: "Getting your clips ready",
      text: clips.total ? `${clips.ready} of ${clips.total} ready. It carries on if you look around.` : "Looking through your folder.",
      progress: clips.total ? [clips.ready, clips.total] : [],
      buttons: clips.total ? [toScenes, ...(ours ? [["Stop", () => change("/api/stop"), "link"]] : [])] : [],
    };
  }
  if (talkIsWorking() || status.claude) {
    const words = talkIsWorking() ? lastWords() : null;
    return {
      title: "Claude is working",
      text: words ? shortened(words) : "You can keep looking around.",
      buttons: talkIsWorking() ? [["See what Claude says", () => openTalk()]] : [toScenes],
    };
  }
  if (!clips.total) {
    return {
      title: "No clips here yet",
      text: "Put your videos and photos in this folder, then look again.",
      buttons: [
        ["Open the folder", () => change("/api/clips/show")],
        ["Look for new clips", () => change("/api/prepare"), "link"],
      ],
    };
  }
  if (clips.ready < clips.total) {
    return {
      title: "Some clips aren't ready",
      text: `${clips.ready} of ${clips.total} are ready.`,
      buttons: [["Get the rest ready", () => change("/api/prepare")], [...toScenes, "link"]],
    };
  }
  const open = pitches.filter((pitch) => pitch.state === "open");
  const newest = videos[0];
  if (open.length && (!newest || open.some((pitch) => Date.parse(pitch.at) > Date.parse(newest.at)))) {
    return {
      title: `Claude has ${count(open.length, "idea")} for you`,
      text: "Pick the one you like, or say what would make it better.",
      buttons: [["See the ideas", () => (location.hash = "#ideas")]],
    };
  }
  if (newest?.final) {
    return {
      title: "Your video is saved",
      text: "It's on the shelf with your finished videos.",
      buttons: [["Watch it", () => (location.hash = "#finished")]],
    };
  }
  if (newest) {
    return {
      title: `Draft ${draftNumber()} is ready to watch`,
      text: changesSince(),
      buttons: [["Watch it", () => (location.hash = "#watch")]],
    };
  }
  return {
    title: "Your clips are ready",
    text: "Tick the ones you like, then Claude makes the first draft.",
    buttons: [toScenes],
  };
}

const shortened = (text) => (text.length > WORDS_SHOWN ? `${text.slice(0, WORDS_SHOWN).trim()}…` : text);

function build() {
  const hello = el("div", { className: "hello" });
  const planet = el("div", { className: "planet" });
  const trips = button("plain trips", "Your trips", showTrips);
  $("home").replaceChildren(hello, planet, trips);
  new ResizeObserver(drawPlanet).observe(planet);
  return { hello, planet, trips };
}

function announce(title, text, buttons, progress, recent = []) {
  const others = recent.filter((path) => path !== shownFolder());
  const key = [title, text, buttons.map(([label]) => label), progress, others];
  draw(view.hello, key, () => [
    el("h1", {}, title),
    el("p", {}, text),
    progress?.length && el("progress", { value: progress[0], max: progress[1], ariaLabel: "Clips ready" }),
    el(
      "div",
      { className: "row" },
      ...buttons.map(([label, onclick, kind = "go"]) => button(kind, label, onclick, { id: `home-${label}` })),
    ),
    others.length && el("div", { className: "row" }, ...others.map(tripButton)),
  ]);
}

const folderName = (path) => path.split("/").at(-1) || path;

const tripButton = (path) =>
  button("chip", folderName(path), () => change("/api/folder/open", { path }), { id: `trip-${path}`, title: path });

async function choose() {
  say("Choose a folder in the window on your Mac.");
  if (await askAndWait("/api/folder/choose", {})) {
    say("");
    refreshNow();
  }
}

const goodStills = () => {
  const usable = scenes.scenes.filter((scene) => scene.proxy);
  const best = [...usable].sort((one, two) => two.good - one.good || two.ticked - one.ticked);
  return best.map((scene) => {
    const moment = scene.moments[0];
    const [start, end] = scene.part ?? (moment ? [moment.start, moment.end] : [0, scene.length ?? 0]);
    return `/still/${scene.id}?at=${((start + end) / 2).toFixed(1)}`;
  });
};

function stopsFor(draft, final) {
  const [first, second = first] = goodStills();
  const poster = (video) => video && `/poster/${encodeURIComponent(video.name)}`;
  const watch = draft ? `Draft ${draftNumber()}` : "Watch";
  return [
    ["#scenes", "Scenes", first],
    ["#watch", watch, poster(draft)],
    ["#finished", "Finished", poster(final)],
    ["#style", "My style", second],
  ];
}

function placeStops(wanted) {
  const key = JSON.stringify(wanted);
  if (view.planet.drawn === key) return;
  view.planet.drawn = key;
  stops = wanted;
  drawPlanet();
}

const shape = (tag, attributes) => {
  const made = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) made.setAttribute(name, value);
  return made;
};

function drawPlanet() {
  const box = view.planet;
  const width = box.clientWidth;
  const height = box.clientHeight;
  if (!width) return;
  const small = width < NARROW_PIXELS;
  const radius = Math.max(width * 0.8, 420);
  const middle = width / 2;
  const centre = Math.max(small ? 96 : 120, height * (small ? 0.32 : 0.2)) + radius;
  const at = (degrees, up = 0) => {
    const angle = (degrees * Math.PI) / 180;
    return [middle + Math.sin(angle) * (radius + up), centre - Math.cos(angle) * (radius + up)];
  };
  const put = (degrees, thing, size = 1) => {
    const [x, y] = at(degrees);
    const transform = `translate(${x} ${y}) rotate(${degrees}) scale(${size * (small ? 0.72 : 1)})`;
    return shape("use", { href: `#land-${thing}`, transform });
  };
  const lane = Array.from({ length: 41 }, (_, step) => at(-34 + step * 1.7, small ? -64 : -84).join(" ")).join(" L");
  const road = (stroke, thick, dashes) =>
    shape("path", { d: `M${lane}`, fill: "none", stroke, "stroke-width": thick, "stroke-linecap": "round", ...dashes });
  const land = shape("svg", { class: "land", "aria-hidden": "true" });
  land.append(
    shape("circle", { cx: middle, cy: centre, r: radius + 7, fill: "#c3d99c" }),
    shape("circle", { cx: middle, cy: centre, r: radius - 6, fill: "#a9c77f" }),
    put(small ? -25 : -31, "hill"),
    put(small ? -17 : -20, "tree"),
    put(small ? -9 : -12, "tent"),
    put(small ? 3 : 2, "van"),
    put(small ? 14 : 13, "tree", 0.85),
    put(small ? 21 : 19, "tree"),
    put(small ? 28 : 30, "hill", 0.9),
    road("#f4d9a0", small ? 26 : 36),
    road("#fffaf0", 4, { "stroke-dasharray": "2 16" }),
  );
  const spots = small ? [-21, -7.5, 7.5, 21] : [-24, -8, 8, 24];
  const focused = box.contains(document.activeElement) && document.activeElement.hash;
  const links = stops.map(([hash, text, picture], which) => {
    const circle = el("i", {}, picture ? el("img", { src: picture, alt: "" }) : icon("mark"));
    const link = el("a", { className: "stop", href: hash }, circle, el("span", {}, text));
    if (hash === "#watch") link.ariaCurrent = "step";
    const [x, y] = at(spots[which], small ? -40 : -54);
    link.style.left = `${x}px`;
    link.style.top = `${y}px`;
    return link;
  });
  box.replaceChildren(land, ...links);
  if (focused) links.find((link) => link.hash === focused)?.focus({ preventScroll: true });
}

const facts = (pairs) =>
  el(
    "dl",
    { className: "facts" },
    ...pairs.filter(([, value]) => value).flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]),
  );

async function showTrips() {
  const [folders, project, found] = await Promise.all([ask("/api/folder"), ask("/api/project"), ask("/api/scenes")]);
  if (!folders || !project || !found) return;
  const brief = project.brief?.error ? null : project.brief;
  const song = project.song?.error ? null : project.song;
  const clips = Array.isArray(project.clips) ? project.clips : [];
  const photos = clips.filter((clip) => clip.kind === "photo").length;
  const days = Math.max(0, ...found.scenes.map((scene) => scene.day ?? 0));
  const about = [
    ["About", brief?.occasion],
    ["For", brief?.audience],
    ["Mood", brief?.mood],
    ["Length", brief?.length],
    ["Shapes", brief?.formats],
    ["Leave out", brief?.avoid],
    ["Song", song?.kept && `${named(song.kept)}${song.tempo ? `, ${Math.round(song.tempo)} beats a minute` : ""}`],
    [
      "Clips",
      [count(clips.length - photos, "video"), photos && count(photos, "photo"), days && count(days, "day")].filter(Boolean).join(", "),
    ],
  ];
  const others = folders.recent.filter((path) => path !== folders.folder);
  openSheet("trips", "Your trips", [about, others], () => [
    el(
      "details",
      { id: "about-trip", open: true },
      el("summary", {}, "About this trip"),
      facts(about),
      el("p", { className: "soft" }, "To change any of this, ask Claude."),
    ),
    el(
      "details",
      { id: "other-trips" },
      el("summary", {}, "Open another trip"),
      el("div", { className: "row" }, ...others.map(tripButton), button("plain", "Choose a folder", choose, { id: "choose-trip" })),
    ),
  ]);
}
