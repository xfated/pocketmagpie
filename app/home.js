/** The Home screen: the folder, what Claude asks, and how far each outing is. */

import { $, ask, askAndWait, count, day, draw, el, say, time, title } from "./common.js";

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
  while ($("reels").children.length > outings.length) $("reels").lastChild.remove();
  outings.forEach((outing, place) => {
    const card = $("reels").children[place] ?? el("section", { className: "card" });
    if (!card.isConnected) $("reels").append(card);
    draw(card, outing, () => outingCard(outing));
  });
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

/** The reason without the kind of error, which only helps programmers. */
export const why = (reason) =>
  reason.startsWith("KeyboardInterrupt") ? "stopped" : reason.replace(/^\w+(Error|Approval|Busy): /, "");

function work({ id, jobs, clips, ours }) {
  const job = jobs.find(({ state }) => state === "running");
  const making = !job && clips.ready < clips.total;
  const text = job
    ? `Rendering the ${job.step} since ${time(job.at)}`
    : making
      ? `Making playable copies: ${clips.ready} of ${clips.total} ready`
      : "Looking at the clips";
  const stop = () => ask("/api/stop", { outing: id });
  return el(
    "div",
    { className: "work" },
    el("label", {}, text, el("progress", making ? { value: clips.ready, max: clips.total } : {})),
    ours
      ? el("button", { onclick: stop }, "Stop")
      : el("span", { className: "quiet" }, "Started outside the app"),
  );
}

function copies({ id, clips }) {
  const left = clips.total - clips.ready;
  if (!left) return null;
  const make = async ({ target }) => {
    target.disabled = true;
    say("");
    const result = await ask("/api/proxies", { outing: id });
    target.disabled = false;
    if (result) say(["The clips can be played now.", ...result.warnings].join(" "));
  };
  return el(
    "div",
    { className: "work" },
    el("button", { className: "main", onclick: make }, "Make playable copies"),
    el(
      "span",
      { className: "quiet" },
      `${count(left, "clip")} can't be played or cut yet. Your files stay as they are.`,
    ),
  );
}

function requestCard(request) {
  return el(
    "section",
    { className: "card request" },
    el(
      "div",
      {},
      el("h2", {}, `Claude asks to render the final video of ${title(request.outing)}`),
      el("span", { className: "quiet" }, `Asked at ${time(request.asked)} for ${version(request.cut)}`),
    ),
    el("button", { className: "main", onclick: () => decide(request) }, "Look and decide…"),
  );
}

/** The buttons answer the request that this shows, also if the list changes meanwhile. */
function decide({ id, outing, cut }) {
  const answer = async (approve) => {
    $("decide").close();
    if (!(await askAndWait("/api/approvals", { id, approve }))) return;
    say(
      approve
        ? `Approved. Claude can now render ${version(cut)} of ${title(outing)}, once.`
        : "Declined. Claude can't ask again for the same cut.",
    );
  };
  $("decide").replaceChildren(
    el("h2", {}, "Render the final video?"),
    cutFacts(outing, cut),
    el(
      "p",
      { className: "quiet" },
      "If you approve, Claude can render exactly this cut, once. The video goes to the " +
        "Exports folder. If the cut changes first, Claude must ask again.",
    ),
    el(
      "div",
      { className: "tools" },
      el("button", { onclick: () => $("decide").close() }, "Not now"),
      el("button", { onclick: () => answer(false) }, "Decline"),
      el("button", { className: "main", onclick: () => answer(true) }, "Approve once"),
    ),
  );
  $("decide").showModal();
}

const version = ({ alternative, revision }) => `alternative ${alternative}, revision ${revision}`;

/** Which cut it is, with a picture of each shot. */
function cutFacts(outing, cut) {
  const named = (name) => name.replaceAll("_", " ");
  const facts = {
    Outing: outing.label ? `${outing.label}, ${day(outing.date)}` : day(outing.date),
    Cut: `${version(cut)}, ${count(cut.shots.length, "shot")}, ${cut.length.toFixed(1)} s`,
    Formats: cut.formats.map(named).join(", "),
    Look: cut.look ? named(cut.look) : "None",
    Vibe: cut.vibe ?? "None",
  };
  const rows = Object.entries(facts).flatMap(([name, value]) => [
    el("dt", {}, name),
    el("dd", {}, value),
  ]);
  const shots = cut.shots.map(({ file, clip }) =>
    el("li", {}, el("img", { src: `/thumbnail/${file}`, alt: "" }), clip ?? "Missing"),
  );
  return el("div", {}, el("dl", {}, ...rows), el("ol", { className: "shots" }, ...shots));
}
