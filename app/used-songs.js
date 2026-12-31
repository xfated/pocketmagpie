import { $, answerOf, ask, button, clock, draw, el, icon, inShownPlace, refreshNow, say, whileBusy } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";

const NAME_LENGTH = 60;
let opened = null;
let listed = [];
let section = null;

export const listUsed = async () => (await ask("/api/songs/used"))?.songs;

const soundOf = (song) => `/used-song/${encodeURIComponent(song.id)}`;

const lengthAndPlace = ({ seconds, from }) => [clock(seconds), from.project, from.workflow].filter(Boolean).join(" · ");

export function showUsed(place, songs, hasTrip) {
  section = place;
  if (!songs) {
    if (!place.drawn) {
      draw(place, "not loaded", () => [
        el("p", { className: "soft" }, "Your songs couldn’t be loaded. PocketMagpie tries again by itself."),
      ]);
    }
    return;
  }
  listed = songs;
  draw(place, [songs, hasTrip], () => songList(songs, hasTrip));
  refreshSheet(songs);
}

function songList(songs, hasTrip) {
  if (!songs.length) {
    return [
      el(
        "p",
        { className: "soft" },
        "A song shows up here once a draft uses it. We save only the part that the video plays.",
      ),
    ];
  }
  const useAgain = hasTrip ? "Use one again: press Ask Claude, then + beside Ask for a change. " : "";
  return [
    el("p", { className: "soft" }, `${useAgain}We save only the part your video plays.`),
    el(
      "ul",
      { className: "list" },
      ...songs.map((song) =>
        el(
          "li",
          {},
          el(
            "button",
            { type: "button", id: `used-${song.id}`, onclick: () => openSong(song) },
            el("span", { className: "thumb" }, icon("play")),
            el("span", {}, el("b", {}, song.title), el("small", {}, lengthAndPlace(song))),
          ),
        ),
      ),
    ),
  ];
}

function openSong(song) {
  const words = el("input", {
    id: "used-name",
    value: song.title,
    maxLength: NAME_LENGTH,
    required: true,
    autocomplete: "off",
  });
  const audio = el("audio", { src: soundOf(song), controls: true, autoplay: true, ariaLabel: song.title });
  opened = { name: `used:${song.id}`, words, audio, asking: false, renaming: false };
  drawSong(song);
}

function drawSong(song) {
  const { audio, asking, renaming } = opened;
  openSheet(opened.name, song.title, [song, asking, renaming], () => [
    el("p", { className: "soft small" }, lengthAndPlace(song)),
    audio,
    song.description && el("p", {}, song.description),
    song.tags.length && el("p", { className: "soft small" }, song.tags.join(", ")),
    renaming && renameForm(song),
    asking ? deleteQuestion(song) : !renaming && actions(song),
  ]);
}

function redrawSong(song, changes, focused) {
  Object.assign(opened, changes);
  drawSong(song);
  $(focused).focus();
}

const actions = (song) =>
  el(
    "div",
    { className: "row quiet-actions" },
    button("link", "Rename", () => redrawSong(song, { renaming: true }, "used-name"), { id: "used-rename" }),
    button("link", "Delete", () => redrawSong(song, { asking: true }, "used-keep"), { id: "used-delete" }),
  );

function renameForm(song) {
  const { words } = opened;
  const save = el("button", { className: "go" }, "Save");
  const onsubmit = async (event) => {
    event.preventDefault();
    const name = words.value.trim();
    if (!name) return words.focus();
    const saved = await whileBusy([save], () => ask("/api/songs/used/rename", { id: song.id, name }));
    if (!saved) return;
    say("");
    closeSheet();
    refreshNow();
  };
  return el(
    "form",
    { className: "more", onsubmit },
    el("label", { htmlFor: "used-name" }, "Name"),
    el("div", { className: "say" }, words),
    el("div", { className: "row" }, save),
  );
}

function deleteQuestion(song) {
  return el(
    "div",
    { className: "guess" },
    el("p", {}, "Delete this song? Videos and drafts that use it keep it."),
    el(
      "div",
      { className: "row" },
      button("go", "Delete", ({ target }) => whileBusy([target], () => remove(song))),
      button("plain", "Keep it", () => redrawSong(song, { asking: false }, "used-delete"), { id: "used-keep" }),
    ),
  );
}

async function remove(song) {
  const at = listed.findIndex(({ id }) => id === song.id);
  const beside = [listed[at + 1], listed[at - 1]].find(Boolean);
  if (!(await ask("/api/songs/used/remove", { id: song.id }))) return;
  const left = await listUsed();
  closeSheet();
  say(`“${song.title}” is deleted.`);
  if (left) showUsed(section, left, Boolean(section.closest("body:not(.no-folder)")));
  ($(`used-${beside?.id}`) ?? section.closest("details").querySelector("summary")).focus();
  refreshNow();
}

function refreshSheet(songs) {
  const name = openedSheet();
  if (!name || name !== opened?.name) return;
  const song = songs.find(({ id }) => name === `used:${id}`);
  if (song) drawSong(song);
  else closeSheet();
}

async function isGone(song) {
  const now = await listUsed();
  return Boolean(now) && !now.some(({ id }) => id === song.id);
}

export function openPick(songs, taken) {
  const rows = el("ul", { className: "lines" });
  rows.append(...songs.map((song) => pickRow(song, rows, taken)));
  openSheet("used-songs", "A song you’ve used", null, () => [
    el("p", { className: "soft" }, "These are the parts your videos played. For a longer video, add the whole song."),
    rows,
  ]);
  rows.querySelector("button").focus({ preventScroll: true });
}

function pickRow(song, rows, taken) {
  const audio = el("audio", { src: soundOf(song), preload: "none" });
  const play = button("arrow", "", () => (audio.paused ? start() : audio.pause()));
  const show = (word, name) => {
    play.ariaLabel = `${word} ${song.title}`;
    play.replaceChildren(icon(name));
  };
  show("Play", "play");
  const drop = () => {
    const beside = row.nextElementSibling ?? row.previousElementSibling;
    row.remove();
    say(`“${song.title}” was deleted.`);
    (beside ?? rows.closest("dialog")).querySelector("button").focus();
  };
  const start = async () => {
    try {
      await audio.play();
    } catch (error) {
      if (error.name !== "AbortError" && (await isGone(song))) drop();
    }
  };
  audio.onplay = () => {
    for (const each of rows.querySelectorAll("audio")) if (each !== audio) each.pause();
    show("Pause", "pause");
  };
  audio.onpause = () => show("Play", "play");
  const use = async () => {
    say("Taking the song.");
    document.body.inert = true;
    const { result, error } = await answerOf("/api/song/used", inShownPlace({ id: song.id }));
    document.body.inert = false;
    if (result) return taken(song);
    if (await isGone(song)) return drop();
    say(error, true);
  };
  const row = el(
    "li",
    { className: "used" },
    play,
    el(
      "div",
      {},
      el("b", {}, song.title),
      el("small", { className: "soft" }, lengthAndPlace(song)),
      song.description && el("small", { className: "one-line" }, song.description),
    ),
    button("plain", "Use this", ({ target }) => whileBusy([target], use), { ariaLabel: `Use this: ${song.title}` }),
    audio,
  );
  return row;
}
