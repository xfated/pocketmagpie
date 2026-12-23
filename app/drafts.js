import { ask, button, clock, count, el, named, picture, post, refreshNow } from "./common.js";
import { closeSheet, openedSheet, openSheet } from "./sheet.js";

let listed = null;
let shape = null;
const typed = new Map();

const SHAPES = [
  [/^landscape/, "Wide"],
  [/vertical/, "Upright"],
  [/portrait/, "Portrait"],
  [/^square/, "Square"],
];

const shapeName = (format) => SHAPES.find(([rule]) => rule.test(format))?.[1] ?? named(format);

function shapeNames(formats) {
  const names = formats.map(shapeName);
  return formats.map((format, n) =>
    names.indexOf(names[n]) === names.lastIndexOf(names[n]) ? names[n] : `${names[n]} (${named(format)})`,
  );
}

export const draftTitle = (draft) => (draft.number ? `Draft ${draft.number}` : "Draft");

function newestOfEach(drafts) {
  const seen = new Set();
  return drafts.filter(({ number, name, format }) => {
    const key = `${number ?? name} ${format}`;
    return !seen.has(key) && seen.add(key);
  });
}

function said({ changed, open_notes }) {
  const notes = open_notes ? count(open_notes, "open note") : "No open notes";
  return changed ? `${changed.replace(/[.\s]+$/, "")}. ${notes}` : notes;
}

export function openDrafts(state) {
  listed = state;
  shape = state.shown.format;
  openSheet("drafts", "Every draft", ...draftList());
}

export function refreshDrafts(state) {
  if (openedSheet() !== "drafts") return;
  listed = state;
  openSheet("drafts", "Every draft", ...draftList());
}

function draftList() {
  const { drafts, shown, versions, onOpen } = listed;
  const formats = [...new Set(drafts.map(({ format }) => format))];
  if (!formats.includes(shape)) shape = shown.format;
  const mine = newestOfEach(drafts).filter(({ format }) => format === shape);
  const make = () => {
    const names = shapeNames(formats);
    const pick = (format) => {
      shape = format;
      openSheet("drafts", "Every draft", ...draftList());
    };
    const row = (draft) => {
      const open = () => {
        closeSheet();
        onOpen(draft.name);
      };
      const chosen = button("", "", open, { id: `watch-draft-${draft.name}` });
      if (draft.name === shown.name) chosen.ariaCurrent = "true";
      chosen.append(
        picture(`/poster/${encodeURIComponent(draft.name)}`),
        el("span", {}, el("b", {}, draftTitle(draft)), el("small", {}, said(draft))),
      );
      return el("li", {}, chosen);
    };
    return [
      formats.length > 1 &&
        el(
          "div",
          { className: "seg watch-shapes" },
          ...formats.map((format, n) =>
            button("", names[n], () => pick(format), {
              id: `watch-shape-${format}`,
              ariaPressed: String(format === shape),
            }),
          ),
        ),
      el("ul", { className: "list" }, ...mine.map(row)),
      versions.length > 0 && button("link", "Two versions to choose from", openVersions),
      el("a", { className: "link", href: "#ideas" }, "Ideas for other videos"),
    ];
  };
  return [[mine, formats, shape, shown.name, versions.length], make];
}

export async function loadVersions() {
  const found = await ask("/api/pitches");
  const all = (found?.tracks ?? []).flatMap(({ variants }) => variants);
  return all.sort((one, other) => Boolean(one.picked) - Boolean(other.picked) || other.id - one.id);
}

function openVersions() {
  const versions = listed.versions;
  openSheet("versions", "Which do you like more?", versions.map(({ id }) => id), () => versions.map(version));
}

function version({ id, differs, sides, picked, why }) {
  const words = el("input", {
    ariaLabel: "Why, if you like",
    placeholder: "Why? You can leave this empty",
    maxLength: 600,
    autocomplete: "off",
    value: typed.get(id) ?? why ?? "",
    oninput: () => typed.set(id, words.value),
  });
  const buttons = [];
  let chosen = picked;
  const press = () =>
    buttons.forEach((each, n) => {
      each.ariaPressed = String(chosen === n + 1);
      each.textContent = chosen === n + 1 ? "Picked" : "Pick this one";
    });
  const pick = async (side) => {
    if (!(await post("/api/variant/pick", { id, side, why: words.value }))) return;
    typed.delete(id);
    chosen = side;
    press();
    refreshNow();
  };
  const half = ({ draft, does }, n) => {
    buttons[n] = button("chip", "", () => pick(n + 1));
    const source = draft && `/made/${encodeURIComponent(draft.name)}`;
    return el(
      "div",
      {},
      source
        ? el("video", { src: source, controls: true, playsInline: true, preload: "metadata" })
        : el("p", { className: "soft" }, "This video was cleaned away."),
      el("p", {}, does),
      buttons[n],
    );
  };
  const made = el(
    "section",
    { className: "watch-version" },
    el("p", { className: "soft" }, `What's different: ${differs}`),
    el("div", { className: "pair" }, ...sides.map(half)),
    el("div", { className: "say" }, words),
  );
  press();
  return made;
}

export async function openSave(onSave) {
  const [status, project] = await Promise.all([ask("/api/status"), ask("/api/project")]);
  const cut = status?.project?.cut;
  if (!cut || !project) return;
  const finished = status.project.videos.filter(({ final }) => final).length;
  const song = project.song?.kept ?? project.song?.from_reference;
  const stale = status.project.steps.assemble.status === "stale";
  const facts = [
    ["Video", `${count(cut.shots.length, "shot")}, ${clock(cut.length)}`],
    ["Shape", shapeNames(cut.formats).join(", ")],
    ["Look", cut.look ? named(cut.look) : "None"],
    ["Song", project.song ? named(song ?? "Your song") : "None"],
  ];
  const save = () => {
    closeSheet();
    onSave(cut.inputs);
  };
  openSheet("save", "Save this one?", [cut, project.song, finished, stale], () => [
    el(
      "p",
      {},
      "Your computer makes it in full quality, which takes a few minutes. You can't edit until it is done.",
      finished ? ` It joins your ${count(finished, "other finished video")}.` : "",
    ),
    el("dl", { className: "facts" }, ...facts.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)])),
    el(
      "ol",
      { className: "watch-shots" },
      ...cut.shots.map(({ file, clip, at }) =>
        el("li", {}, clip === null ? "Missing" : picture(`/still/${file}?at=${at}`)),
      ),
    ),
    stale && el("p", { className: "watch-warn" }, "Settings or clips changed after this video was put together."),
    button("go", "Save it", save),
  ]);
}

const KEYS = [
  ["Space", "Play or pause"],
  ["← →", "Back or forward one beat"],
  [", .", "Back or forward one frame"],
  ["[ ]", "Previous or next shot"],
  ["F", "Frame by frame on or off"],
  ["R", "Hold to see your inspo over the draft"],
  ["C", "Write a note"],
  ["X", "Take this shot out"],
  ["K", "Keep this bit"],
  ["Esc", "Leave the note box"],
  ["?", "This list"],
];

export const openKeys = () =>
  openSheet("keys", "Shortcuts", KEYS, () => [
    el("dl", { className: "watch-keys" }, ...KEYS.flatMap(([key, does]) => [el("dt", {}, el("kbd", {}, key)), el("dd", {}, does)])),
  ]);

