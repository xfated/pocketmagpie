import { $, ask, askAndWait, count, day, drawAll, el, named, say, shownFolder, time, who } from "./common.js";

const LABELS = {
  vibe: "Vibe",
  formats: "Formats",
  length: "Length, in seconds",
  "song.start": "Start of the song, in seconds",
  "song.fade_out": "Fade out, in seconds",
  "song.downbeat_offset": "Move the bars, in beats",
  "pacing.low": "Change the shot in quiet parts every",
  "pacing.mid": "In medium parts every",
  "pacing.high": "In loud parts every",
  "pacing.max_seconds": "Longest shot, in seconds",
  slowmo_in: "Show slow motion in parts that are",
  "weights.quality": "How much quality counts, from 0 to 1",
  "weights.energy": "How much the fit with the music counts",
  "weights.variety": "How much variety counts",
  "weights.rating": "How much your stars count",
  hero_shots: "Shots for the strong moments",
  must_include: "Shots to include",
  exclude: "Shots to leave out",
  min_rating: "Fewest stars of a shot, from 1 to 5",
  "framing.default_mode": "Fill a format of another shape, or fit the whole picture with bars",
  "look.preset": "Look (own LUTs can be set with pmag luts)",
  "look.strength": "Strength of the look, from 0 to 1",
  colour_match: "Even out light and white balance between shots, from 0 to 1",
  "presets.defaults.formats": "Formats, unless the project has its own",
  "presets.defaults.fps": "Pictures per second, for the cuts",
};
const PACES = ["1 beat", "2 beats", "3 beats", "1 bar", ...[2, 3, 4, 5, 6, 7, 8].map((n) => `${n} bars`)];
const PARTS = { low: "quiet", mid: "medium", high: "loud" };
const LOOKS = ["", "muted_film", "warm_film"];
const PROFILES = ["auto", "normal", "hdr", "dlog", "dlog2"];

export async function refresh() {
  const found = await ask("/api/details");
  if (!found) return false;
  const { footage, settings, project, storage, vibes } = found;
  const formats = found.formats.error ? [] : found.formats;
  const cameras = Object.keys(footage.cameras ?? {});
  const cards = [
    { name: "Footage", ...footage, make: "footage" },
    project.error
      ? { name: "Project", ...project }
      : { ...project, ...project.saved, formats, vibes, make: "project" },
    { name: "Settings of this folder", ...settings, cameras, make: "settings" },
    { name: "Storage", ...(storage.error ? storage : { sizes: storage }), make: "storage" },
  ];
  drawAll($("saved"), cards, (card) => [
    el("h2", {}, card.name),
    ...(card.error ? [el("p", { className: "failed" }, card.error)] : MAKE[card.make](card)),
  ]);
  return true;
}

const MAKE = {
  footage({ kinds, cameras, seconds, days, duplicates, missing }) {
    const found = Object.entries(kinds).map(([kind, number]) =>
      kind === "audio" ? `${number} audio` : count(number, kind),
    );
    if (!found.length) {
      return [el("p", {}, "Nothing yet. In a terminal: ", el("code", {}, "pmag scan"))];
    }
    return [
      facts({
        Files: found.join(", "),
        Length: `${(seconds / 60).toFixed(1)} minutes of video`,
        Days: [...new Set(days)].map(day).join(" to ") || "Unknown",
        Cameras: Object.entries(cameras).map(([name, number]) => `${name} (${number})`).join(", ") || "Unknown",
        Duplicates: duplicates ? `${duplicates}, which are ignored` : "None",
        Missing: missing ? `${count(missing, "file")} that ${missing === 1 ? "was" : "were"} here before` : "None",
      }),
    ];
  },

  project(project) {
    const { clips, song, cut, settings, formats, vibes, history, warnings } = project;
    const save = (changes) => change("/api/set", { changes });
    const choices = {
      vibe: ["", ...vibes],
      formats,
      slowmo_in: Object.keys(PARTS),
      "framing.default_mode": ["fill", "fit"],
      "look.preset": LOOKS,
      "pacing.low": PACES,
      "pacing.mid": PACES,
      "pacing.high": PACES,
    };
    return [
      el(
        "p",
        { className: "quiet" },
        [
          count(clips, "clip"),
          song ? "has a song" : "no song yet",
          cut ? `alternative ${cut.alternative}, revision ${cut.revision}` : "not cut yet",
        ]
          .filter(Boolean)
          .join(" · "),
      ),
      ...[warnings.error ?? warnings].flat().map((text) => el("p", { className: "quiet" }, text)),
      el(
        "details",
        {},
        el("summary", {}, "Settings"),
        el(
          "p",
          { className: "quiet" },
          "A vibe fills in the pacing, the weights, the look and the fade when you save. If there is a cut, " +
            "saving makes a new revision. Without a format, the folder's own is used. Put commas between shots.",
        ),
        form("", settings, choices, save),
        vibeForm(),
      ),
      history.length > 0 &&
        el("details", {}, el("summary", {}, `History (${history.length})`), table(history, cut)),
    ];
  },

  settings({ cameras, colour_profiles, presets }) {
    const each = (value, saved) => ({ ...Object.fromEntries(cameras.map((camera) => [camera, value])), ...saved });
    const profiles = each("auto", { unknown: "auto", ...colour_profiles });
    const { defaults, ...quality } = presets;
    const withChoices = (format) => ({ size: null, mode: null, ...format });
    quality.formats = Object.fromEntries(Object.entries(presets.formats).map(([name, format]) => [name, withChoices(format)]));
    const save = (changes) => change("/api/set-folder", { changes });
    const modeChoices = ["", "fill", "fit"];
    const modeOfEachFormat = Object.keys(presets.formats).map((name) => [`presets.formats.${name}.mode`, modeChoices]);
    const choices = {
      "presets.defaults.formats": Object.keys(presets.formats),
      ...Object.fromEntries(modeOfEachFormat),
    };
    return [
      el("h3", {}, "New reels"),
      form("", { presets: { defaults } }, choices, save),
      el("h3", {}, "Camera colours"),
      el(
        "p",
        { className: "quiet" },
        "How each camera records colour. Auto goes by what the file says. Set it for log, which looks grey and flat. A conversion LUT of your own works too: add it with pmag luts. " +
          "The playable copies of that camera are then made again.",
      ),
      form(
        "",
        { colour_profiles: profiles },
        Object.fromEntries(Object.keys(profiles).map((camera) => [`colour_profiles.${camera}`, PROFILES])),
        save,
      ),
      el(
        "details",
        {},
        el("summary", {}, "Sizes and quality"),
        el("p", { className: "quiet" }, "Empty a field to undo this folder's own value."),
        form("", { presets: quality }, choices, save),
      ),
    ];
  },

  storage: ({ sizes }) => [
    facts(
      Object.fromEntries(
        Object.entries({
          "Playable copies": sizes.proxies,
          Cache: sizes.cache,
          Drafts: sizes.renders,
          "Finals, in Exports": sizes.Exports,
        }).map(([name, bytes]) => [name, size(bytes)]),
      ),
    ),
  ],
};

const size = (bytes) =>
  bytes < 1e9 ? `${(bytes / 1e6).toFixed(1)} MB` : `${(bytes / 1e9).toFixed(1)} GB`;

const facts = (rows) =>
  el("dl", {}, ...Object.entries(rows).flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]));

const change = (path, details) => askAndWait(path, { folder: shownFolder(), ...details });

async function send(path, details, done) {
  if (!(await change(path, details))) return;
  if (await refresh()) say(done);
}

const typed = new Map();

function form(place, values, choices, save) {
  const inputs = fields(values).map(([name, value]) => field(place, name, value, choices[name]));
  const onsubmit = async (event) => {
    event.preventDefault();
    const changes = inputs.filter(({ old, read }) => read() !== old).map(({ name, read }) => `${name}=${read() || "null"}`);
    if (!changes.length) return say("Nothing was changed.");
    const card = event.target.closest("section");
    if (!(await save(changes))) return;
    for (const { key } of inputs) typed.delete(key);
    card.drawn = null;
    if (await refresh()) say("Saved the settings.");
  };
  return el(
    "form",
    { className: "settings", onsubmit },
    ...inputs.map(({ shown }) => shown),
    el("button", { className: "main" }, "Save"),
  );
}

const fields = (values, place = "") =>
  Object.entries(values).flatMap(([name, value]) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? fields(value, `${place}${name}.`)
      : [[place + name, value]],
  );

function field(place, name, value, options) {
  const plain = named(name.replace(/^(presets\.formats|presets|colour_profiles)\./, "").replaceAll(".", ", "));
  const label = LABELS[name] ?? plain;
  if (name.endsWith("formats") || name === "slowmo_in") {
    const boxes = options.map((option) =>
      el("input", { type: "checkbox", value: option, checked: value?.includes(option) }),
    );
    const read = () => boxes.filter((box) => box.checked).map((box) => box.value).join(",");
    const write = (text) => boxes.forEach((box) => (box.checked = text.split(",").includes(box.value)));
    const all = boxes.map((box) => el("label", {}, box, ` ${PARTS[box.value] ?? named(box.value)}`));
    return kept(place, name, read, write, el("fieldset", {}, el("legend", {}, label), ...all));
  }
  const input = options
    ? el("select", {}, ...options.map((option) => el("option", { value: option }, named(option) || "None")))
    : el("input", typeof value === "number" ? { type: "number", step: "any" } : {});
  input.value = value ?? "";
  return kept(place, name, () => input.value, (text) => (input.value = text), el("label", {}, label, input));
}

function kept(place, name, read, write, shown) {
  const key = `${place} ${name}`;
  const old = read();
  if (typed.has(key)) write(typed.get(key));
  shown.addEventListener("input", () => (read() === old ? typed.delete(key) : typed.set(key, read())));
  return { key, name, old, read, shown };
}

function vibeForm() {
  const name = el("input", { required: true, pattern: "[a-z0-9_]+", title: "a-z, 0-9 and _ only" });
  const onsubmit = (event) => {
    event.preventDefault();
    send("/api/save-vibe", { name: name.value }, "Saved the vibe. Every folder can use it now.");
  };
  return el(
    "form",
    { className: "work", onsubmit },
    el("label", {}, "Keep the saved pacing, weights, look and fade as a vibe named ", name),
    el("button", {}, "Save as vibe"),
  );
}

function table(history, cut) {
  const rows = history.map(({ at, actor, command, alternative, revision }) => {
    const here = cut?.alternative === alternative && cut.revision === revision;
    const name = `${alternative}, ${revision}`;
    const restore = () =>
      send("/api/restore", { alternative, revision }, `Went back to alternative ${name}.`);
    return el(
      "tr",
      {},
      el("td", {}, `${day(new Date(at).toLocaleDateString("sv"))}, ${time(at)}`),
      el("td", {}, who(actor)),
      el("td", {}, el("code", {}, command)),
      el("td", {}, name),
      el("td", {}, here ? "Current" : el("button", { onclick: restore, ariaLabel: `Restore ${name}` }, "Restore")),
    );
  });
  return el("table", {}, ...rows);
}
