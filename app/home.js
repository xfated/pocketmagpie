import { $, ask, askAndWait, count, draw, el, openRecent, say, shownFolder, time, why } from "./common.js";
import { refresh as refreshProject } from "./project.js";
import { confirmCut, copies, finalList, newestFinals, version, work } from "./reel.js";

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
  const { approvals, project, next, claude, health } = found;
  const busy = project.clips.working;
  draw($("requests"), [approvals, project], () => approvals.map((request) => requestCard(request, project)));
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
  const finals = newestFinals(videos);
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
    finals.length && finalList(finals.length > 1 ? "Final videos" : "Final video", finals),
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

function requestCard(request, project) {
  if (request.state === "approved") return allowedCard(request);
  return el(
    "section",
    { className: "card request" },
    el(
      "div",
      {},
      el("h2", {}, "Claude asks to render the final video"),
      el("span", { className: "quiet" }, `Asked at ${time(request.asked)} for ${version(request.cut)}`),
    ),
    el("button", { className: "main", onclick: () => decide(request, project) }, "Look and decide…"),
  );
}

function allowedCard({ id, command, revision }) {
  const takeBack = async () => {
    const change = { folder: shownFolder(), id, approve: false };
    if (await askAndWait("/api/approvals", change)) say("Taken back. Claude can't ask again for the same cut.");
  };
  return el(
    "section",
    { className: "card request" },
    el(
      "div",
      {},
      el("h2", {}, "Claude can render a final video once"),
      el("span", { className: "quiet" }, `You approved: ${command} (revision ${revision})`),
    ),
    el("button", { onclick: takeBack }, "Take back"),
  );
}

function decide({ id, cut }, project) {
  const answer = async (approve) => {
    if (!(await askAndWait("/api/approvals", { folder: shownFolder(), id, approve }))) return;
    say(
      approve
        ? `Approved. Claude can now render ${version(cut)}, once.`
        : "Declined. Claude can't ask again for the same cut.",
    );
  };
  confirmCut(
    project,
    "If you approve, Claude can render exactly this cut, once. The video goes to the " +
      "Exports folder. If the cut changes first, Claude must ask again.",
    { Decline: () => answer(false), "Approve once": () => answer(true) },
  );
}
