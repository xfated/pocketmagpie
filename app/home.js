import { $, ask, count, draw, el, openRecent, time, why } from "./common.js";
import { refresh as refreshProject } from "./project.js";
import { copies, finalList, newestFinalOfEachFormat, work } from "./reel.js";

const STEPS = {
  proxies: "Playable copies",
  analyse: "Best moments",
  song: "Song",
  assemble: "Cut",
  draft: "Draft",
  final: "Final",
};
const STATES = {
  ready: "Ready",
  missing: "Not yet",
  stale: "Out of date",
  failed: "Failed",
  blocked: "Waiting",
};

const PROJECT_EVERY = 5;
let ticks = 0;
let seen = "";
let projectLoaded = true;

export function restart() {
  ticks = 0;
}

export async function refresh({ folder, recent }) {
  draw($("recent"), [folder, recent], () => (folder ? [] : recentFolders(recent)));
  $("welcome").hidden = Boolean(folder);
  $("overview").hidden = !folder;
  if (!folder) return true;
  const found = await ask("/api/status");
  if (!found) {
    $("overview").hidden = true;
    return false;
  }
  const { project, next, claude, health } = found;
  const busy = project.clips.working;
  draw($("claude"), claude, () => (claude ? [claudeWorking(claude.last)] : []));
  draw($("next"), [next, busy, Boolean(claude)], () => (busy ? [] : [nextStep(next, claude)]));
  draw($("reels"), [project, health], () => [
    el("section", { className: "card" }, ...projectCard(project, health)),
  ]);
  const stamp = JSON.stringify(project);
  const due = ticks++ % PROJECT_EVERY === 0 || stamp !== seen;
  if (!due) return projectLoaded;
  projectLoaded = await refreshProject();
  seen = projectLoaded ? stamp : "";
  return projectLoaded;
}

function recentFolders(recent) {
  if (!recent.length) return [];
  const buttons = recent.map((path) =>
    el(
      "li",
      {},
      el("button", { className: "link", onclick: () => openRecent(path) }, path.split("/").pop()),
      el("div", { className: "path", title: path }, path),
    ),
  );
  return [el("h2", {}, "Recent folders"), el("ul", {}, ...buttons)];
}

function claudeWorking(last) {
  const done = last
    ? ["Last: ", el("code", {}, `pmag ${last.command}`), ` at ${time(last.at)}.`]
    : ["It hasn't run a command yet."];
  return el("p", {}, el("b", {}, "Claude is working. "), ...done);
}

function nextStep(next, claude) {
  if (!next) return el("p", { className: "quiet" }, "Everything is up to date.");
  if (next === "pmag proxies") return null;
  const where = claude ? "in the chat" : "in a terminal";
  return el("p", {}, `Next, ${where}: `, el("code", {}, next));
}

const SHORT = new Set(["warn", "critical"]);

function projectCard(project, health) {
  const { name, steps, jobs, clips, videos } = project;
  const strip = Object.entries(STEPS).map(([name, text]) =>
    el(
      "li",
      { className: steps[name].status, title: steps[name].reason },
      el("b", {}, text),
      why(steps[name].reason) === "stopped" ? "Stopped" : STATES[steps[name].status],
    ),
  );
  return [
    el(
      "div",
      { className: "heading" },
      el("h2", {}, name),
      el("span", { className: "quiet" }, count(clips.total, "clip")),
    ),
    el("ol", { className: "steps" }, ...strip),
    finalList(newestFinalOfEachFormat(videos)),
    el("p", { className: SHORT.has(health.pressure) ? "failed" : "quiet" }, health.line),
    ...(clips.working ? [work(project)] : [...problems(steps, jobs), copies(project)]),
  ];
}

function problems(steps, jobs) {
  const found = ["proxies", "analyse", "song", "assemble"].flatMap((name) => {
    const { status, reason } = steps[name];
    if (status !== "failed" && (status !== "stale" || name === "proxies")) return [];
    const className = status === "failed" ? "failed" : "quiet";
    return el("p", { className }, `${STEPS[name]}: ${why(reason)}`);
  });
  const failed = jobs
    .filter((job) => job.state === "failed")
    .map((job) =>
      el("p", { className: "failed" }, `The last ${job.step} failed: ${why(job.reason)}`),
    );
  return [...found, ...failed];
}
