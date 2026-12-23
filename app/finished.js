import { $, ask, button, change, draw, el, icon, picture, say, why } from "./common.js";
import { openSheet, openedSheet } from "./sheet.js";

const UNDER_WAY = ["queued", "running"];
const ratios = new Map();
let latest = 0;

export const longDate = (date) => {
  const when = new Date(date);
  const year = when.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
  return when.toLocaleDateString("en-GB", { day: "numeric", month: "long", year });
};

export function shapeOf(ratio) {
  if (!ratio) return "Video";
  if (ratio > 1.15) return "Wide";
  if (ratio < 0.7) return "Upright";
  return ratio < 0.87 ? "Tall" : "Square";
}

export function sheetProblem() {
  const place = $("sheet").querySelector(".more");
  if (!place) return;
  place.querySelector(".problem")?.remove();
  place.append(el("p", { className: "problem", role: "alert" }, $("message").textContent));
}

export async function refresh() {
  const mine = ++latest;
  const [project, status] = await Promise.all([ask("/api/project"), ask("/api/status")]);
  if (!project || !status) return false;
  const videos = Array.isArray(project.videos) ? project.videos : [];
  const finals = videos.filter(({ final }) => final);
  await Promise.all(finals.map(measure));
  if (mine !== latest) return true;
  const films = titledFilms(finals);
  const job = status.project.jobs.find(({ step }) => step === "final");
  const making = UNDER_WAY.includes(job?.state);
  const failure = job?.state === "failed" ? why(job.reason) : "";
  const trouble = project.videos.error ?? "";
  draw($("finished"), { films, making, failure, trouble }, () => [
    el(
      "div",
      {},
      el("h1", {}, "Every video you’ve finished"),
      el("p", { className: "soft" }, "A new one never replaces an old one."),
    ),
    making && beingMade(),
    failure && el("p", { className: "problem" }, `The last video couldn’t be made: ${failure}`),
    trouble && el("p", { className: "problem" }, trouble),
    films.length ? el("ul", { className: "shelf" }, ...films.map(shelved)) : !making && !trouble && nothingYet(),
  ]);
  const playing = films.find((film) => openedSheet() === `video:${film.name}`);
  if (playing) play(playing);
  return true;
}

async function measure({ name }) {
  if (ratios.has(name)) return;
  const poster = new Image();
  poster.src = `/poster/${encodeURIComponent(name)}`;
  const loaded = await poster.decode().then(
    () => true,
    () => false,
  );
  if (loaded) ratios.set(name, poster.naturalWidth / poster.naturalHeight);
}

function titledFilms(finals) {
  const titled = finals.map(({ name, at }) => {
    const ratio = ratios.get(name) ?? null;
    return { name, at, ratio, shape: shapeOf(ratio), title: `${shapeOf(ratio)}, ${longDate(at)}` };
  });
  return titled.map((film) => {
    if (titled.filter(({ title }) => title === film.title).length < 2) return film;
    const time = new Date(film.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    return { ...film, title: `${film.title}, ${time}` };
  });
}

const FITS = { Wide: "For a TV or a laptop", Upright: "For a phone", Tall: "For a feed", Square: "For a feed" };

const shelved = (film) =>
  el(
    "li",
    {},
    el(
      "button",
      { type: "button", id: `film-${film.name}`, onclick: () => play(film) },
      el("span", { className: "frame" }, picture(`/poster/${encodeURIComponent(film.name)}`), icon("play")),
      el("b", {}, film.title),
      el("span", { className: "soft small" }, FITS[film.shape]),
    ),
  );

function play(film) {
  openSheet(`video:${film.name}`, film.title, film.name, () => {
    const video = el("video", {
      src: `/made/${encodeURIComponent(film.name)}`,
      poster: `/poster/${encodeURIComponent(film.name)}`,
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
      if (await ask("/api/reveal", { name: film.name })) say("");
      else sheetProblem();
    };
    return [
      video,
      el(
        "div",
        { className: "row" },
        button("go", "Show it in Finder", reveal),
        button("plain", "Change something", () => (location.hash = "#watch")),
      ),
    ];
  });
}

function beingMade() {
  const stop = async ({ target }) => {
    target.disabled = true;
    if (!(await change("/api/stop"))) target.disabled = false;
  };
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
