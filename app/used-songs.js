import { $, ask, askAndWait, button, clock, draw, el, icon, inShownPlace, refreshNow, say, whileBusy } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";

const NAME_LENGTH = 60;
let opened = null;

export const listUsed = async () => (await ask("/api/songs/used"))?.songs;

const player = (song, props) =>
  el("audio", { src: `/used-song/${encodeURIComponent(song.id)}`, controls: true, ariaLabel: song.title, ...props });

const lengthAndPlace = ({ seconds, from }) => [clock(seconds), from.project, from.workflow].filter(Boolean).join(" · ");

export function showUsed(place, songs) {
  draw(place, songs, () => [songList(songs)]);
  refreshSheet(songs);
}

function songList(songs) {
  if (!songs.length) {
    return el(
      "p",
      { className: "soft" },
      "A song shows up here once a draft uses it. We save only the part that the video plays.",
    );
  }
  return el(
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
  );
}

function openSong(song) {
  const words = el("input", {
    id: "used-name",
    value: song.title,
    maxLength: NAME_LENGTH,
    required: true,
    autocomplete: "off",
    ariaLabel: "Name",
  });
  opened = { name: `used:${song.id}`, words, audio: player(song, { autoplay: true }), asking: false };
  drawSong(song);
}

function drawSong(song) {
  const { audio, words, asking } = opened;
  const askToDelete = (asks) => {
    opened.asking = asks;
    drawSong(song);
    $(asks ? "used-keep" : "used-delete").focus();
  };
  const save = async (event) => {
    event.preventDefault();
    const name = words.value.trim();
    if (!name) return words.focus();
    if (await change("/api/songs/used/rename", { id: song.id, name })) closeSheet();
  };
  const remove = async () => {
    if (await change("/api/songs/used/remove", { id: song.id })) closeSheet();
  };
  openSheet(opened.name, song.title, [song, asking], () => [
    audio,
    song.description && el("p", {}, song.description),
    song.tags.length && el("p", { className: "soft small" }, song.tags.join(", ")),
    el("p", { className: "soft small" }, lengthAndPlace(song)),
    el(
      "form",
      { className: "more", onsubmit: save },
      el("div", { className: "say" }, words),
      el("div", { className: "row" }, el("button", { className: "go" }, "Save")),
    ),
    asking
      ? el(
          "div",
          { className: "guess" },
          el("p", {}, "Delete this song? Videos that use it keep it."),
          el(
            "div",
            { className: "row" },
            button("go", "Delete", remove),
            button("plain", "Keep it", () => askToDelete(false), { id: "used-keep" }),
          ),
        )
      : button("link", "Delete this song", () => askToDelete(true), { id: "used-delete" }),
  ]);
}

async function change(path, what) {
  if (!(await ask(path, what))) return false;
  say("");
  refreshNow();
  return true;
}

function refreshSheet(songs) {
  const name = openedSheet();
  if (!name || name !== opened?.name) return;
  const song = songs.find(({ id }) => name === `used:${id}`);
  if (song) drawSong(song);
  else closeSheet();
}

export function openPick(songs) {
  const use = async (song, target) => {
    say("Taking the song.");
    const done = await whileBusy([target], () => askAndWait("/api/song/used", inShownPlace({ id: song.id })));
    if (!done) return;
    closeSheet();
    say(`“${song.title}” is in use. It’s ${clock(song.seconds)} long. For a longer video, add the whole song.`);
    refreshNow();
  };
  const rows = el(
    "ul",
    { className: "lines" },
    ...songs.map((song) =>
      el(
        "li",
        { className: "used" },
        el("p", {}, el("b", {}, song.title), el("small", { className: "soft" }, ` ${lengthAndPlace(song)}`)),
        player(song, { preload: "none" }),
        button("plain", "Use this", ({ target }) => use(song, target), { id: `use-${song.id}` }),
      ),
    ),
  );
  const pauseTheOthers = ({ target }) => {
    for (const each of rows.querySelectorAll("audio")) if (each !== target) each.pause();
  };
  rows.addEventListener("play", pauseTheOthers, true);
  openSheet("used-songs", "A song you’ve used", null, () => [rows]);
}
