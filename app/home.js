import { $, answerOf, ask, askAndWait, button, change, count, draw, el, facts, folderName, icon, named, refreshNow, say } from "./common.js";
import { changesSinceTheDraft, changesWaiting, readScenes } from "./changes.js";
import { moreMenu } from "./more-menu.js";
import { NO_CLIPS, getReady, notReady, progressWords } from "./notices.js";
import { CLAUDE_WRITES, SEEN_BEFORE_MADE, storiesOffered, storyToPick, storyWaits, waiting as questionsWaiting } from "./questions.js";
import { landscape, road, roadStop } from "./road.js";
import { openSheet } from "./sheet.js";
import { STEPS, ideasToPick, isUnderWay, newestMade, readySteps, readyWhen } from "./steps.js";
import { lastWords, openTalk, talkIsWorking } from "./talk.js";
import { openVideo, openWorkflows, renameVideo, videoTitle } from "./workflows.js";

const SCENES_EVERY = 5;
const WORDS_SHOWN = 160;
const CARRY_ON_LOOKING = "You can keep looking around.";
const VIDEO_STEPS = STEPS.slice(1);
const FINDING = ["Finding", "working"];

let view = null;
let scenes = null;
let videoRows = [];
let seen = "";
let turns = 0;
let isStale = false;
let saysWhatWaits = false;

export const homeSaysWhatWaits = () => saysWhatWaits;

const forget = () => {
  isStale = true;
  for (const said of document.querySelectorAll("#home .said-failed")) said.remove();
};
window.addEventListener("hashchange", forget);
window.addEventListener("pmag:renamed", forget);

export async function refresh({ folder, recent, workflow }) {
  view ??= build();
  view.after.hidden = !folder;
  if (!folder) {
    saysWhatWaits = false;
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
  const all = pitches.result?.pitches ?? [];
  const open = broken ? [] : ideasToPick(all);
  const state = cardState(status.result, open, broken, all.some((pitch) => pitch.state === "chosen"));
  saysWhatWaits = Boolean(state.saysWhatWaits);
  const others = videoRows.filter((row) => row.id !== workflow.id).sort((one, two) => needsFullCard(two) - needsFullCard(one));
  showCards([currentCard(state, workflow, project, all), ...others.map((row) => otherCard(row, project, workflow.count))]);
  return true;
}

function needsFixing(problem) {
  saysWhatWaits = false;
  showNoClipsRoad();
  showCards([plainCard("Something needs fixing", problem, [askToFix(problem)])]);
  return true;
}

const askToFix = (problem) => ["Ask Claude", () => openTalk(`PocketMagpie says: “${problem}” Can you fix it?`)];

const go = (hash) => () => (location.hash = hash);

const draftNumber = () => scenes.next_draft - 1;

const sinceTheDraft = () =>
  changesWaiting(scenes) ? changesSinceTheDraft(scenes) : "Have a look, then tell Claude what to change.";

const scenesWords = (project, isMade) => {
  if (project.scenes.working) return FINDING;
  if (isMade) return ["Chosen"];
  if (scenes.waiting) return ["Changed", "turn"];
  return [project.scenes.waiting ? "To find" : "Found"];
};

const usualWords = (project, { hasDraft, hasCut, hasChosenIdea = false, isNewestFinal }) => ({
  scenes: scenesWords(project, hasDraft || isNewestFinal),
  idea: ["Done"],
  draft: [hasDraft ? "Watch it" : hasCut || hasChosenIdea ? "Make it" : "Not yet"],
  export: [isNewestFinal ? "Ready" : hasDraft ? "Save it" : "Not yet"],
});

const videoStops = (ready, usual, said, link) =>
  VIDEO_STEPS.map(([step, words, hash]) => {
    const [status, look] = said?.[step] ?? (ready[step] ? usual[step] : ["Not yet"]);
    return { step, words, status, look, ...(ready[step] && link(step, hash)) };
  });

function cardState({ project, claude }, pitches, broken, hasChosenIdea) {
  const made = {
    hasDraft: project.videos.some((video) => !video.final),
    hasCut: Boolean(project.cut),
    hasChosenIdea,
    isNewestFinal: Boolean(newestMade(project.videos)?.final),
  };
  const row = rowOfCard({ project, claude, pitches, broken, ...made });
  const ready = readySteps(project);
  const canBeDrafted = { ...ready, draft: ready.draft || hasChosenIdea };
  const stops = videoStops(canBeDrafted, usualWords(project, made), row.said, (step, hash) => ({
    hash: step === "idea" && pitches.length && !made.hasDraft ? "#ideas" : hash,
  }));
  return { ...row, stops };
}

const changesWait = (text, hasDraft, onclick) => ({
  at: "draft",
  flight: "hovers",
  said: { draft: ["Changed", "turn"], export: ["Saved"] },
  title: "You have changes waiting",
  text: `${text} Make a new draft when you’re ready.`,
  buttons: [[hasDraft ? "See your draft" : "Make a draft", onclick]],
});

function rowOfCard({ project, claude, pitches, broken, hasDraft, hasCut, hasChosenIdea, isNewestFinal }) {
  const here = hasDraft ? "draft" : "idea";
  const words = talkIsWorking() ? lastWords() : null;
  const said = words ? shortened(words) : CARRY_ON_LOOKING;
  const claudeAt = (step, status, title, text, buttons) => ({ at: step, flight: "circles", said: { [step]: [status, "working"] }, title, text, buttons });
  if (broken) return { at: here, flight: "hovers", title: "Something needs fixing", text: broken, buttons: [askToFix(broken)] };
  if (questionsWaiting() > 0) {
    return { at: here, flight: "hovers", title: "Claude has a question", text: "Claude needs your answer to carry on.", buttons: [["Answer it", go("#ask")]], saysWhatWaits: true };
  }
  if (storyToPick()) return { at: "idea", flight: "hovers", said: { idea: ["Your turn", "turn"] }, ...storyStep("pick") };
  if (isUnderWay(project, "final")) {
    return claudeAt("export", "Making it", "Your video is being made", `It can take a few minutes. ${CARRY_ON_LOOKING}`, [["See how far it is", go("#finished"), "plain"]]);
  }
  if (isUnderWay(project, "draft")) {
    return claudeAt("draft", "Making it", "Your draft is being made", said, [["See how far it is", go("#watch"), "plain"]]);
  }
  if (talkIsWorking()) return claudeAt("draft", "Working", "Claude is working", said, [["See what Claude says", () => openTalk(), "plain"]]);
  const waits = storyWaits();
  if (waits === "claude") {
    const { title, text } = storyStep(waits);
    return { ...claudeAt("idea", "Claude", title, text, [["See your story", go("#wishes"), "plain"]]), saysWhatWaits: true };
  }
  if (waits) return { at: "idea", flight: "hovers", said: { idea: ["Your turn", "turn"] }, ...storyStep(waits) };
  if (isNewestFinal) {
    if (changesWaiting(scenes)) return changesWait(changesSinceTheDraft(scenes, hasDraft), hasDraft, go("#watch"));
    return { at: "export", flight: "hovers", said: { export: ["Ready"] }, title: "Your video is finished", text: "Watch it, or show it in Finder.", buttons: [["Get your video", go("#finished")]] };
  }
  if (hasDraft) {
    return { at: "draft", flight: "hovers", said: { draft: ["Ready"] }, title: `Draft ${draftNumber()} is ready`, text: sinceTheDraft(), buttons: [["Watch the draft", go("#watch")]] };
  }
  if (pitches.length) {
    return {
      at: "idea",
      flight: "hovers",
      said: { idea: ["Your turn", "turn"] },
      title: `Claude has ${count(pitches.length, "idea")} for you`,
      text: "Pick the one you like, or say what would make it better.",
      buttons: [["See the ideas", go("#ideas")]],
    };
  }
  if (!project.clips.ready) return { text: "First your clips. Then you say what kind of video you want." };
  if (hasCut || hasChosenIdea) {
    const text = hasCut ? "Your scenes are in order." : "You picked an idea.";
    return { at: "draft", flight: "hovers", said: { draft: ["Make it", "turn"] }, title: "Your first draft can be made", text, buttons: [["Make the first draft", go("#watch")]] };
  }
  const someStillComing = project.clips.ready < project.clips.total;
  const ask = claude
    ? "Say what the video should feel like here, or tell Claude in Terminal."
    : "Say what the video should feel like, and Claude makes a first draft.";
  return {
    at: "idea",
    flight: "hovers",
    said: { idea: ["Start", "turn"] },
    title: someStillComing ? "Say what kind of video you want" : "Your clips are ready",
    text: someStillComing ? `You can start now. ${ask}` : ask,
    buttons: [["Describe your video", go("#wishes")]],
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
  return { title, text, buttons: [[label, go("#wishes")]], saysWhatWaits: true };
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
      text: `${clips.ready} of ${clips.total} are ready.`,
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
    roadStop({ step: "clips", words: "Clips", status, look, hash: "#clips" }, { flight, id: "step-clips" }),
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
  const card = cardNode("plain", () => el("section", { className: "idea-road road-note" }));
  draw(card, [title, text, labelsOf(buttons), recent], () => [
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
      roadStop(stop, { about: title, flight: stop.step === at ? flight : null, id: `step-${workflow.id}-${stop.step}` }),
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
    readySteps(project).idea && ["Change your idea", go("#wishes")],
    scenes.has_cut && ["Make another like this", () => openWorkflows({ copy: true })],
    pitches.length && ["Ideas from Claude", go("#ideas")],
  ].filter(Boolean);
  drawTop(card, workflow, row?.about, menuRows);
  drawRoad(card, workflow, state.stops, state.flight, state.at);
  drawNote(card, workflow, state);
  return card.node;
}

const hasChangesSinceSaved = (row) => row.latest === "final" && row.changes > 0;
const needsFullCard = (row) => Boolean(row.working) || row.latest === "draft" || hasChangesSinceSaved(row);

function otherCard(row, project, videos) {
  const workflow = { id: row.id, name: row.name, count: videos };
  return needsFullCard(row) ? otherFullCard(row, workflow, project) : oneLine(row, workflow);
}

const draftName = ({ draft_number }) => (draft_number ? `Draft ${draft_number}` : "Your draft");

const openOther = (workflow, hash) => async ({ currentTarget: pressed }) => {
  const card = pressed.closest(".idea-road");
  const place = card.querySelector(".road-note") ?? card.querySelector("div");
  place.querySelector(".said-failed")?.remove();
  const problem = await openVideo(workflow, hash);
  if (!problem) return;
  const said = el("p", { className: "said-failed", role: "alert" }, problem);
  place.append(said);
  $(pressed.id)?.focus({ preventScroll: true });
  said.scrollIntoView({ block: "nearest" });
};

function otherState(row, workflow) {
  if (row.working) {
    return { at: "draft", flight: "circles", said: { draft: ["Working", "working"] }, title: "Claude is working", text: CARRY_ON_LOOKING, buttons: [["Open", openOther(workflow, "#home"), "plain"]] };
  }
  if (hasChangesSinceSaved(row)) {
    const waiting = `${count(row.changes, "change")} ${row.changes === 1 ? "is" : "are"} waiting.`;
    return changesWait(waiting, row.drafts > 0, openOther(workflow, "#watch"));
  }
  return { at: "draft", flight: "hovers", said: { draft: ["Ready"] }, title: `${draftName(row)} is ready`, text: "Have a look, then tell Claude what to change.", buttons: [["Watch the draft", openOther(workflow, "#watch")]] };
}

function otherFullCard(row, workflow, project) {
  const card = fullCard(`full:${row.id}`, row.id);
  const made = { hasDraft: row.drafts > 0, hasCut: Boolean(row.clips), isNewestFinal: row.latest === "final" };
  const ready = readyWhen({ ...made, hasReadyClip: project.clips.ready > 0, hasVideo: Boolean(row.latest) });
  const found = project.scenes.working ? FINDING : [made.hasDraft || made.isNewestFinal ? "Chosen" : "Found"];
  const state = otherState(row, workflow);
  const usual = { ...usualWords(project, made), scenes: found };
  const stops = videoStops(ready, usual, state.said, (step, hash) => ({ onclick: openOther(workflow, hash) }));
  drawTop(card, workflow, row.about);
  drawRoad(card, workflow, stops, state.flight, state.at);
  drawNote(card, workflow, state);
  return card.node;
}

function oneLine(row, workflow) {
  const isFinished = row.latest === "final";
  const [step, words, label, hash] = isFinished
    ? ["export", "Finished", "Get your video", "#finished"]
    : ["idea", "No draft yet", "Open", "#home"];
  const title = videoTitle(workflow);
  const card = cardNode(`line:${row.id}`, () => el("section", { className: "idea-road idea-in-one-line" }));
  card.ariaLabel = title;
  card.dataset.workflow = row.id;
  draw(card, [row.name, title, isFinished], () => [
    icon(`stop-${step}`),
    el("div", {}, el("h2", {}, title), el("p", {}, words)),
    button("plain", label, openOther(workflow, hash), { id: `card-go-${row.id}`, ariaLabel: `${label}: ${title}` }),
  ]);
  return card;
}

function showCards(nodes) {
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
    button("plain", "Make another video", () => openWorkflows({ naming: true }), { id: "home-another" }),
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
