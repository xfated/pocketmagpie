import { $, ask, button, change, draw, el, icon, longDate, madeVideo, picture, post, posterOf, refreshNow, say, shapeName, WITH_BARS, whileBusy } from "./common.js";
import { closeSheet, openSheet, openedSheet } from "./sheet.js";
import { wasStopped } from "./watch-head.js";

const UNDER_WAY = ["queued", "running"];
const ratios = new Map();
let latest = 0;

export async function refresh() {
  const mine = ++latest;
  const [project, status] = await Promise.all([ask("/api/project"), ask("/api/status")]);
  if (!project || !status) return false;
  const videos = Array.isArray(project.videos) ? project.videos : [];
  const finals = videos.filter(({ final }) => final);
  finals.forEach(measure);
  if (mine !== latest) return true;
  const films = titledFilms(finals);
  const job = status.project.jobs.find(({ step }) => step === "final");
  const making = UNDER_WAY.includes(job?.state);
  const trouble = project.videos.error ?? "";
  draw($("finished"), { films, making, trouble }, () => [
    el(
      "div",
      {},
      el("h1", {}, "Every video you’ve finished"),
      el("p", { className: "soft" }, "A new one never replaces an old one."),
    ),
    making && beingMade(),
    trouble && el("p", { className: "warning" }, trouble),
    films.length ? el("ul", { className: "shelf" }, ...films.map(shelved)) : !making && !trouble && nothingYet(),
  ]);
  const playing = films.find((film) => openedSheet() === `video:${film.name}`);
  if (playing) play(playing);
  return true;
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
    const shape = shapeName(format);
    const fits = FITS[shapeName(format.replace(WITH_BARS, ""))];
    return { name, at, fits, ratio: ratios.get(name), title: `${shape}, ${longDate(at)}` };
  });
  return titled.map((film) => {
    if (titled.filter(({ title }) => title === film.title).length < 2) return film;
    const time = new Date(film.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    return { ...film, title: `${film.title}, ${time}` };
  });
}

const FITS = { Wide: "For a TV or a laptop", Upright: "For a phone", Portrait: "For a feed", Square: "For a feed" };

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

function play(film) {
  openSheet(`video:${film.name}`, film.title, film.name, () => {
    const video = el("video", {
      src: madeVideo(film.name),
      poster: posterOf(film.name),
      controls: true,
      autoplay: true,
      playsInline: true,
      className: "finished-video",
    });
    if (film.ratio) {
      video.style.aspectRatio = film.ratio;
      video.style.width = `min(100%, ${film.ratio * 58}vh)`;
    }
    const reveal = async () => {
      if (await ask("/api/reveal", { name: film.name })) say("Shown in Finder.");
    };
    const shapes = el("div", { className: "shapes" });
    offerShapes(shapes, film);
    return [
      video,
      el(
        "div",
        { className: "row" },
        button("go", "Show it in Finder", reveal),
        button("plain", "Change something", () => (location.hash = "#watch")),
      ),
      shapes,
    ];
  });
}

const SHAPE_WORDS = {
  landscape_4k: "16:9 YouTube, TV",
  landscape_1080: "16:9 YouTube, TV",
  landscape_3x2: "3:2 camera photos",
  landscape_4x3: "4:3 iPhone photos, retro look",
  square: "1:1 square",
  reels_vertical: "9:16 TikTok, Reels, Shorts",
  feed_portrait: "4:5 Instagram posts",
  portrait_3x4: "3:4 iPhone photos",
  portrait_2x3: "2:3 camera photos, Pinterest",
};

async function offerShapes(place, film) {
  const found = await ask(`/api/black-bars/${encodeURIComponent(film.name)}`);
  const offered = found?.shapes.filter(({ file }) => !file) ?? [];
  if (!offered.length) return;
  const option = ({ format, width, height }) =>
    el("option", { value: format }, `${SHAPE_WORDS[format] ?? shapeName(format)}, ${width} × ${height}`);
  const isUpright = ({ width, height }) => height > width;
  const upright = offered.filter(isUpright);
  const select = el(
    "select",
    { id: "shape-with-bars" },
    ...offered.filter((each) => !isUpright(each)).map(option),
    upright.length && el("optgroup", { label: "More shapes" }, ...upright.map(option)),
  );
  const note = el("p", { className: "soft small" });
  const tell = () => {
    const { black } = offered.find(({ format }) => format === select.value);
    note.textContent = `Whole, with black bars. Looks like this video, with black ${black}.`;
  };
  select.onchange = tell;
  tell();
  place.replaceChildren(
    el("h3", {}, "Save it in another shape"),
    el("label", { htmlFor: select.id }, "Shape"),
    select,
    note,
    button("plain", "Save this shape", () => saveWithBars(film.name, select.value)),
  );
}

async function saveWithBars(name, format) {
  closeSheet();
  if (await post("/api/black-bars", { name, format })) say("Saved. It’s here with your finished videos.");
  else if (await wasStopped()) say("Stopped. Nothing was saved.");
  refreshNow();
}

function beingMade() {
  const stop = ({ target }) => whileBusy([target], () => change("/api/stop"));
  return el(
    "section",
    { className: "making" },
    el(
      "div",
      {},
      el("h3", {}, "Your video is being made"),
      el("p", {}, "It can take a few minutes. It shows up here when it’s ready."),
    ),
    button("plain", "Stop", stop, { id: "finished-stop" }),
  );
}

const nothingYet = () =>
  el(
    "div",
    { className: "nothing" },
    el("p", {}, "Nothing finished yet. When a draft looks right, save it on Watch and it lands here."),
    el("a", { className: "go", href: "#watch" }, "Go to Watch"),
  );
