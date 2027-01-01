import { $, answerOf, ask, button, change, draw, el, icon, inShownPlace, longDate, madeVideo, picture, posterOf, refreshNow, say, shapeName, whileBusy } from "./common.js";
import { changesWaiting, readScenes } from "./changes.js";
import { draftTitle } from "./drafts.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { WITH_BARS, isUnderWay, newestMade } from "./steps.js";
import { askToSave, isSavingDraft, lastFinalId, wasStopped } from "./watch-head.js";

const ratios = new Map();
let latest = 0;
let films = [];
let trouble = "";
let unsaved = null;
let newestFinished = null;
let hasDraftFile = false;
let isChangedSince = false;
let featured = null;
let finalUnderWay = false;
let renderUnderWay = false;
let saving = false;
let saveTaken = false;
let stopAsked = null;

export async function refresh() {
  const mine = ++latest;
  const [project, status] = await Promise.all([ask("/api/project"), ask("/api/status")]);
  if (!project || !status) return false;
  const videos = Array.isArray(project.videos) ? project.videos : [];
  const finals = videos.filter(({ final }) => final);
  finals.forEach(measure);
  const newest = newestMade(videos);
  const scenes = newest ? await readScenes() : null;
  if (mine !== latest) return true;
  films = titledFilms(finals);
  newestFinished = newest?.final ? newest.name : null;
  hasDraftFile = videos.some(({ final }) => !final);
  isChangedSince = Boolean(newestFinished && scenes && changesWaiting(scenes));
  unsaved = scenes && !newest.final ? { name: newest.name, number: scenes.next_draft - 1, current: newest.current } : null;
  finalUnderWay = isUnderWay(status.project, "final");
  renderUnderWay = finalUnderWay || isUnderWay(status.project, "draft");
  saveTaken = (saving || isSavingDraft()) && status.project.stoppable;
  trouble = project.videos.error ?? "";
  drawShelf();
  const playing = films.find((film) => openedSheet() === `video:${film.name}`);
  if (playing) play(playing);
  return true;
}

function drawShelf() {
  const making = saving || isSavingDraft() || finalUnderWay;
  const canStop = finalUnderWay || saveTaken;
  const top = films.find(({ name }) => name === newestFinished);
  const older = films.filter((film) => film !== top);
  const toBeSaved = making ? null : unsaved;
  const wasOnMakingCard = $("finished-making")?.contains(document.activeElement);
  draw($("finished"), { films, making, canStop, trouble, unsaved, newestFinished, hasDraftFile, isChangedSince }, () => [
    making && beingMade(canStop),
    toBeSaved && toSave(toBeSaved),
    top && featuredCard(top),
    trouble && el("p", { className: "warning" }, trouble),
    (older.length > 0 || (!top && !toBeSaved)) &&
      el(
        "div",
        {},
        el(
          top || toBeSaved || making ? "h2" : "h1",
          {},
          top ? "Your other finished videos" : "Every video you’ve finished",
        ),
        el("p", { className: "soft" }, "A new one never replaces an old one."),
      ),
    older.length > 0 && el("ul", { className: "shelf" }, ...older.map(shelved)),
    !films.length && !unsaved && !making && !trouble && nothingYet(),
  ]);
  if (top) sizeToRatio($("finished-player"), top.ratio);
  if (wasOnMakingCard && !making) $("finished-title")?.focus({ preventScroll: true });
  holdWhileBusy();
}

function featuredCard(film) {
  if (featured?.name !== film.name) featured = { name: film.name, parts: finishedParts(film, "finished") };
  return el(
    "section",
    { className: "featured" },
    el("h1", { id: "finished-title", tabIndex: -1 }, "Your video is finished"),
    el("p", { className: "soft" }, [film.title, film.fits].filter(Boolean).join(". ")),
    isChangedSince &&
      el(
        "p",
        {},
        "This is without the changes that are waiting. ",
        el("a", { className: "link", href: "#watch", id: "finished-see-draft" }, hasDraftFile ? "See your draft" : "Make a draft"),
      ),
    ...featured.parts,
  );
}

function measure({ name }) {
  if (ratios.has(name)) return;
  ratios.set(name, null);
  const poster = new Image();
  poster.onload = () => {
    ratios.set(name, poster.naturalWidth / poster.naturalHeight);
    refreshNow();
  };
  poster.src = posterOf(name);
}

function titledFilms(finals) {
  const titled = finals.map(({ name, format, at }) => {
    const { shape, fits } = described(format);
    return { name, at, fits, ratio: ratios.get(name), title: `${shape}, ${longDate(at)}` };
  });
  return titled.map((film) => {
    if (titled.filter(({ title }) => title === film.title).length < 2) return film;
    const time = new Date(film.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    return { ...film, title: `${film.title}, ${time}` };
  });
}

const FITS = { Wide: "For a TV or a laptop", Upright: "For a phone", Portrait: "For a feed", Square: "For a feed" };

function described(format) {
  const plain = format.replace(WITH_BARS, "");
  const shape = shapeName(plain);
  if (plain === format) return { shape, fits: FITS[shape] };
  return { shape: `${ratioWords(plain)}, black bars`, fits: SHAPE_WORDS[plain]?.[2] ?? FITS[shape] };
}

const shelved = (film) =>
  el(
    "li",
    {},
    el(
      "button",
      { type: "button", id: `film-${film.name}`, onclick: () => play(film) },
      el("span", { className: film.ratio < 1 ? "frame upright" : "frame" }, picture(posterOf(film.name)), icon("play")),
      el("b", {}, film.title),
      el("span", { className: "soft small" }, film.fits),
    ),
  );

function sizeToRatio(video, ratio) {
  if (!ratio) return;
  video.style.aspectRatio = ratio;
  video.style.width = `min(100%, calc(${ratio} * var(--tall, 58vh)))`;
}

function finishedParts(film, place, playsAtOnce = false) {
  const video = el("video", {
    id: `${place}-player`,
    src: madeVideo(film.name),
    poster: posterOf(film.name),
    controls: true,
    autoplay: playsAtOnce,
    preload: playsAtOnce ? "auto" : "none",
    playsInline: true,
    className: "finished-video",
  });
  sizeToRatio(video, film.ratio);
  const reveal = async () => {
    if (await ask("/api/reveal", { name: film.name })) say("Shown in Finder.");
  };
  const shapes = el("div", { className: "shapes" });
  offerShapes(shapes, film, place);
  return [
    video,
    el(
      "div",
      { className: "row finished-actions" },
      button("go", "Show it in Finder", reveal, { id: `${place}-reveal` }),
      button("plain", "Change something", () => (location.hash = "#watch"), { id: `${place}-change` }),
    ),
    shapes,
  ];
}

function play(film) {
  $("finished-player")?.pause();
  openSheet(`video:${film.name}`, film.title, film.name, () => finishedParts(film, "sheet", true));
}

const SHAPE_WORDS = {
  landscape_4k: ["16:9", "YouTube, TV", "For YouTube or a TV"],
  landscape_1080: ["16:9", "YouTube, TV", "For YouTube or a TV"],
  landscape_3x2: ["3:2", "camera photos", "For posting with camera photos"],
  landscape_4x3: ["4:3", "iPhone photos, retro look", "For posting with iPhone photos"],
  square: ["1:1", "square", "For a square post"],
  reels_vertical: ["9:16", "TikTok, Reels, Shorts", "For TikTok, Reels and Shorts"],
  feed_portrait: ["4:5", "Instagram posts", "For Instagram posts"],
  portrait_3x4: ["3:4", "iPhone photos", "For posting with upright iPhone photos"],
  portrait_2x3: ["2:3", "camera photos, Pinterest", "For Pinterest, or posting with camera photos"],
};

const ratioWords = (format) => SHAPE_WORDS[format]?.[0] ?? shapeName(format);
const wordsFor = ({ format }) => SHAPE_WORDS[format]?.slice(0, 2).join(" ") ?? shapeName(format);
const pixels = ({ width, height }) => `${width} × ${height}`;

function onePerSize(shapes) {
  const taken = new Set(shapes.filter(({ file }) => file).map(pixels));
  return shapes.filter((shape) => {
    const size = pixels(shape);
    if (taken.has(size)) return false;
    taken.add(size);
    return true;
  });
}

async function offerShapes(place, film, idStart) {
  const found = await ask(`/api/black-bars/${encodeURIComponent(film.name)}`);
  const offered = onePerSize(found?.shapes ?? []);
  if (!offered.length) return;
  const option = (shape) => {
    const isTwice = offered.filter((each) => wordsFor(each) === wordsFor(shape)).length > 1;
    return el("option", { value: shape.format }, isTwice ? `${wordsFor(shape)}, ${pixels(shape)}` : wordsFor(shape));
  };
  const isUpright = ({ width, height }) => height > width;
  const upright = offered.filter(isUpright);
  const select = el(
    "select",
    { ariaLabel: "Shape", id: `${idStart}-shape` },
    ...offered.filter((each) => !isUpright(each)).map(option),
    upright.length && el("optgroup", { label: "More shapes" }, ...upright.map(option)),
  );
  const bars = el("p");
  const size = el("p", { className: "soft small" });
  const tell = () => {
    const chosen = offered.find(({ format }) => format === select.value);
    bars.textContent = `The whole picture stays, with black ${chosen.black}.`;
    size.textContent = `${pixels(chosen)} pixels`;
  };
  select.onchange = tell;
  tell();
  const save = button("plain save-shape", "Save this shape", () => saveWithBars(film.name, select.value), {
    id: `${idStart}-save-shape`,
  });
  place.replaceChildren(
    el("h3", {}, "Save it in another shape"),
    bars,
    el("div", { className: "row" }, select, save),
    size,
    el("p", { className: "shape-busy soft small" }, "You can save it once the video being made is ready."),
  );
  holdWhileBusy();
}

function showTheSaving() {
  drawShelf();
  $("finished-making")?.focus();
}

function holdWhileBusy() {
  const busy = saving || renderUnderWay;
  for (const save of document.querySelectorAll(".save-shape")) save.disabled = busy;
  for (const why of document.querySelectorAll(".shape-busy")) why.hidden = !busy;
}

async function saveWithBars(name, format) {
  closeSheet();
  say("");
  saving = true;
  stopAsked = null;
  showTheSaving();
  const earlier = await lastFinalId();
  const { result, error } = await answerOf("/api/black-bars", inShownPlace({ name, format }));
  saving = saveTaken = finalUnderWay = renderUnderWay = false;
  if (result) featured = null;
  drawShelf();
  if (result) say(`Saved in ${ratioWords(format)}, with black bars. It’s here with your finished videos.`);
  else if ((await stopAsked) || (await wasStopped(earlier))) say("Stopped. Nothing was saved.");
  else say(error, true);
  refreshNow();
}

function beingMade(canStop) {
  const stop = ({ target }) =>
    whileBusy([target], async () => {
      stopAsked = change("/api/stop");
      await stopAsked;
    });
  return el(
    "section",
    { id: "finished-making", className: "making", tabIndex: -1 },
    el(
      "div",
      {},
      el("h3", {}, "Your video is being made"),
      el("p", {}, "It can take a few minutes. It shows up here when it’s ready."),
    ),
    button("plain", "Stop", stop, { id: "finished-stop", disabled: !canStop }),
  );
}

const toSave = ({ name, number, current }) =>
  el(
    "div",
    { className: "nothing to-save" },
    picture(posterOf(name)),
    el("h1", {}, current ? `${draftTitle({ number })} is ready to save.` : "When your draft looks right, save it here."),
    current
      ? button("go", "Save this video", () => askToSave(showTheSaving), { id: "finished-save" })
      : el("a", { className: "link", href: "#watch" }, "Go to your draft"),
  );

const nothingYet = () =>
  el(
    "div",
    { className: "nothing" },
    el("p", {}, "Nothing finished yet. Once a draft looks right, save it here."),
    el("a", { className: "go", href: "#watch" }, "Go to Draft"),
  );
