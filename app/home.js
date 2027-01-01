import { $, answerOf, ask, askAndWait, button, change, count, draw, el, facts, folderName, icon, named, refreshNow, say } from "./common.js";
import { changesWaiting, readScenes } from "./changes.js";
import { moreMenu } from "./more-menu.js";
import { NO_CLIPS, getReady, notReady, progressWords } from "./notices.js";
import { CLAUDE_WRITES, SEEN_BEFORE_MADE, storiesOffered, storyToPick, storyWaits, waiting as questionsWaiting } from "./questions.js";
import { landscape, road, roadStop } from "./road.js";
import { openSheet } from "./sheet.js";
import { STEPS, isUnderWay, readySteps } from "./steps.js";
import { lastWords, openTalk, talkIsWorking } from "./talk.js";
import { openVideo, openWorkflows, renameVideo, videoTitle } from "./workflows.js";

const SCENES_EVERY = 5;
const WORDS_SHOWN = 160;
const CARRY_ON_LOOKING = "You can keep looking around.";
const VIDEO_STEPS = STEPS.slice(1);

let view = null;
let scenes = null;
let videoRows = [];
let seen = "";
let turns = 0;
let isStale = false;

const forget = () => (isStale = true);
window.addEventListener("hashchange", forget);
window.addEventListener("pmag:renamed", forget);

export async function refresh({ folder, recent, workflow }) {
  view ??= build();
  view.after.hidden = !folder;
  if (!folder) {
    showNoClipsRoad();
    showCards([
      plainCard("Hello! Let’s make a video of your trip.", "Pick the folder with your clips. Nothing in it is moved or changed.", [["Choose a folder", choose]], recent),
    ]);
    return true;
  }
  const status = await answerOf("/api/status");
  if (status.unreachable) return false;
  if (status.error) return needsFixing(status.error);
  const { project, steps } = status.result;
  const stamp = JSON.stringify([project.videos, project.clips, steps]);
  if (!scenes || scenes.error || isStale || stamp !== seen || turns++ % SCENES_EVERY === 0) {
    isStale = false;
    const [found, listed] = await Promise.all([readScenes(), answerOf("/api/workflows")]);
    if (!found || listed.unreachable) return false;
    scenes = found;
    videoRows = listed.result?.workflows ?? [];
    seen = stamp;
  }
  const pitches = await answerOf("/api/pitches");
  if (pitches.unreachable) return false;
  const broken = scenes.error ?? pitches.error ?? pitches.result.error;
  showClips(clipsState(status.result, workflow.count > 1));
  const open = broken ? [] : pitches.result.pitches.filter((pitch) => pitch.state === "open");
  const others = videoRows.filter((row) => row.id !== workflow.id).map((row) => otherCard(row, project, workflow.count));
  showCards([
    currentCard(cardState(status.result, open, broken), workflow, project, open),
    ...others.filter((card) => card.full),
    ...others.filter((card) => !card.full),
  ]);
  return true;
}

function needsFixing(problem) {
  showNoClipsRoad();
  showCards([plainCard("Something needs fixing", problem, [askToFix(problem)])]);
  return true;
}

const askToFix = (problem) => ["Ask Claude", () => openTalk(`PocketMagpie says: “${problem}” Can you fix it?`)];

const draftNumber = () => scenes.next_draft - 1;

function sinceTheDraft() {
  const changes = changesWaiting(scenes);
  if (changes) return `${changes} since then.`;
  if (scenes.waiting) return `Claude changed ${count(scenes.waiting, "scene")}. Have a look in Scenes.`;
  return "Have a look, then tell Claude what to change.";
}

const scenesWords = (project, hasDraft) => {
  if (project.scenes.working) return ["Finding them", "working"];
  if (scenes.waiting) return ["Changed", "turn"];
  if (hasDraft) return ["Chosen"];
  return [project.scenes.waiting ? "The best moments" : "Found"];
};

function usualWords(project, { hasDraft, isNewestFinal, hasFinal }) {
  const ready = hasDraft ? "Save it" : hasFinal ? "Ready" : "Not yet";
  return {
    scenes: scenesWords(project, hasDraft),
    idea: ["Done"],
    draft: [hasDraft ? "Watch it" : "Not yet"],
    export: [isNewestFinal ? "Ready" : ready],
  };
}

function cardState({ project, claude }, pitches, broken) {
  const ready = readySteps(project);
  const videos = [...project.videos].sort((one, two) => two.at.localeCompare(one.at));
  const hasDraft = videos.some((video) => !video.final);
  const facts = { hasDraft, isNewestFinal: Boolean(videos[0]?.final), hasFinal: videos.some((video) => video.final) };
  const usual = usualWords(project, facts);
  const row = rowOfCard({ project, claude, pitches, broken, ...facts });
  const stops = VIDEO_STEPS.map(([step, words, hash]) => {
    const [status, look] = row.said?.[step] ?? (ready[step] ? usual[step] : ["Not yet"]);
    const isIdeas = step === "idea" && pitches.length && !hasDraft;
    return { step, words, status, look, hash: ready[step] ? (isIdeas ? "#ideas" : hash) : null };
  });
  return { ...row, stops };
}

function rowOfCard({ project, claude, pitches, broken, hasDraft, isNewestFinal }) {
  const here = hasDraft ? "draft" : "idea";
  const toWishes = (label, kind) => [label, () => (location.hash = "#wishes"), kind];
  const goTo = (label, hash, kind) => [label, () => (location.hash = hash), kind];
  const words = talkIsWorking() ? lastWords() : null;
  const said = words ? shortened(words) : CARRY_ON_LOOKING;
  const claudeAt = (step, status, title, text, buttons) => ({ at: step, flight: "circles", said: { [step]: [status, "working"] }, title, text, buttons });
  if (broken) return { at: here, flight: "hovers", title: "Something needs fixing", text: broken, buttons: [askToFix(broken)] };
  if (questionsWaiting() > 0) {
    return { at: here, flight: "hovers", title: "Claude has a question", text: "Claude needs your answer to carry on.", buttons: [goTo("Answer it", "#ask")] };
  }
  if (storyToPick()) return { at: "idea", flight: "hovers", said: { idea: ["Your turn", "turn"] }, ...storyStep("pick") };
  if (isUnderWay(project, "final")) {
    return claudeAt("export", "Making it", "Your video is being made", "It can take a few minutes. You can keep looking around.", [goTo("See how far it is", "#finished", "plain")]);
  }
  if (isUnderWay(project, "draft")) {
    return claudeAt("draft", "Making it", "Your draft is being made", said, [goTo("See how far it is", "#watch", "plain")]);
  }
  if (talkIsWorking()) return claudeAt("draft", "Working", "Claude is working", said, [["See what Claude says", () => openTalk(), "plain"]]);
  const waits = storyWaits();
  if (waits === "claude") {
    const story = storyStep(waits);
    return { ...claudeAt("idea", "Claude’s turn", story.title, story.text), buttons: [toWishes("See your story", "plain")] };
  }
  if (waits) return { at: "idea", flight: "hovers", said: { idea: ["Your turn", "turn"] }, ...storyStep(waits) };
  if (isNewestFinal && !changesWaiting(scenes)) {
    return { at: "export", flight: "hovers", said: { export: ["Ready"] }, title: "Your video is finished", text: "Watch it, or show it in Finder.", buttons: [goTo("Get your video", "#finished")] };
  }
  if (hasDraft) {
    return { at: "draft", flight: "hovers", said: { draft: ["Ready"] }, title: `Draft ${draftNumber()} is ready`, text: sinceTheDraft(), buttons: [goTo("Watch the draft", "#watch")] };
  }
  if (pitches.length) {
    return {
      at: "idea",
      flight: "hovers",
      said: { idea: ["Your turn", "turn"] },
      title: `Claude has ${count(pitches.length, "idea")} for you`,
      text: "Pick the one you like, or say what would make it better.",
      buttons: [goTo("See the ideas", "#ideas")],
    };
  }
  if (!project.clips.ready) return { text: "First your clips. Then you say what kind of video you want." };
  return {
    at: "idea",
    flight: "hovers",
    said: { idea: ["Start here", "turn"] },
    title: "Your clips are ready",
    text: claude
      ? "Say what the video should feel like here, or tell Claude in Terminal."
      : "Say what the video should feel like, and Claude makes a first draft.",
    buttons: [toWishes("Describe your video")],
  };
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
    chat: ["Claude answered in the chat", `Read what Claude said, or ${instead}.`],
  }[waits];
  return { title, text, buttons: [[label, () => (location.hash = "#wishes")]] };
}

function clipsState({ project, steps }, several) {
  const { clips, ours } = project;
  const ready = `${clips.ready} of ${clips.total} ready`;
  if (steps.scan.status === "missing" || clips.working || (ours && clips.ready < clips.total)) {
    return {
      status: clips.total ? ready : "Looking",
      look: "working",
      flight: clips.ready ? null : "circles",
      title: "Getting your clips ready",
      text: clips.total ? progressWords(clips) : "Looking through your folder.",
      progress: clips.total ? [clips.ready, clips.total] : null,
      buttons: ours ? [["Stop", () => change("/api/stop", { clips: true }), "plain"]] : [],
    };
  }
  if (!clips.total) return { status: "Start here", look: "turn", flight: "hovers", ...NO_CLIPS };
  const unready = clips.total - clips.ready;
  const getTheRest = (event) => {
    view.clipsNote.focus({ preventScroll: true });
    getReady(event);
  };
  if (unready && !clips.ready) {
    return {
      status: ready,
      look: "turn",
      flight: "hovers",
      title: "Some clips aren’t ready",
      text: `${ready.replace(" ready", "")} are ready.`,
      buttons: [["Get the rest ready", getTheRest]],
    };
  }
  if (unready) return { status: ready, aside: [notReady(unready), getTheRest] };
  return { status: `${count(clips.total, "clip")}${several ? ", for all your videos" : ""}` };
}

const noteButtons = (buttons, prefix) =>
  buttons.map(([label, onclick, kind = "go"]) => button(kind, label, onclick, { id: `${prefix}-${label}` }));

const labelsOf = (buttons = []) => buttons.map(([label, , kind]) => [label, kind]);

function showClips({ status, look, flight, title, text, progress, aside, buttons = [] }) {
  view.clipsRoad.hidden = false;
  draw(view.clipsRoad, [status, look, flight], () => [
    roadStop({ step: "clips", words: "Clips", status, look, hash: "#clips" }, { magpie: flight, id: "step-clips" }),
  ]);
  view.clipsNote.hidden = !title && !aside;
  view.clipsNote.className = `clips-note ${title ? "idea-road road-note" : "road-news"}`;
  draw(view.clipsNote, [title, text, progress, aside?.[0], labelsOf(buttons)], () => [
    title && el("h2", {}, title),
    progress && el("progress", { value: progress[0], max: progress[1], ariaLabel: "Clips ready" }),
    title && el("p", {}, text),
    ...noteButtons(buttons, "clips"),
    aside && el("p", {}, `${aside[0]} `, button("link", "Get the rest ready", aside[1], { id: "clips-aside" })),
  ]);
}

function showNoClipsRoad() {
  view.clipsRoad.hidden = true;
  view.clipsNote.hidden = true;
}

function cardNode(key, make) {
  if (!view.nodes.has(key)) view.nodes.set(key, make());
  return view.nodes.get(key);
}

function fullCard(key, id) {
  return cardNode(key, () => {
    const parts = { top: el("div", { className: "idea-road-top" }), steps: road([], ""), note: el("div", { className: "road-note" }) };
    const node = el("section", { className: "idea-road" }, parts.top, parts.steps, parts.note);
    node.setAttribute("aria-labelledby", `video-${id}`);
    node.dataset.workflow = id;
    return { node, ...parts };
  });
}

function plainCard(title, text, buttons, recent = []) {
  const card = cardNode("plain", () => ({ node: el("section", { className: "idea-road road-note" }) }));
  draw(card.node, [title, text, labelsOf(buttons), recent], () => [
    el("h2", {}, title),
    el("p", {}, text),
    ...noteButtons(buttons, "home"),
    recent.length && el("div", { className: "row" }, ...recent.map(tripButton)),
  ]);
  return card;
}

const pencil = (workflow, title) =>
  el(
    "button",
    { id: `rename-${workflow.id}`, type: "button", className: "rename-pencil", ariaLabel: `Rename: ${title}`, onclick: () => renameVideo(workflow) },
    icon("pencil"),
  );

function drawTop(card, workflow, about, menuRows = []) {
  const title = videoTitle(workflow);
  draw(card.top, [workflow.name, title, about, menuRows.map(([words]) => words)], () => [
    el("h2", { id: `video-${workflow.id}` }, title),
    pencil(workflow, title),
    ...(menuRows.length ? moreMenu(title, menuRows, `more-${workflow.id}`) : []),
    about && el("p", { className: "idea-road-about" }, about),
  ]);
}

function drawRoad(card, workflow, stops, flight, at) {
  const title = videoTitle(workflow);
  card.steps.ariaLabel = `Steps of ${title}`;
  draw(card.steps, [workflow.name, stops, flight, at], () =>
    stops.map((stop) =>
      roadStop(stop, { about: title, magpie: stop.step === at ? flight : null, id: `step-${workflow.id}-${stop.step}` }),
    ),
  );
}

function drawNote(card, workflow, { title, text, buttons = [] }) {
  draw(card.note, [workflow.name, title, text, labelsOf(buttons)], () => [
    title && el("h3", {}, title),
    el("p", {}, text),
    ...noteButtons(buttons, `card-go-${workflow.id}`),
  ]);
}

function currentCard(state, workflow, project, pitches) {
  const card = fullCard(`full:${workflow.id}`, workflow.id);
  const row = videoRows.find(({ id }) => id === workflow.id);
  const menuRows = [
    readySteps(project).idea && ["Change your idea", () => (location.hash = "#wishes")],
    scenes.has_cut && ["Make another like this", () => openWorkflows({ copy: true })],
    pitches.length && ["Ideas from Claude", () => (location.hash = "#ideas")],
  ].filter(Boolean);
  drawTop(card, workflow, row?.about, menuRows);
  drawRoad(card, workflow, state.stops, state.flight, state.at);
  drawNote(card, workflow, state);
  return { ...card, full: true };
}

function otherCard(row, project, videos) {
  const workflow = { id: row.id, name: row.name, count: videos };
  const full = Boolean(row.working) || row.latest === "draft";
  return full ? otherFullCard(row, workflow, project) : oneLine(row, workflow);
}

const draftName = ({ draft }) => (draft ? `Draft ${draft}` : "Your draft");

function otherFullCard(row, workflow, project) {
  const card = fullCard(`full:${row.id}`, row.id);
  const hasDraft = row.latest === "draft" || row.drafts > 0;
  const ready = {
    scenes: project.clips.ready > 0,
    idea: project.clips.ready > 0 || Boolean(row.latest),
    draft: hasDraft,
    export: Boolean(row.latest),
  };
  const usual = usualWords(project, { hasDraft, isNewestFinal: row.latest === "final", hasFinal: row.latest === "final" });
  usual.scenes = project.scenes.working ? ["Finding them", "working"] : [hasDraft ? "Chosen" : "Found"];
  const said = row.working ? { draft: ["Working", "working"] } : { draft: ["Ready"] };
  const stops = VIDEO_STEPS.map(([step, words, hash]) => {
    const [status, look] = said[step] ?? (ready[step] ? usual[step] : ["Not yet"]);
    return { step, words, status, look, onclick: ready[step] ? () => openVideo(workflow, hash) : null };
  });
  drawTop(card, workflow, row.about);
  drawRoad(card, workflow, stops, row.working ? "circles" : "hovers", "draft");
  drawNote(card, workflow, row.working
    ? { title: "Claude is working", text: CARRY_ON_LOOKING, buttons: [["Open", () => openVideo(workflow, "#home"), "plain"]] }
    : { title: `${draftName(row)} is ready`, text: "Have a look, then tell Claude what to change.", buttons: [["Watch the draft", () => openVideo(workflow, "#watch")]] });
  return { ...card, full: true };
}

function oneLine(row, workflow) {
  const isFinished = row.latest === "final";
  const [step, words, label, hash] = isFinished
    ? ["export", "Finished", "Get your video", "#finished"]
    : ["idea", "No draft yet", "Open", "#home"];
  const title = videoTitle(workflow);
  const card = cardNode(`line:${row.id}`, () => ({ node: el("section", { className: "idea-road idea-in-one-line" }) }));
  card.node.ariaLabel = title;
  card.node.dataset.workflow = row.id;
  draw(card.node, [row.name, title, isFinished], () => [
    icon(`stop-${step}`),
    el("div", {}, el("h2", {}, title), el("p", {}, words)),
    button("plain", label, () => openVideo(workflow, hash), { id: `card-go-${row.id}`, ariaLabel: `${label}: ${title}` }),
  ]);
  return { ...card, full: false };
}

function showCards(cards) {
  const nodes = cards.map((card) => card.node);
  const shown = [...view.cards.children];
  if (nodes.length !== shown.length || nodes.some((node, n) => node !== shown[n])) view.cards.replaceChildren(...nodes);
}

const shortened = (text) => (text.length > WORDS_SHOWN ? `${text.slice(0, WORDS_SHOWN).trim()}…` : text);

function build() {
  const clipsRoad = road([], "Your clips", "road shared-road");
  const clipsNote = el("div", { tabIndex: -1, hidden: true });
  const cards = el("div", { className: "idea-roads" });
  const after = el(
    "div",
    { className: "row after-ideas" },
    button("plain", "Make another video", () => openWorkflows(), { id: "home-another" }),
    button("plain", "Your trips", showTrips, { id: "home-trips" }),
    el("a", { className: "plain", href: "#effects" }, "Effects"),
    el("a", { className: "plain", href: "#style" }, "My style"),
  );
  $("home").replaceChildren(el("div", { className: "land" }, landscape(), clipsRoad, clipsNote, cards, after));
  return { clipsRoad, clipsNote, cards, after, nodes: new Map() };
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
