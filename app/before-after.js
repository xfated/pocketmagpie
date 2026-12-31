import { answerOf, button, el, icon, svg } from "./common.js";
import { openSheet } from "./sheet.js";

const SHOT_RESTS_MILLISECONDS = 200;
const TITLE = "Before and after";
const CAPTION = "The whole look, in this clip. Slide the line to compare.";

class Refused extends Error {}

const arrived = new Map();
const coming = new Map();

async function decoded(sheetName) {
  const picture = new Image();
  picture.src = `/sheet/${encodeURIComponent(sheetName)}`;
  await picture.decode();
  return picture;
}

async function askForPictures(draft, shot) {
  const { result, error } = await answerOf(`/api/look?${new URLSearchParams({ video: draft, shot })}`);
  if (error) throw new Refused(error.split(" Fix: ")[0]);
  return Promise.all([result.without, result.with].map(decoded));
}

function picturesOf(key, draft, shot) {
  if (!coming.has(key)) {
    const asked = askForPictures(draft, shot)
      .then((pictures) => {
        arrived.set(key, pictures);
        return pictures;
      })
      .finally(() => coming.delete(key));
    coming.set(key, asked);
  }
  return coming.get(key);
}

const ratioOf = ([{ naturalWidth, naturalHeight }]) => naturalWidth / naturalHeight;

function slidingPictures() {
  const before = el("img", { alt: "", draggable: false });
  const after = el("img", { alt: "", draggable: false });
  const range = el("input", { type: "range", min: 0, max: 100, ariaLabel: "Slide between before and after" });
  const arrows = svg("svg", { viewBox: "0 0 24 24" }, svg("path", { d: "M9 6l-6 6 6 6M15 6l6 6-6 6" }));
  const node = el(
    "div",
    { className: "sliding" },
    after,
    el("span", { className: "after-side" }, el("b", {}, "After")),
    el("span", { className: "before-side" }, before, el("b", {}, "Before")),
    range,
    el("i", { className: "divider", ariaHidden: "true" }, arrows),
  );
  const moveLine = () => {
    node.style.setProperty("--line", `${range.value}%`);
    range.setAttribute("aria-valuetext", `${range.value}% before, ${100 - range.value}% after`);
  };
  range.addEventListener("input", moveLine);
  return {
    node,
    range,
    fill([without, drawnWith]) {
      before.src = without.src;
      after.src = drawnWith.src;
      range.value = 50;
      moveLine();
    },
  };
}

export function beforeAfter() {
  const sliding = slidingPictures();
  sliding.range.id = "watch-compare";
  const words = el("p", { role: "status" });
  const again = button("plain", "Try again", retry, { id: "watch-compare-again" });
  const waiting = el("div", { className: "waiting", tabIndex: -1 }, words, again);
  const bigger = button("bigger", "", seeBigger, { id: "watch-compare-bigger", ariaLabel: "See bigger" });
  bigger.append(icon("expand"));
  const frame = el("div", { className: "frame" }, sliding.node, waiting, bigger);
  const node = el("div", { className: "before-after", hidden: true }, frame, el("p", { className: "soft" }, CAPTION));
  node.setAttribute("role", "group");
  node.setAttribute("aria-label", TITLE);

  let wanted = null;
  let shown = null;
  let resting = 0;

  function showWaiting(text, failed) {
    words.textContent = text;
    again.hidden = !failed;
    waiting.hidden = false;
    sliding.node.hidden = true;
    bigger.hidden = true;
  }

  function showPictures(pictures) {
    const retried = waiting.contains(document.activeElement);
    shown = pictures;
    node.style.setProperty("--ratio", wanted.ratio || ratioOf(pictures));
    sliding.fill(pictures);
    waiting.hidden = true;
    sliding.node.hidden = false;
    bigger.hidden = false;
    if (retried) sliding.range.focus({ preventScroll: true });
  }

  function load({ key, draft, shot }) {
    const stillWanted = () => wanted?.key === key;
    picturesOf(key, draft, shot).then(
      (pictures) => stillWanted() && showPictures(pictures),
      (error) => stillWanted() && showWaiting(error instanceof Refused ? error.message : "The pictures didn’t load.", true),
    );
  }

  function showLoading() {
    showWaiting("Loading before and after…", false);
  }

  function retry() {
    waiting.focus({ preventScroll: true });
    showLoading();
    load(wanted);
  }

  function seeBigger() {
    openSheet("before-after", TITLE, wanted.key, () => {
      const enlarged = slidingPictures();
      enlarged.fill(shown);
      const frame = el("div", { className: "frame" }, enlarged.node);
      const caption = el("p", { className: "soft" }, CAPTION);
      const comparison = el("div", { className: "before-after enlarged" }, frame, caption);
      comparison.style.setProperty("--ratio", node.style.getPropertyValue("--ratio"));
      return [comparison];
    });
  }

  return {
    node,
    show({ draft, shot, ratio }) {
      node.hidden = false;
      const key = JSON.stringify([draft, shot]);
      if (wanted?.key === key) return;
      wanted = { key, draft, shot, ratio };
      clearTimeout(resting);
      if (ratio) node.style.setProperty("--ratio", ratio);
      if (arrived.has(key)) return showPictures(arrived.get(key));
      showLoading();
      resting = setTimeout(load, SHOT_RESTS_MILLISECONDS, wanted);
    },
    hide() {
      node.hidden = true;
      wanted = null;
      clearTimeout(resting);
    },
  };
}
