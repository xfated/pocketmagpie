import { $, ask, count, draw, el, icon, named, post, refreshNow } from "./common.js";
import { closeSheet, openSheet } from "./sheet.js";

export function showTrack(track) {
  const name = track?.count > 1 ? track.name : "";
  draw($("track"), name, () => [name && opener(name)]);
}

const opener = (name) =>
  el(
    "button",
    { id: "open-tracks", type: "button", className: "plain", onclick: openTracks, ariaLabel: `Track: ${name}`, title: name },
    el("span", {}, name),
    icon("fold"),
  );

const about = ({ drafts, song, reference }) =>
  [
    drafts ? count(drafts, "draft") : "No draft yet",
    song && `song: ${named(song)}`,
    reference && `inspo: ${named(reference)}`,
  ]
    .filter(Boolean)
    .join(", ");

const row = (track) =>
  el(
    "li",
    {},
    el(
      "button",
      { type: "button", ariaCurrent: track.current ? "true" : null, onclick: () => (track.current ? closeSheet() : open(track)) },
      el("span", {}, el("b", {}, track.name), el("small", {}, about(track))),
    ),
  );

async function open(track) {
  if (await post("/api/tracks/switch", { name: track.name })) refreshNow();
}

async function make(name, copy) {
  if (!(await post("/api/tracks/new", { name, copy }))) return;
  location.hash = "#home";
  refreshNow();
}

export async function openTracks() {
  const found = await ask("/api/tracks");
  if (!found) return;
  const name = el("input", { id: "track-name", placeholder: "Like “Grand and scenic”", ariaLabel: "Name of the new track", autocomplete: "off", required: true });
  const copy = el("input", { type: "checkbox" });
  const onsubmit = (event) => {
    event.preventDefault();
    make(name.value, copy.checked);
  };
  openSheet("tracks", "Tracks", found.tracks, () => [
    el("p", {}, "Each track is a video of its own from the same clips, with its own inspo, song, ideas and drafts."),
    el("ul", { className: "list tracks" }, ...found.tracks.map(row)),
    el(
      "form",
      { className: "more", onsubmit },
      el("h3", {}, "Start another"),
      el("div", { className: "say" }, name, el("button", { className: "go" }, "Start")),
      el("label", { className: "copy" }, copy, "Begin with a copy of the open track"),
    ),
    el("p", { className: "soft small" }, "To rename or remove a track, ask Claude."),
  ]);
}
