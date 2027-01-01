import { $, answerOf, ask, button, change, count, draw, el, inShownPlace, plainReason, post, refreshNow, say, whileBusy } from "./common.js";
import { openTalk } from "./talk.js";

export const JOBS = {
  proxies: "Getting your clips ready",
  analyse: "Looking for good moments",
  song: "Reading the song",
  assemble: "Putting the video together",
  draft: "Making a draft",
  final: "Saving your video",
};
const SHORT_OF_MEMORY = ["warn", "critical"];
const RETRY_FINDING_MILLISECONDS = 3 * 60 * 1000;
const BYTES_PER_GB = 1e9;

let preparedFor = null;
let preparing = 0;
let warnings = [];
let lastRead = null;

export const latestProject = () => lastRead?.project;

// pocketmagpie/colour.py words a colour warning for Claude: clip numbers, then a command. The page shows neither. Change both together.
const NO_COLOUR = "the file doesn't say how its colour was recorded, so it is treated as normal.";

function forThePage(warning) {
  const [said] = warning.split(" To correct it: ");
  const [, numbers, problem] = said.match(/^((?:c\d+, )*c\d+): (.*)$/) ?? [];
  if (!numbers) return said;
  const clips = numbers.split(", ").length;
  if (problem !== NO_COLOUR) return `${count(clips, "clip")}: ${problem}`;
  if (clips === 1) return "1 clip doesn’t say how its colour was recorded. It’s treated as normal.";
  return `${clips} clips don’t say how their colours were recorded. They’re treated as normal.`;
}

export async function prepare({ quietly = () => false } = {}) {
  preparing++;
  const { result: done, error } = await answerOf("/api/prepare", inShownPlace({}));
  preparing--;
  if (error && !quietly()) say(error, true);
  if (done) warnings = (done.warnings ?? []).map(forThePage);
  refreshNow();
  return done;
}

export const getReady = ({ target }) => whileBusy([target], prepare);

export const idsOf = (scenes) => new Set(scenes.map((scene) => scene.id));
export const countNew = (scenes, known) => scenes.filter((scene) => !known.has(scene.id)).length;

export async function lookForNewClips(known) {
  if (!known) {
    const before = await ask("/api/scenes");
    if (!before) return null;
    known = idsOf(before.scenes);
  }
  const done = await prepare();
  const after = await ask("/api/scenes");
  if (!after) return null;
  const found = countNew(after.scenes, known);
  return done || found ? found : null;
}

export const foundClips = (found) => (found ? `Found ${count(found, "new clip")}.` : "No new clips in the folder.");

export const sayFound = (found) =>
  say(found ? `${foundClips(found)} ${found === 1 ? "It’s" : "They’re"} in Clips.` : foundClips(found));

export const LOOKING = "Looking. This can take a few minutes.";

export const lookAndSay = ({ target }, words = LOOKING) =>
  whileBusy([target], async () => {
    say(words);
    const found = await lookForNewClips();
    if (found !== null) sayFound(found);
  });

export const progressWords = ({ ready, total }) => `${ready} of ${total} ready. It carries on if you look around.`;

export const NO_CLIPS = {
  title: "No clips yet",
  text: "Put your videos and photos in this trip’s folder, then look again.",
  buttons: [
    ["Open the folder", () => change("/api/clips/show")],
    ["Look for new clips", lookAndSay, "plain"],
  ],
};

export const noClips = () => [
  el("h2", {}, NO_CLIPS.title),
  el("p", {}, NO_CLIPS.text),
  el("div", { className: "row" }, ...NO_CLIPS.buttons.map(([text, onclick, kind = "go"]) => button(kind, text, onclick))),
];

export const isLooking = (status) =>
  status.steps.scan.status === "missing" || status.project.clips.working || status.project.ours;

export const lookingThroughFolder = () => [
  el("h2", {}, "Looking through your folder"),
  el("p", {}, "Your clips are still getting ready. They show up here as soon as they’re found."),
];

const triedKey = (folder) => `prepared:${folder}`;
const clipsReady = ({ ready, total }) => `${ready}/${total}`;

async function prepareOnce(folder) {
  await prepare({ quietly: () => $("sheet").open });
  const found = await ask("/api/status");
  if (found) sessionStorage.setItem(triedKey(folder), clipsReady(found.project.clips));
}

function preparationIsDue({ folder, steps, project }) {
  const { clips, ours } = project;
  const unscanned = steps.scan.status === "missing";
  const tried = !unscanned && sessionStorage.getItem(triedKey(folder)) === clipsReady(clips);
  return preparedFor !== folder && (unscanned || clips.ready < clips.total) && !tried && !ours && !clips.working;
}

export const clipsAreComing = (status) =>
  status.project.clips.working || status.project.ours || preparing > 0 || preparationIsDue(status);

export const notReady = (clips) => `${count(clips, "clip")} ${clips === 1 ? "isn’t" : "aren’t"} ready.`;

function prepareWhenNeeded(status) {
  if (!preparationIsDue(status)) return;
  preparedFor = status.folder;
  prepareOnce(status.folder);
}

const scenesTriedKey = (folder) => `scenes:${folder}`;
let findingScenes = false;
let findingFailedFor = null;

async function findScenes(folder) {
  findingScenes = true;
  const { result, error } = await answerOf("/api/scenes/find", inShownPlace({}));
  if (error) {
    findingFailedFor = folder;
    setTimeout(() => (findingFailedFor = null), RETRY_FINDING_MILLISECONDS);
  }
  else sessionStorage.setItem(scenesTriedKey(folder), result.failed);
  findingScenes = false;
  refreshNow();
}

function findScenesWhenNeeded(status) {
  const { waiting, working } = status.project.scenes;
  const sameAsLeftOver = sessionStorage.getItem(scenesTriedKey(status.folder)) === String(waiting);
  const tried = sameAsLeftOver || findingFailedFor === status.folder;
  if (!waiting || working || tried || findingScenes || clipsAreComing(status)) return;
  findScenes(status.folder);
}

const closedKey = (job) => `closed:${JSON.stringify(job)}`;
const hasFailed = (job) => job.state === "failed" && !job.stopped && !sessionStorage.getItem(closedKey(job));

export async function refresh() {
  const { result: found, error, unreachable } = await answerOf("/api/status");
  const isSaidOnHome = document.body.dataset.page === "home" && !unreachable;
  if (error && !isSaidOnHome) say(error, true);
  if (!found) return false;
  lastRead = found;
  prepareWhenNeeded(found);
  findScenesWhenNeeded(found);
  const failed = found.project.jobs.filter(hasFailed);
  const short = SHORT_OF_MEMORY.includes(found.health.pressure);
  const full = found.low_storage;
  draw($("notices"), [found.requests, failed, short, full?.can_free, Boolean(full), warnings], () => [
    ...found.requests.map(request),
    full && disk(full),
    ...failed.map(problem),
    warnings.length > 0 && warned(),
    short && told("Your Mac is low on memory, so things may be slow. Closing other apps helps."),
  ]);
  return true;
}

const told = (text, ...buttons) => el("div", { className: "told" }, el("p", {}, text), ...buttons);

function warned() {
  const read = () => {
    warnings = [];
    refreshNow();
  };
  return told(warnings.join(" "), button("plain", "OK", read, { id: "warnings-read" }));
}

function request({ id, words, command }) {
  const answer = (text, yes) =>
    button("plain", text, () => change("/api/approve", { id, yes }), { id: `${text}-${id}`, ariaLabel: `${text}: ${words}` });
  const asked = told(words, answer("Yes", true), answer("No", false));
  if (command) asked.append(el("details", { id: `command-${id}` }, el("summary", {}, "Show the command"), el("code", {}, command)));
  return asked;
}

const freeUp = ({ target }) =>
  whileBusy([target], async () => {
    if (!(await post("/api/clean"))) return;
    say("Freed up space on your disk.");
    refreshNow();
  });

function disk({ can_free: bytes }) {
  const size = `${Number((bytes / BYTES_PER_GB).toFixed(1))} GB`;
  const words = "Your disk is nearly full. Only copies that can be made again are removed.";
  return told(words, bytes > 0 && button("plain", `Free up ${size}`, freeUp, { id: "free-up" }));
}

function problem(job) {
  const doing = JOBS[job.step] ?? "Something";
  const reason = plainReason(job.reason).split(" Fix: ")[0];
  const fix = () => openTalk(`${doing} didn’t work. Can you fix it?`);
  const close = () => {
    sessionStorage.setItem(closedKey(job), "yes");
    refreshNow();
  };
  return told(
    `${doing} didn’t work. ${reason}`,
    button("plain", "Ask Claude", fix, { id: `fix-${job.step}` }),
    button("arrow", "×", close, { id: `close-${job.step}`, ariaLabel: "Close this notice" }),
  );
}
