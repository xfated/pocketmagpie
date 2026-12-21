import { $, ask, draw, el, why } from "./common.js";
import { copies, exportFinal, finalList, renderCut, version, videoList, work } from "./reel.js";

export async function refresh() {
  const found = await ask("/api/status");
  if (!found) return false;
  const { project } = found;
  const made = project.cut || project.videos.length;
  draw($("made"), project, () => [
    made
      ? el("section", { className: "card" }, ...reelCard(project))
      : el("p", { className: "card" }, "No reel is cut yet. Home shows the next step."),
  ]);
  return true;
}

function reelCard(project) {
  const { name, cut, clips, videos, jobs } = project;
  const finals = videos.filter(({ final }) => final);
  const drafts = videos.filter(({ final }) => !final);
  const now = drafts.filter(({ current }) => current);
  const old = drafts.filter(({ current }) => !current);
  const failed = jobs.filter(({ state }) => state === "failed");
  return [
    el(
      "div",
      { className: "heading" },
      el("h2", {}, name),
      el("span", { className: "quiet" }, cut ? version(cut) : ""),
    ),
    ...(clips.working ? [work(project)] : [cut && make(project), copies(project)]),
    ...failed.map((job) =>
      el("p", { className: "failed" }, `The last ${job.step} failed: ${why(job.reason)}`),
    ),
    finals.length && finalList("Final videos", finals),
    el("h3", {}, "Drafts"),
    now.length ? videoList(now) : el("p", { className: "quiet" }, "No draft of the current cut yet."),
    old.length && el("details", {}, el("summary", {}, `Earlier drafts (${old.length})`), videoList(old)),
  ];
}

function make(project) {
  const draft = async ({ target }) => {
    target.disabled = true;
    await renderCut(null);
    target.disabled = false;
  };
  return el(
    "div",
    { className: "work" },
    el("button", { onclick: draft }, "Render draft"),
    el("button", { className: "main", onclick: () => exportFinal(project) }, "Render final…"),
  );
}
