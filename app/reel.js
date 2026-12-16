/** What several screens show of a reel: its progress and its cut. */

import { $, ask, count, day, el, named, say, shownFolder, time } from "./common.js";

export function work({ id, jobs, clips, ours }) {
  const job = jobs.find(({ state }) => state === "running");
  const making = !job && clips.ready < clips.total;
  const text = job
    ? `Rendering the ${job.step} since ${time(job.at)}`
    : making
      ? `Making playable copies: ${clips.ready} of ${clips.total} ready`
      : "Looking at the clips";
  const stop = () => ask("/api/stop", { folder: shownFolder(), outing: id });
  return el(
    "div",
    { className: "work" },
    el("label", {}, text, el("progress", making ? { value: clips.ready, max: clips.total } : {})),
    ours
      ? el("button", { onclick: stop }, "Stop")
      : el("span", { className: "quiet" }, "Started outside the app"),
  );
}

/** Offer to make the copies that the app plays and a render needs. */
export function copies({ id, clips }) {
  const left = clips.total - clips.ready;
  if (!left) return null;
  const make = async ({ target }) => {
    target.disabled = true;
    say("");
    const result = await ask("/api/proxies", { folder: shownFolder(), outing: id });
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

/** Render the current cut: a draft, or with what was confirmed, the final. */
export async function renderCut({ id }, confirmed) {
  say("");
  const result = await ask("/api/render", { folder: shownFolder(), outing: id, confirmed });
  if (result) say([`The ${confirmed ? "final" : "draft"} is ready.`, ...result.warnings].join(" "));
}

/** Ask before making a final of the cut that is shown. */
export function exportFinal(outing) {
  confirmCut(
    outing,
    "This makes a new file in the Exports folder, in full quality. It can take a few " +
      "minutes. You can't edit this outing until it is done.",
    { "Render final": () => renderCut(outing, outing.cut.inputs) },
  );
}

export function play(source) {
  $("player").querySelector("video").src = source;
  $("player").showModal();
}

/** Show the cut, and do what is chosen for exactly that cut, even if it changes meanwhile. */
export function confirmCut(outing, note, choices) {
  const choose = (choice) => {
    $("decide").close();
    choice?.();
  };
  const draft = outing.videos.find(({ final, current }) => current && !final);
  const buttons = Object.entries(choices).map(([name, choice], n, all) =>
    el("button", { className: n === all.length - 1 ? "main" : "", onclick: () => choose(choice) }, name),
  );
  const shown = el(
    "div",
    {},
    el("h2", {}, "Render the final video?"),
    cutFacts(outing),
    draft &&
      el("button", { onclick: () => play(`/made/${encodeURIComponent(draft.name)}`) }, "Play the draft of this cut"),
    outing.steps.assemble.status === "stale" &&
      el("p", { className: "failed" }, "Settings or clips changed after this cut was made."),
    el("p", { className: "quiet" }, note),
    el("div", { className: "tools" }, el("button", { onclick: () => choose() }, "Not now"), ...buttons),
  );
  $("decide").replaceChildren(shown);
  $("decide").showModal();
}

export const version = ({ alternative, revision }) => `alternative ${alternative}, revision ${revision}`;

/** Which cut it is, with a picture of each shot. */
function cutFacts(outing) {
  const { cut } = outing;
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
  const shots = cut.shots.map(({ file, clip, at }) => {
    const still = { src: `/video/${file}#t=${at}`, preload: "metadata", muted: true };
    return el("li", {}, el("video", still), clip ?? "Missing");
  });
  return el("div", {}, el("dl", {}, ...rows), el("ol", { className: "shots" }, ...shots));
}
