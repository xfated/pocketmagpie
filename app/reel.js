import { $, ask, askAndWait, count, day, el, named, say, shownFolder, time } from "./common.js";

export function work({ jobs, clips, ours }) {
  const job = jobs.find(({ state }) => state === "running");
  const making = !job && clips.ready < clips.total;
  const text = job
    ? `Rendering the ${job.step} since ${time(job.at)}`
    : making
      ? `Making playable copies: ${clips.ready} of ${clips.total} ready`
      : "Looking at the clips";
  const stop = () => ask("/api/stop", { folder: shownFolder() });
  return el(
    "div",
    { className: "work" },
    el("label", {}, text, el("progress", making ? { value: clips.ready, max: clips.total } : {})),
    ours
      ? el("button", { onclick: stop }, "Stop")
      : el("span", { className: "quiet" }, "Started outside the app"),
  );
}

export function copies({ clips }) {
  const left = clips.total - clips.ready;
  if (!left) return null;
  const make = async ({ target }) => {
    target.disabled = true;
    say("");
    const result = await ask("/api/proxies", { folder: shownFolder() });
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

export async function renderCut(confirmed) {
  say("");
  const result = await ask("/api/render", { folder: shownFolder(), confirmed });
  if (result) say([`The ${confirmed ? "final" : "draft"} is ready.`, ...result.warnings].join(" "));
}

export function exportFinal(project) {
  confirmCut(
    project,
    "This makes a new file in the Exports folder, in full quality. It can take a few " +
      "minutes. You can't edit this project until it is done.",
    { "Render final": () => renderCut(project.cut.inputs) },
  );
}

export const videoList = (videos) => el("ul", { className: "videos" }, ...videos.map(videoRow));

function videoRow({ name, format, revision, final, current, at }) {
  const reveal = () => askAndWait("/api/reveal", { name });
  return el(
    "li",
    {},
    el("span", { className: `who ${final ? "final" : ""}` }, final ? "Final" : "Draft"),
    el("b", {}, named(format)),
    el("span", { className: "quiet" }, `revision ${revision}, ${day(at.slice(0, 10))}, ${time(at)}${cutNote(final, current)}`),
    el("span", { className: "path", title: name }, name),
    el("button", { onclick: () => play(`/made/${encodeURIComponent(name)}`), ariaLabel: `Play ${name}` }, "Play"),
    el("button", { onclick: reveal }, "Reveal in Finder"),
  );
}

const cutNote = (final, current) => (final ? (current ? ", current cut" : ", earlier cut") : "");

export function finalList(finals) {
  if (!finals.length) return null;
  const title = finals.length > 1 ? "Final videos" : "Final video";
  return el("div", { className: "finals" }, el("h3", {}, title), videoList(finals));
}

export function newestFinalOfEachFormat(newestFirst) {
  const shown = new Set();
  return newestFirst.filter(({ final, format }) => {
    if (!final || shown.has(format)) return false;
    shown.add(format);
    return true;
  });
}

export function play(source) {
  $("player").querySelector("video").src = source;
  $("player").showModal();
}

export function confirmCut(project, note, choices) {
  const choose = (choice) => {
    $("decide").close();
    choice?.();
  };
  const draft = project.videos.find(({ final, current }) => current && !final);
  const buttons = Object.entries(choices).map(([name, choice], n, all) =>
    el("button", { className: n === all.length - 1 ? "main" : "", onclick: () => choose(choice) }, name),
  );
  const shown = el(
    "div",
    {},
    el("h2", {}, "Render the final video?"),
    cutFacts(project),
    draft &&
      el("button", { onclick: () => play(`/made/${encodeURIComponent(draft.name)}`) }, "Play the draft of this cut"),
    project.steps.assemble.status === "stale" &&
      el("p", { className: "failed" }, "Settings or clips changed after this cut was made."),
    el("p", { className: "quiet" }, note),
    el("div", { className: "tools" }, el("button", { onclick: () => choose() }, "Not now"), ...buttons),
  );
  $("decide").replaceChildren(shown);
  $("decide").showModal();
}

export const version = ({ alternative, revision }) => `alternative ${alternative}, revision ${revision}`;

function cutFacts({ cut }) {
  const facts = {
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
