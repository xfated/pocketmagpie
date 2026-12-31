import { $, ask, button, el, prefersStillness } from "./common.js";

// Chrome opens six connections to one server, and the page's own questions need theirs.
const FETCHES_AT_ONCE = 2;
const SCREENS_AHEAD = 2;

const wanted = new Map();
const near = new Set();
const fetched = new Set();
const fetching = new Set();
const failed = new Map();
const APP_SILENT = 0;
const SITE_UNREACHABLE = 503;
const OFFLINE = "The example videos need the internet the first time. Everything else works.";
const STILL_OFFLINE = "Still can’t connect. The example videos need the internet the first time.";
let retries = 0;
let arrived = () => {};

export const whenAnExampleArrives = (run) => (arrived = run);

const hasUnreachableExample = () => [...failed.values()].includes(SITE_UNREACHABLE);

export const offlineLine = (afterTryAgain) => {
  const words = el("p", {}, OFFLINE);
  const retry = async () => {
    if (!(await ask("/api/effects/retry", {}))) return;
    retries += 1;
    const probe = [...failed].find(([, status]) => status === SITE_UNREACHABLE)?.[0];
    if (probe && (await isSiteUnreachable(probe))) {
      words.textContent = STILL_OFFLINE;
      return;
    }
    failed.clear();
    showFailures();
    words.textContent = OFFLINE;
    afterTryAgain();
    pump();
  };
  return el(
    "div",
    { className: "told", id: "effects-offline", role: "status", hidden: !hasUnreachableExample() },
    words,
    button("plain", "Try again", retry, { id: "effects-retry" }),
  );
};

function showFailures() {
  const line = $("effects-offline");
  if (line) line.hidden = !hasUnreachableExample();
}

export function fetchAgainWhatTheAppMissed() {
  for (const [url, status] of failed) if (status === APP_SILENT) failed.delete(url);
  pump();
}

async function statusOf(url) {
  try {
    const answer = await fetch(url);
    await answer.arrayBuffer();
    return answer.status;
  } catch {
    return APP_SILENT;
  }
}

const sight = new IntersectionObserver(
  (seen) => {
    for (const { target, isIntersecting } of seen) {
      if (isIntersecting) near.add(target);
      else near.delete(target);
    }
    pump();
  },
  { rootMargin: `${SCREENS_AHEAD * innerHeight}px 0px` },
);

export function wantExample(spot, { still, video }) {
  wanted.set(spot, { still, video: prefersStillness() ? null : video });
  sight.observe(spot);
  put(spot);
}

function put(spot) {
  const { still, video } = wanted.get(spot);
  const player = spot.querySelector("video");
  const picture = spot.querySelector("img");
  if (fetched.has(still)) {
    if (player) player.poster = still;
    else if (picture.getAttribute("src") !== still) picture.src = still;
  }
  if (fetched.has(video) && player.getAttribute("src") !== video) player.src = video;
}

function next() {
  const spots = [...near].filter((spot) => spot.isConnected);
  const isWaiting = (url) => url && !fetched.has(url) && !fetching.has(url) && !failed.has(url);
  const first = (part) => spots.map((spot) => wanted.get(spot)[part]).find(isWaiting);
  return first("still") ?? first("video");
}

function pump() {
  for (let url = next(); url && fetching.size < FETCHES_AT_ONCE; url = next()) get(url);
}

async function get(url) {
  fetching.add(url);
  const retriesBefore = retries;
  const status = await statusOf(url);
  fetching.delete(url);
  const ok = status === 200;
  if (ok) fetched.add(url);
  else if (retriesBefore === retries) failed.set(url, status);
  showFailures();
  if (ok) {
    for (const [spot, urls] of wanted) if (urls.still === url || urls.video === url) put(spot);
    arrived();
  }
  pump();
}

export const isSiteUnreachable = async (url) => (await statusOf(url)) === SITE_UNREACHABLE;
