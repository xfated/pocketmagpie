import { $, ask, askAndWait, count, draw, el, icon, inShownPlace, named, refreshNow, say } from "./common.js";
import { closeSheet, openedSheet, openSheet } from "./sheet.js";

export function showTrack(track) {
  const name = track?.count > 1 ? track.name : "";
  draw($("track"), name, () => [name && trackButton(name)]);
}

const trackButton = (name) =>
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
      { id: `track-${track.id}`, type: "button", ariaCurrent: track.current ? "true" : null, onclick: () => (track.current ? closeSheet() : switchTo(track)) },
      el("span", {}, el("b", {}, track.name), el("small", {}, about(track))),
    ),
  );

const NOTE = "track-note";

async function changeTrack(path, change) {
  if (document.body.inert) return;
  const changed = await askAndWait(path, inShownPlace(change));
  if (changed?.note) sessionStorage.setItem(NOTE, changed.note);
  return changed;
}

export function sayTrackNote() {
  say(sessionStorage.getItem(NOTE) ?? "");
  sessionStorage.removeItem(NOTE);
}

async function switchTo(track) {
  if (await changeTrack("/api/tracks/switch", { name: track.name })) refreshNow();
  else if (openedSheet() === "tracks") openTracks();
}

async function start(nameBox, copy) {
  say("Starting the new track.");
  if (!(await changeTrack("/api/tracks/new", { name: nameBox.value, copy }))) return nameBox.focus();
  location.hash = "#home";
  refreshNow();
}

export async function openTracks() {
  const found = await ask("/api/tracks");
  if (!found) return;
  const name = el("input", { id: "new-track", placeholder: "Like “Grand and scenic”", ariaLabel: "Name of the new track", autocomplete: "off", required: true });
  const copy = el("input", { type: "checkbox" });
  const onsubmit = (event) => {
    event.preventDefault();
    start(name, copy.checked);
  };
  openSheet("tracks", "Tracks", found.tracks, () => [
    el("p", {}, "Each track is a video of its own from the same clips, with its own inspo, song, ideas and drafts."),
    el("ul", { className: "list tracks" }, ...found.tracks.map(row)),
    el(
      "form",
      { className: "more", onsubmit },
      el("h3", {}, "Make another video"),
      el("div", { className: "say" }, name, el("button", { className: "go" }, "Start")),
      el("label", { className: "check-row" }, copy, "Begin with a copy of the one you’re on"),
    ),
    el("p", { className: "soft small" }, "To rename or remove a track, ask Claude."),
  ]);
}
