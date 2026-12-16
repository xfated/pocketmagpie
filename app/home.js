/** The Home screen: the folder, what Claude asks, and how far each outing is. */

import { $, ask, askAndWait, count, day, draw, drawAll, el, say, shownFolder, time, title, why } from "./common.js";
import { confirmCut, copies, version, work } from "./reel.js";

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

export async function refresh({ folder, recent }) {
  draw($("recent"), [folder, recent], () => recentFolders(folder, recent));
  $("welcome").hidden = Boolean(folder);
  $("overview").hidden = !folder;
  if (!folder) return true;
  const found = await ask("/api/status");
  if (!found) {
    $("overview").hidden = true;
    return false;
  }
  const { approvals, outings, next } = found;
  const busy = outings.some(({ clips }) => clips.working);
  draw($("requests"), approvals, () => approvals.map(requestCard));
  draw($("next"), [next, busy], () => (busy ? [] : [nextStep(next)]));
  drawAll($("reels"), outings, outingCard);
  return true;
}

function recentFolders(folder, recent) {
  const others = recent.filter((path) => path !== folder);
  if (!others.length) return [];
  const open = async (path) => {
    if (await askAndWait("/api/folder/open", { path })) {
      say("");
      location.reload();
    }
  };
  const buttons = others.map((path) =>
    el(
      "li",
      {},
      el("button", { className: "link", onclick: () => open(path) }, path.split("/").pop()),
      el("div", { className: "path", title: path }, path),
    ),
  );
  return [el("h2", {}, "Recent folders"), el("ul", {}, ...buttons)];
}

function nextStep(next) {
  if (!next) return el("p", { className: "quiet" }, "Everything is up to date.");
  if (next === "pmag scan" || next === "pmag outings") {
    return el(
      "p",
      {},
      "There may be new clips in the folder. ",
      el("a", { href: "#outings" }, "Look for them in Outings"),
      ".",
    );
  }
  if (next.startsWith("pmag proxies ")) return null; // Its outing has a button.
  return el("p", {}, "Next, in a terminal: ", el("code", {}, next));
}

function outingCard(outing) {
  const { date, label, steps, jobs, clips } = outing;
  const strip = Object.entries(STEPS).map(([name, text]) =>
    el(
      "li",
      { className: steps[name].status, title: steps[name].reason },
      el("b", {}, text),
      why(steps[name].reason) === "stopped" ? "Stopped" : STATES[steps[name].status],
    ),
  );
  const facts = [label && day(date), count(clips.total, "clip")].filter(Boolean).join(" · ");
  return [
    el(
      "div",
      { className: "heading" },
      el("h2", {}, title(outing)),
      el("span", { className: "quiet" }, facts),
    ),
    el("ol", { className: "steps" }, ...strip),
    ...(clips.working ? [work(outing)] : [...problems(steps, jobs), copies(outing)]),
  ];
}

/** Why the outing isn't further: the steps that need something, and failed renders. */
function problems(steps, jobs) {
  const found = ["proxies", "analyse", "song", "assemble"].flatMap((name) => {
    const { status, reason } = steps[name];
    // Copies that are out of date have a button, which says enough.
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

function requestCard(request) {
  if (request.state === "approved") return allowedCard(request);
  return el(
    "section",
    { className: "card request" },
    el(
      "div",
      {},
      el("h2", {}, `Claude asks to render the final video of ${title(request.outing)}`),
      el("span", { className: "quiet" }, `Asked at ${time(request.asked)} for ${version(request.outing.cut)}`),
    ),
    el("button", { className: "main", onclick: () => decide(request) }, "Look and decide…"),
  );
}

/** An approval counts until it is used, also after the cut changed and came back. */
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

function decide({ id, outing }) {
  const answer = async (approve) => {
    if (!(await askAndWait("/api/approvals", { folder: shownFolder(), id, approve }))) return;
    say(
      approve
        ? `Approved. Claude can now render ${version(outing.cut)} of ${title(outing)}, once.`
        : "Declined. Claude can't ask again for the same cut.",
    );
  };
  confirmCut(
    outing,
    "If you approve, Claude can render exactly this cut, once. The video goes to the " +
      "Exports folder. If the cut changes first, Claude must ask again.",
    { Decline: () => answer(false), "Approve once": () => answer(true) },
  );
}
