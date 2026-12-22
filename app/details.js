import { $, ask, count, day, drawAll, el, named, time, who } from "./common.js";

const CHANGE_HINT = "To change these, ask Claude in a comment, or use pmag set and pmag set-folder in a terminal.";

const LABELS = {
  vibe: "Vibe",
  formats: "Formats",
  length: "Length, in seconds",
  "song.start": "Start of the song, in seconds",
  "song.delay": "Silence before the song, in seconds",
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

export async function refresh() {
  const found = await ask("/api/details");
  if (!found) return false;
  const { footage, settings, project, storage } = found;
  const cards = [
    { name: "Footage", ...footage, make: "footage" },
    project.error
      ? { name: "Project", ...project }
      : { ...project, ...project.saved, make: "project" },
    { name: "Settings of this folder", ...settings, make: "settings" },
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
    const { clips, song, cut, settings, history, warnings } = project;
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
        el("p", { className: "quiet" }, CHANGE_HINT),
        values(settings),
      ),
      history.length > 0 &&
        el("details", {}, el("summary", {}, `History (${history.length})`), table(history, cut)),
    ];
  },

  settings({ colour_profiles, presets }) {
    const { defaults, ...quality } = presets;
    return [
      el("p", { className: "quiet" }, CHANGE_HINT),
      el("h3", {}, "New reels"),
      values({ presets: { defaults } }),
      el("h3", {}, "Camera colours"),
      Object.keys(colour_profiles).length
        ? values({ colour_profiles })
        : el("p", { className: "quiet" }, "Every camera goes by what its files say."),
      el("details", {}, el("summary", {}, "Sizes and quality"), values({ presets: quality })),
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

const fields = (rows, place = "") =>
  Object.entries(rows).flatMap(([name, value]) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? fields(value, `${place}${name}.`)
      : [[place + name, value]],
  );

const label = (name) => {
  if (LABELS[name]) return LABELS[name];
  const parts = name.replace(/^(presets\.formats|presets|colour_profiles)\./, "").split(".");
  return [...parts.slice(0, -1), named(parts.at(-1))].join(", ");
};

const shown = (value) =>
  Array.isArray(value)
    ? value.join(", ") || "None"
    : value === null || value === undefined || value === ""
      ? "None"
      : String(value);

const values = (rows) => facts(Object.fromEntries(fields(rows).map(([name, value]) => [label(name), shown(value)])));

function table(history, cut) {
  const head = el(
    "tr",
    {},
    ...["When", "Who", "What", "Alternative, revision", "State"].map((text) => el("th", {}, text)),
  );
  const rows = history.map(({ at, actor, command, alternative, revision }) => {
    const here = cut?.alternative === alternative && cut.revision === revision;
    const name = `${alternative}, ${revision}`;
    return el(
      "tr",
      {},
      el("td", {}, `${day(new Date(at).toLocaleDateString("sv"))}, ${time(at)}`),
      el("td", {}, who(actor)),
      el("td", {}, el("code", {}, command)),
      el("td", {}, name),
      el("td", {}, here ? "Current" : "Earlier"),
    );
  });
  return el("table", {}, el("thead", {}, head), el("tbody", {}, ...rows));
}
