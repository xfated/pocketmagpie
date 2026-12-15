/** The Outings screen: which clips belong together. */

import { $, askAndWait, clock, count, day, el, say, title } from "./common.js";

const UNGROUPED = { id: "ungrouped", label: "Ungrouped" };
let shown; // The outings on the screen, as the server sent them.

async function change(name, details, done) {
  const { version } = shown;
  const result = await askAndWait(`/api/outings/${name}`, { version, ...details });
  if (result) {
    show(result);
    say(done);
  } else {
    await refresh();
  }
}

export async function refresh() {
  const result = await askAndWait("/api/outings");
  if (result) show(result);
  return Boolean(result);
}

function show(result) {
  shown = result;
  const { outings, ungrouped, duplicates, preview } = result;
  $("preview").hidden = !preview;
  $("scan").disabled = preview;
  $("regroup").hidden = !outings.length && !ungrouped.length;
  $("regroup").gap.value = result.gap_hours;
  const sections = outings.map(outingSection);
  if (ungrouped.length) {
    const cards = ungrouped.map((file) => card(file));
    const why = "Not near any outing, or without a capture time.";
    sections.push(section("Ungrouped", count(ungrouped.length, "file"), why, [], cards));
  }
  if (duplicates.length) {
    const rows = duplicates.map(({ path, of }) => el("li", {}, `${path} (same as ${of})`));
    const title = `Ignored duplicates (${duplicates.length})`;
    sections.push(
      el("details", {}, el("summary", {}, title), el("ul", {}, ...rows)),
    );
  }
  if (!sections.length) {
    sections.push(el("p", {}, "No clips yet. Use “Find new clips” to look for them."));
  }
  $("groups").replaceChildren(...sections);
}

// For menus and messages. Two outings can have the same day or the same label.
const fullTitle = (outing) =>
  outing === UNGROUPED
    ? outing.label
    : [title(outing), outing.label ? day(outing.date) : outing.files.map(clock).find(Boolean)]
        .filter(Boolean)
        .join(", ");
/** The first and the last time, with the last day if it is another one. */
function span(files) {
  const timed = files.filter((file) => file.taken);
  const [first, last] = [timed[0], timed.at(-1)];
  if (!first || first.taken === last.taken) return first && clock(first);
  const [from, to] = [first, last].map((file) => file.taken.slice(0, 10));
  return `${clock(first)} – ${from === to ? "" : `${day(to)}, `}${clock(last)}`;
}

function section(name, facts, note, tools, cards) {
  return el(
    "section",
    { className: "card" },
    el(
      "div",
      { className: "heading" },
      el("h2", {}, name),
      el("span", { className: "quiet" }, facts),
      ...tools,
    ),
    note && el("p", { className: "quiet" }, note),
    el("div", { className: "cards" }, ...cards),
  );
}

function outingSection(outing) {
  const { files, label, date } = outing;
  const facts = [label && day(date), span(files), count(files.length, "file")];
  const others = shown.outings.filter((other) => other !== outing);
  const tools = shown.preview
    ? []
    : [
        el("button", { onclick: (event) => rename(event.target, outing) }, "Rename"),
        others.length &&
          picker("Merge into…", others, (other) =>
            change(
              "merge",
              { outing: other.id, others: [outing.id] },
              `Merged ${fullTitle(outing)} into ${fullTitle(other)}.`,
            ),
          ),
      ];
  const cards = files.map((file, place) => card(file, outing, place));
  return section(title(outing), facts.filter(Boolean).join(" · "), "", tools, cards);
}

/** Replace the heading with a form until the new name is saved or cancelled. */
function rename(button, outing) {
  const heading = button.parentElement;
  const before = [...heading.children];
  const cancel = () => {
    heading.replaceChildren(...before);
    button.focus();
  };
  const input = el("input", {
    value: outing.label,
    placeholder: title(outing),
    required: true,
    maxLength: 80,
    ariaLabel: "New name",
    onkeydown: ({ key }) => {
      if (key === "Escape") cancel();
    },
  });
  const save = (event) => {
    event.preventDefault();
    const label = input.value.trim();
    if (label) change("rename", { outing: outing.id, label }, `Renamed to ${label}.`);
  };
  heading.replaceChildren(
    el(
      "form",
      { onsubmit: save },
      input,
      el("button", {}, "Save"),
      el("button", { type: "button", onclick: cancel }, "Cancel"),
    ),
  );
  input.select();
}

/** A menu that does something with the chosen outing. */
function picker(label, outings, choose) {
  const options = outings.map((outing) => el("option", {}, fullTitle(outing)));
  const first = el("option", { disabled: true, selected: true }, label);
  return el(
    "select",
    { ariaLabel: label, onchange: (event) => choose(outings[event.target.selectedIndex - 1]) },
    first,
    ...options,
  );
}

function card(file, outing, place) {
  const name = file.clip ?? file.path; // Photos have no clip id.
  const targets = shown.outings.filter((other) => other !== outing);
  if (outing) targets.push(UNGROUPED);
  const move = (to) =>
    change("move", { file: file.id, outing: to.id }, `Moved ${name} to ${fullTitle(to)}.`);
  const split = () =>
    change("split", { outing: outing.id, file: file.id }, `Started a new outing at ${name}.`);
  const facts = [file.clip, clock(file), file.duration && length(file.duration)];
  return el(
    "article",
    {},
    picture(file),
    el("div", {}, facts.filter(Boolean).join(" · ")),
    el("div", { className: "path", title: file.path }, file.path),
    file.missing && el("div", { className: "failed" }, "Missing from the folder"),
    !shown.preview &&
      el(
        "div",
        { className: "actions" },
        targets.length && picker("Move to…", targets, move),
        place > 0 &&
          el("button", { onclick: split, title: "Start a new outing here" }, "Split here"),
      ),
  );
}

const length = (seconds) =>
  `${Math.floor(Math.round(seconds) / 60)}:${String(Math.round(seconds) % 60).padStart(2, "0")}`;

function picture(file) {
  const label = file.duration ? "No picture" : "Photo";
  const image =
    file.duration &&
    el("img", {
      src: `/thumbnail/${file.id}`,
      loading: "lazy",
      alt: "",
      onerror: (event) => event.target.replaceWith(label),
    });
  if (!file.playable) return el("div", { className: "picture" }, image || label);
  const play = () => {
    $("player").querySelector("video").src = `/video/${file.id}`;
    $("player").showModal();
  };
  const props = { className: "picture", onclick: play, ariaLabel: `Play ${file.clip}` };
  return el("button", props, image);
}

$("player").addEventListener("close", () => {
  $("player").querySelector("video").removeAttribute("src");
  $("player").querySelector("video").load(); // Stops the download.
});

$("scan").addEventListener("click", async () => {
  say("Reading the files. This can take a few minutes the first time.");
  const result = await askAndWait("/api/scan", {});
  if (!result) return;
  show(result);
  const { videos, photos, new: added, missing, unreadable } = result.scan;
  const problems = Object.entries(unreadable).map(([path, why]) => `${path} (${why})`);
  say(
    `${videos} videos and ${photos} photos: ${added} new, ${missing} missing.` +
      (problems.length ? ` Can't be read, so skipped: ${problems.join(", ")}.` : ""),
    problems.length > 0,
  );
});

$("regroup").addEventListener("submit", (event) => {
  event.preventDefault();
  change("regroup", { gap_hours: $("regroup").gap.valueAsNumber, keep: false }, "");
});
$("keep").addEventListener("click", () =>
  // The gap of the preview, because the field may have changed since.
  change("regroup", { gap_hours: shown.gap_hours, keep: true }, "Saved the new grouping."),
);
$("cancel").addEventListener("click", refresh);
