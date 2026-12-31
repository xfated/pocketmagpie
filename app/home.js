import { $, answerOf, ask, askAndWait, button, change, count, draw, el, facts, folderName, icon, named, posterOf, refreshNow, say, shownFolder, svg } from "./common.js";
import { changesWaiting, readScenes } from "./changes.js";
import { NO_CLIPS, getReady, notReady, progressWords } from "./notices.js";
import { CLAUDE_WRITES, SEEN_BEFORE_MADE, storiesOffered, storyToPick, storyWaits } from "./questions.js";
import { wantExample } from "./effect-examples.js";
import { listedEffects } from "./effect-sheet.js";
import { openSheet } from "./sheet.js";
import { stillAddress, stillOf } from "./still.js";
import { lastWords, openTalk, talkIsWorking } from "./talk.js";
import { openWorkflows } from "./workflows.js";

const SCENES_EVERY = 5;
const NARROW_PIXELS = 700;
const WORDS_SHOWN = 160;
const HALF_A_STOP_PIXELS = 34;

let view = null;
let scenes = null;
let seen = "";
let turns = 0;
let stops = [];

export async function refresh({ folder, recent, workflow }) {
  view ??= build();
  view.trips.hidden = !folder;
  view.another.hidden = workflow?.count !== 1;
  if (!folder) {
    view.idea.hidden = true;
    announce("Hello! Let’s make a video of your trip.", "Pick the folder with your clips. Nothing in it is moved or changed.", [
      ["Choose a folder", choose],
    ], { recent });
    placeStops([]);
    return true;
  }
  const status = await answerOf("/api/status");
  if (status.unreachable) return false;
  if (status.error) return needsFixing(status.error);
  const { project, steps } = status.result;
  const stamp = JSON.stringify([project.videos, project.clips, steps]);
  if (!scenes || scenes.error || stamp !== seen || turns++ % SCENES_EVERY === 0) {
    const found = await readScenes();
    if (!found) return false;
    scenes = found;
    seen = stamp;
  }
  const pitches = await answerOf("/api/pitches");
  if (pitches.unreachable) return false;
  const broken = scenes.error ?? pitches.error ?? pitches.result.error;
  if (broken) return needsFixing(broken);
  const videos = [...project.videos].sort((one, two) => two.at.localeCompare(one.at));
  const drafts = videos.filter((video) => !video.final);
  const finals = videos.filter((video) => video.final);
  const now = happening(status.result, pitches.result.pitches, videos);
  view.idea.hidden = !project.clips.ready || now.buttons.some(([, go]) => go === toYourIdea);
  announce(now.title, now.text, now.buttons, now);
  listedEffects().then(showAnExample);
  placeStops(stopsFor(drafts[0], finals[0]));
  return true;
}

function needsFixing(problem) {
  const fix = () => openTalk(`PocketMagpie says: “${problem}” Can you fix it?`);
  announce("Something needs fixing", problem, [["Ask Claude", fix]]);
  placeStops(stopsFor());
  return true;
}

const draftNumber = () => scenes.next_draft - 1;

function sinceTheDraft() {
  const changes = changesWaiting(scenes);
  if (changes) return `${changes} since then.`;
  if (scenes.waiting) return `Claude changed ${count(scenes.waiting, "scene")}. Have a look in Scenes.`;
  return "Have a look, then tell Claude what to change.";
}

function happening(status, pitches, videos) {
  const { clips, ours } = status.project;
  const toScenes = ["See your scenes", () => (location.hash = "#scenes")];
  const toClips = ["See your clips", () => (location.hash = "#clips")];
  if (status.steps.scan.status === "missing" || clips.working || (ours && clips.ready < clips.total)) {
    return {
      title: "Getting your clips ready",
      text: clips.total ? progressWords(clips) : "Looking through your folder.",
      progress: clips.total ? [clips.ready, clips.total] : null,
      buttons: clips.total ? [toClips, ...(ours ? [["Stop", () => change("/api/stop", { clips: true }), "plain"]] : [])] : [],
    };
  }
  if ((talkIsWorking() || status.claude) && !storyToPick()) {
    const words = talkIsWorking() ? lastWords() : null;
    return {
      title: "Claude is working",
      text: words ? shortened(words) : "You can keep looking around.",
      buttons: talkIsWorking() ? [["See what Claude says", () => openTalk()]] : [toScenes],
    };
  }
  if (!clips.total) return NO_CLIPS;
  const next = nextStep(pitches, videos);
  const unready = clips.total - clips.ready;
  const getTheRest = [
    "Get the rest ready",
    (event) => {
      view.hello.focus({ preventScroll: true });
      getReady(event);
    },
  ];
  if (unready && !next) {
    return {
      title: "Some clips aren’t ready",
      text: `${clips.ready} of ${clips.total} are ready.`,
      buttons: [getTheRest, [...toClips, "plain"]],
    };
  }
  if (unready) return { ...next, aside: [notReady(unready), ...getTheRest] };
  return (
    next ?? {
      title: "Your clips are ready",
      text: "Say what the video should feel like, and Claude makes a first draft.",
      buttons: [["Describe your video", toYourIdea], [...toScenes, "plain"]],
    }
  );
}

function storyStep(waits) {
  const one = storiesOffered() === 1;
  const instead = one ? "use Claude’s story" : "pick one of the stories";
  const [title, text, label = "See your story"] = {
    pick: [
      `Claude has ${one ? "a story" : "stories"} for you`,
      `${one ? "Use it" : "Pick the one you like"}, or say what you would change.`,
      one ? "See your story" : "Pick your story",
    ],
    claude: [CLAUDE_WRITES, SEEN_BEFORE_MADE],
    retry: ["Claude hasn’t read your words yet", `They are saved. Tell Claude again, or ${instead}.`],
    chat: ["Claude answered in the chat", `See your story: read what Claude said, or ${instead}.`],
  }[waits];
  return { title, text, buttons: [[label, toYourIdea]] };
}

function nextStep(pitches, videos) {
  const waits = storyWaits();
  if (waits) return storyStep(waits);
  const newest = videos[0];
  if (newest?.final && !changesWaiting(scenes)) {
    return {
      title: "Your video is saved",
      text: "It’s on the shelf with your finished videos.",
      buttons: [["Watch it", () => (location.hash = "#finished")]],
    };
  }
  if (videos.some((video) => !video.final)) {
    return {
      title: `Draft ${draftNumber()} is ready`,
      text: sinceTheDraft(),
      buttons: [["Watch it", () => (location.hash = "#watch")]],
    };
  }
  const open = pitches.filter((pitch) => pitch.state === "open");
  if (!open.length) return null;
  return {
    title: `Claude has ${count(open.length, "idea")} for you`,
    text: "Pick the one you like, or say what would make it better.",
    buttons: [["See the ideas", () => (location.hash = "#ideas")]],
  };
}

const toYourIdea = () => (location.hash = "#wishes");

const shortened = (text) => (text.length > WORDS_SHOWN ? `${text.slice(0, WORDS_SHOWN).trim()}…` : text);

function build() {
  const hello = el("div", { className: "hello", tabIndex: -1 });
  const planet = el("div", { className: "planet" });
  const idea = button("plain", "Your idea", toYourIdea, { id: "home-idea", hidden: true });
  const trips = button("plain", "Your trips", showTrips, { id: "home-trips" });
  const another = button("plain", "Make another video", openWorkflows, { id: "home-another" });
  $("home").replaceChildren(hello, planet, el("div", { className: "row below" }, idea, trips, another));
  new ResizeObserver(drawPlanet).observe(planet);
  const example = el("i", {}, el("img", { alt: "" }), icon("mark"));
  return { hello, planet, idea, trips, another, example };
}

function announce(title, text, buttons, { progress, aside, recent = [] } = {}) {
  const key = [title, text, buttons.map(([label]) => label), progress, aside?.[0], recent];
  draw(view.hello, key, () => [
    el("h1", {}, title),
    el("p", {}, text),
    progress && el("progress", { value: progress[0], max: progress[1], ariaLabel: "Clips ready" }),
    el(
      "div",
      { className: "row" },
      ...buttons.map(([label, onclick, kind = "go"]) => button(kind, label, onclick, { id: `home-${label}` })),
    ),
    aside && el("p", { className: "soft small" }, `${aside[0]} `, button("link", aside[1], aside[2], { id: "home-aside" })),
    recent.length && el("div", { className: "row" }, ...recent.map(tripButton)),
  ]);
}

const tripButton = (path) =>
  button("chip", folderName(path), () => openTrip(path), { id: `trip-${path}`, title: path });

async function openTrip(path) {
  if (await ask("/api/folder/open", { path })) refreshNow();
}

async function choose() {
  say("Choose a folder in the window on your Mac.");
  if (await askAndWait("/api/folder/choose", {})) {
    say("");
    refreshNow();
  }
}

const goodScenes = () =>
  (scenes?.scenes ?? []).filter((scene) => scene.proxy).sort((one, two) => two.good - one.good || two.ticked - one.ticked);

function stopsFor(draft, final) {
  const [first, second = first] = goodScenes();
  const poster = (video) => video && posterOf(video.name);
  const watch = draft ? `Draft ${draftNumber()}` : "Watch";
  const withPicture = (scenes?.scenes ?? []).filter((scene) => scene.kind === "video" || scene.proxy);
  const unlike = (...others) => withPicture.find((scene) => others.every((other) => scene.id !== other?.id));
  const clip = unlike(first, second) ?? unlike(first) ?? withPicture[0];
  return [
    ["#clips", "Clips", clip && stillOf(clip)],
    ["#scenes", "Scenes", first && stillAddress(first)],
    ["#watch", watch, poster(draft)],
    ["#finished", "Finished", poster(final)],
    ["#effects", "Effects"],
    ["#style", "My style", second && stillAddress(second)],
  ];
}

function showAnExample(effects) {
  const effect = effects && [...effects.values()].find((each) => each.example);
  if (effect) wantExample(view.example, { still: effect.example.still });
}

function placeStops(wanted) {
  const key = JSON.stringify(wanted);
  if (view.planet.drawn === key) return;
  view.planet.drawn = key;
  stops = wanted;
  drawPlanet();
}

const degreesTo = (across, radius) => (Math.asin(Math.min(1, across / radius)) * 180) / Math.PI;

function runIntoEachOther(links) {
  const drawn = links.map((link) => [...link.children].map((part) => part.getBoundingClientRect()));
  const touch = (one, two) => one.right > two.left && two.right > one.left && one.bottom > two.top && two.bottom > one.top;
  return drawn.some((parts, which) =>
    parts.some(
      (one) => one.left < 0 || one.right > document.documentElement.clientWidth || drawn[which + 1]?.some((two) => touch(one, two)),
    ),
  );
}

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
    return svg("use", { href: `#land-${thing}`, transform });
  };
  const lane = Array.from({ length: 41 }, (_, step) => at(-34 + step * 1.7, small ? -64 : -84).join(" ")).join(" L");
  const road = (stroke, thick, dashes) =>
    svg("path", { d: `M${lane}`, fill: "none", stroke, "stroke-width": thick, "stroke-linecap": "round", ...dashes });
  const land = svg("svg", { class: "land", "aria-hidden": "true" });
  land.append(
    svg("circle", { cx: middle, cy: centre, r: radius + 7, fill: "#c3d99c" }),
    svg("circle", { cx: middle, cy: centre, r: radius - 6, fill: "#a9c77f" }),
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
  const widest = small ? Math.min(26, degreesTo(middle - HALF_A_STOP_PIXELS, radius - 40)) : 26;
  const spots = stops.map((_, which) => widest * ((2 * which) / (stops.length - 1) - 1));
  const focused = box.contains(document.activeElement) && document.activeElement.hash;
  const links = stops.map(([hash, text, picture], which) => {
    const circle = hash === "#effects" ? view.example : el("i", {}, picture ? el("img", { src: picture, alt: "" }) : icon("mark"));
    const link = el("a", { className: "stop", href: hash }, circle, el("span", {}, text));
    if (hash === "#watch") link.ariaCurrent = "step";
    const [x, y] = at(spots[which], small ? -40 : -54);
    link.style.left = `${x}px`;
    link.style.top = `${y}px`;
    return link;
  });
  box.classList.remove("crowded");
  box.replaceChildren(land, ...links);
  box.classList.toggle("crowded", runIntoEachOther(links));
  if (focused) links.find((link) => link.hash === focused)?.focus({ preventScroll: true });
}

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
  const colours = (Array.isArray(project.sheets) ? project.sheets : []).filter((name) => name.startsWith("files-"));
  openSheet("trips", "Your trips", [about, others, colours], () => [
    el(
      "details",
      { id: "about-trip", open: true },
      el("summary", {}, "About this trip"),
      facts(about),
      el("p", {}, el("a", { className: "link", href: "#wishes" }, "Change your idea")),
      el("p", { className: "soft" }, "For the rest, ask Claude."),
    ),
    colours.length &&
      el(
        "details",
        { id: "graded" },
        el("summary", {}, "Colours, before and after"),
        ...colours.map((name) =>
          el("img", { className: "graded", src: `/sheet/${encodeURIComponent(name)}`, alt: "Your clips before and after", loading: "lazy" }),
        ),
      ),
    el(
      "details",
      { id: "other-trips" },
      el("summary", {}, "Open another trip"),
      el("div", { className: "row" }, ...others.map(tripButton), button("plain", "Choose a folder", choose, { id: "choose-trip" })),
    ),
  ]);
}
