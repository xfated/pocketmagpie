import { $, answerOf, ask, askAndWait, button, clock, draw, el, icon, inShownPlace, refreshNow, say, whileBusy } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";

const NAME_LENGTH = 60;
let opened = null;
let listed = [];
let section = null;
let problem = "";
const deletedSaid = el("p", { id: "used-deleted", role: "status" });

function sayProblem(text) {
  problem = text;
  say(text, true);
}

function forgetProblem() {
  if (problem && $("message").textContent === problem) say("");
  problem = "";
}

export async function listUsed() {
  const { result, error } = await answerOf("/api/songs/used");
  if (error) sayProblem(error);
  else forgetProblem();
  return result?.songs;
}

window.addEventListener("hashchange", () => (deletedSaid.textContent = ""));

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
      deletedSaid,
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
    deletedSaid,
  ];
}

function openSong(song) {
  deletedSaid.textContent = "";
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
    if (!saved) return save.focus();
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
      button("go", "Delete", async ({ target }) => {
        await whileBusy([target], () => remove(song));
        target.focus();
      }),
      button("plain", "Keep it", () => redrawSong(song, { asking: false }, "used-delete"), { id: "used-keep" }),
    ),
  );
}

async function remove(song) {
  const at = listed.findIndex(({ id }) => id === song.id);
  const beside = listed[at + 1] ?? listed[at - 1];
  if (!(await ask("/api/songs/used/remove", { id: song.id }))) return;
  const left = await listUsed();
  closeSheet();
  say("");
  if (left) showUsed(section, left, !document.body.classList.contains("no-folder"));
  deletedSaid.textContent = `“${song.title}” is deleted.`;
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
  const play = button("arrow", "", () => (audio.error || audio.paused ? start() : audio.pause()));
  const show = (word, name) => {
    play.ariaLabel = `${word} ${song.title}`;
    play.replaceChildren(icon(name));
  };
  show("Play", "play");
  const drop = () => {
    const beside = row.nextElementSibling ?? row.previousElementSibling;
    row.remove();
    if (!rows.children.length) rows.previousElementSibling.remove();
    say(`“${song.title}” was deleted.`);
    (beside ?? rows.closest("dialog")).querySelector("button").focus();
  };
  const start = async () => {
    if (audio.error) audio.load();
    try {
      await audio.play();
    } catch (error) {
      if (error.name === "AbortError") return;
      if (await isGone(song)) return drop();
      sayProblem(`“${song.title}” couldn’t be played. Press play to try again.`);
    }
  };
  audio.onplay = () => {
    forgetProblem();
    for (const each of rows.querySelectorAll("audio")) if (each !== audio) each.pause();
    show("Pause", "pause");
  };
  audio.onpause = () => show("Play", "play");
  audio.onerror = audio.onpause;
  const use = async () => {
    say("Taking the song.");
    if (await askAndWait("/api/song/used", inShownPlace({ id: song.id }))) return taken(song);
    if (await isGone(song)) drop();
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
    button(
      "plain",
      "Use this",
      async ({ target }) => {
        await whileBusy([target], use);
        target.focus();
      },
      { ariaLabel: `Use this: ${song.title}` },
    ),
    audio,
  );
  return row;
}
