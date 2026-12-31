import { $, button, el, prefersStillness, svg } from "./common.js";
import { wantExample, whenAnExampleArrives } from "./effect-examples.js";

const PLAYING_AT_ONCE = 4;
const SHOWN_FOR_A_TURN = 0.35;
const HEART =
  "M12 20.5C5 15.8 2.5 12.4 2.5 8.8 2.5 6 4.7 4 7.3 4c2 0 3.6 1.1 4.7 2.8C13.1 5.1 14.7 4 16.7 4c2.6 0 4.8 2 4.8 4.8 0 3.6-2.5 7-9.5 11.7z";
const THUMB_DOWN =
  "M10 15v4a3 3 0 0 0 3 3l4-9V2H5.7a2 2 0 0 0-2 1.7l-1.4 9a2 2 0 0 0 2 2.3zm7-13h2.7A2.3 2.3 0 0 1 22 4v7a2.3 2.3 0 0 1-2.3 2H17";

const shownEnough = new Set();
const videos = new Set();

export const idOf = (name) => name.toLowerCase().replace(/[^a-z0-9]+/g, "-");

export function playInTurn() {
  const isHeld = $("sheet").open;
  const due = isHeld
    ? []
    : [...shownEnough]
        .filter((video) => video.getAttribute("src") && video.isConnected && !video.closest("main").hidden)
        .slice(0, PLAYING_AT_ONCE);
  for (const video of videos) {
    if (!due.includes(video)) video.pause();
    else if (video.paused) video.play().catch(() => {});
  }
}

const turns = new IntersectionObserver(
  (seen) => {
    for (const { target, isIntersecting, intersectionRatio } of seen) {
      if (isIntersecting && intersectionRatio >= SHOWN_FOR_A_TURN) shownEnough.add(target);
      else shownEnough.delete(target);
    }
    playInTurn();
  },
  { threshold: [0, SHOWN_FOR_A_TURN] },
);

whenAnExampleArrives(playInTurn);
window.addEventListener("pmag:sheet", () => {
  for (const video of videos) video.pause();
});
$("sheet").addEventListener("close", playInTurn);

export function playWhenSeen(video) {
  videos.add(video);
  turns.observe(video);
}

export function pictureOf(example, { isStill = false } = {}) {
  const spot = el("span", { className: "picture" });
  if (isStill || prefersStillness()) spot.append(el("img", { alt: "", draggable: false }));
  else {
    const video = el("video", { muted: true, loop: true, playsInline: true, preload: "none", tabIndex: -1, ariaHidden: "true" });
    playWhenSeen(video);
    spot.append(video);
  }
  wantExample(spot, isStill ? { still: example.still } : example);
  return spot;
}

const round = (className, path, id, label, onclick) =>
  button(`round ${className}`, svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: path })), onclick, {
    id,
    ariaLabel: label,
    ariaPressed: "false",
  });

export function tileOf(effect, { open, tap }) {
  const { name, plain } = effect;
  const marks = el("span", { className: "marks" });
  const heart = round("heart", HEART, `heart-${idOf(name)}`, `Love ${name}`, () => tap(name, "liked"));
  const thumb = round("thumb-down", THUMB_DOWN, `thumb-${idOf(name)}`, `I don’t want ${name}`, () => tap(name, "disliked"));
  const see = el(
    "button",
    { type: "button", className: "see-effect", id: `see-${idOf(name)}`, onclick: () => open(name) },
    pictureOf(effect.example),
    el("b", {}, name),
    el("span", { className: "soft small" }, plain),
    marks,
  );
  const tile = el("li", { className: "tile" }, el("div", { className: "tile-body" }, see, thumb, heart));
  return { tile, heart, thumb, marks, effect };
}

export function markTile({ tile, heart, thumb, marks, effect }, answer) {
  const choice = answer?.only_rules_out ? undefined : answer?.choice;
  const isUnwanted = answer?.choice === "disliked";
  heart.setAttribute("aria-pressed", choice === "liked" || choice === "sometimes");
  thumb.setAttribute("aria-pressed", isUnwanted);
  tile.classList.toggle("is-unwanted", isUnwanted);
  const words = [
    effect.is_new && "New",
    effect.ways.length > 0 && `${effect.ways.length + 1} ways`,
    choice === "sometimes" && "Sometimes",
    isUnwanted && "Not for you",
  ].filter(Boolean);
  if (marks.textContent === words.join("")) return;
  marks.replaceChildren(...words.map((each) => el("span", { className: "tag" }, each)));
}
