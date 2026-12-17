import { $, ask, askAndWait, day, draw, el, named, time, why } from "./common.js";
import { copies, exportFinal, play, renderCut, version, work } from "./reel.js";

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
  const now = videos.filter(({ current }) => current);
  const old = videos.filter(({ current }) => !current);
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
    now.length ? list(now) : el("p", { className: "quiet" }, "No video of the current cut yet."),
    old.length &&
      el("details", {}, el("summary", {}, `Earlier videos (${old.length})`), list(old)),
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

const list = (videos) => el("ul", { className: "videos" }, ...videos.map(video));

function video({ name, format, revision, final, at }) {
  const reveal = () => askAndWait("/api/reveal", { name });
  return el(
    "li",
    {},
    el("span", { className: `who ${final ? "final" : ""}` }, final ? "Final" : "Draft"),
    el("b", {}, named(format)),
    el("span", { className: "quiet" }, `revision ${revision}, ${day(at.slice(0, 10))}, ${time(at)}`),
    el("span", { className: "path", title: name }, name),
    el("button", { onclick: () => play(`/made/${encodeURIComponent(name)}`), ariaLabel: `Play ${name}` }, "Play"),
    el("button", { onclick: reveal }, "Reveal in Finder"),
  );
}
