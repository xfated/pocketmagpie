/** The Exports screen: the videos of each reel, and making new ones. */

import { $, ask, askAndWait, day, draw, drawAll, el, named, say, shownFolder, time, title, why } from "./common.js";
import { confirmCut, copies, play, version, work } from "./reel.js";

export async function refresh() {
  const found = await ask("/api/status");
  if (!found) return false;
  const reels = found.outings.filter(({ cut, videos }) => cut || videos.length);
  drawAll($("made"), reels, reelCard);
  draw($("others"), [found.others, reels.length], () => [
    !reels.length &&
      el("p", { className: "card" }, "No reel is cut yet. Home shows the next step for each outing."),
    found.others.length &&
      el(
        "details",
        {},
        el("summary", {}, `Videos of outings with another name now (${found.others.length})`),
        list(found.others),
      ),
  ]);
  return true;
}

function reelCard(outing) {
  const { label, date, cut, clips, videos, jobs } = outing;
  const now = videos.filter(({ current }) => current);
  const old = videos.filter(({ current }) => !current);
  const failed = jobs.filter(({ state }) => state === "failed");
  return [
    el(
      "div",
      { className: "heading" },
      el("h2", {}, title(outing)),
      el("span", { className: "quiet" }, [label && day(date), cut && version(cut)].filter(Boolean).join(" · ")),
    ),
    ...(clips.working ? [work(outing)] : [cut && make(outing), copies(outing)]),
    ...failed.map((job) =>
      el("p", { className: "failed" }, `The last ${job.step} failed: ${why(job.reason)}`),
    ),
    now.length ? list(now) : el("p", { className: "quiet" }, "No video of the current cut yet."),
    old.length &&
      el("details", {}, el("summary", {}, `Earlier videos (${old.length})`), list(old)),
  ];
}

function make(outing) {
  const render = async (confirmed, button) => {
    if (button) button.disabled = true;
    say("");
    const result = await ask("/api/render", {
      folder: shownFolder(),
      outing: outing.id,
      confirmed,
    });
    if (button) button.disabled = false;
    if (result) say([`The ${confirmed ? "final" : "draft"} is ready.`, ...result.warnings].join(" "));
  };
  const confirm = () =>
    confirmCut(
      outing,
      "This makes a new file in the Exports folder, in full quality. It can take a few " +
        "minutes. You can't edit this outing until it is done.",
      { "Render final": () => render(outing.cut.inputs) },
    );
  return el(
    "div",
    { className: "work" },
    el("button", { onclick: ({ target }) => render(null, target) }, "Render draft"),
    el("button", { className: "main", onclick: confirm }, "Render final…"),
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
