const $ = (id) => document.getElementById(id);
const UNGROUPED = { id: "ungrouped", label: "Ungrouped" };
let shown; // The outings on the screen, as the server sent them.

/** Make an element. Text is never read as HTML, so file names can't do anything. */
function el(tag, props, ...children) {
  const made = Object.assign(document.createElement(tag), props);
  made.append(...children.filter(Boolean));
  return made;
}

function say(text, failed = false) {
  $("message").textContent = text;
  $("message").classList.toggle("failed", failed);
}

/** Ask the server. If it can't do it, show its explanation and return nothing. */
async function ask(path, change) {
  document.body.inert = true;
  try {
    const options = change && { method: "POST", body: JSON.stringify(change) };
    const answer = await fetch(path, options);
    const unexpected = "Something went wrong. The terminal that runs pmag app says why.";
    const result = await answer.json().catch(() => ({ error: unexpected }));
    if (answer.ok) return result;
    say(result.error, true);
  } catch {
    say("The app isn't running. Fix: pmag app, then reload this page.", true);
  } finally {
    document.body.inert = false;
  }
}

async function change(name, details, done) {
  const { version } = shown;
  const result = await ask(`/api/outings/${name}`, { version, ...details });
  if (result) {
    show(result);
    say(done);
  } else {
    await refresh();
  }
}

async function refresh() {
  const result = await ask("/api/outings");
  if (result) show(result);
}

function show(result) {
  shown = result;
  $("folder").textContent = result.folder;
  $("outings").hidden = false;
  const { outings, ungrouped, duplicates, preview } = result;
  $("preview").hidden = !preview;
  $("scan").disabled = preview;
  $("regroup").hidden = !outings.length && !ungrouped.length;
  $("regroup").gap.value = result.gap_hours;
  const sections = outings.map(outingSection);
  if (ungrouped.length) {
    const cards = ungrouped.map((file) => card(file));
    const why = "Not near any outing, or without a capture time.";
    sections.push(section("Ungrouped", count(ungrouped), why, [], cards));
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

const title = (outing) => outing.label || day(outing.date);
const day = (date) =>
  new Date(`${date}T12:00`).toLocaleDateString("en", {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
// For menus and messages. Two outings can have the same day or the same label.
const fullTitle = (outing) =>
  outing === UNGROUPED
    ? outing.label
    : [title(outing), outing.label ? day(outing.date) : outing.files.map(clock).find(Boolean)]
        .filter(Boolean)
        .join(", ");
const count = (files) => `${files.length} ${files.length === 1 ? "file" : "files"}`;
// The time on the camera's own clock, so not converted to this Mac's time zone.
const clock = (file) => file.taken?.slice(11, 16);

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
    {},
    el(
      "div",
      { className: "heading" },
      el("h2", {}, name),
      el("span", { className: "facts" }, facts),
      ...tools,
    ),
    note && el("p", { className: "facts" }, note),
    el("div", { className: "cards" }, ...cards),
  );
}

function outingSection(outing) {
  const { files, label, date } = outing;
  const facts = [label && day(date), span(files), count(files)];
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
  const result = await ask("/api/scan", {});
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

$("choose").addEventListener("click", async () => {
  say("Choose a folder in the dialog.");
  const result = await ask("/api/folder/choose", {});
  if (result) await start(result);
});

async function start(result) {
  say("");
  $("folder").textContent = result.folder ?? "No folder is open";
  $("outings").hidden = true;
  if (result.folder) await refresh();
}

const result = await ask("/api/folder");
if (result) await start(result);
