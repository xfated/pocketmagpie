import { $, ask, button, el, prefersStillness } from "./common.js";

// Chrome opens six connections to one server, and the page's own questions need theirs.
const FETCHES_AT_ONCE = 2;
const SCREENS_AHEAD = 2;

const wanted = new Map();
const near = new Set();
const fetched = new Set();
const fetching = new Set();
const failed = new Set();
const unreachable = new Set();
const SITE_UNREACHABLE = 503;
let tries = 0;
let arrived = () => {};

export const whenAnExampleArrives = (run) => (arrived = run);

export const offlineLine = (afterTryAgain) => {
  const retry = async () => {
    await ask("/api/effects/retry", {});
    tries += 1;
    failed.clear();
    unreachable.clear();
    showFailures();
    afterTryAgain();
    pump();
  };
  return el(
    "div",
    { className: "told", id: "effects-offline", role: "status", hidden: true },
    el("p", {}, "The example videos need the internet the first time. Everything else works."),
    button("plain", "Try again", retry, { id: "effects-retry" }),
  );
};

const showFailures = () => ($("effects-offline").hidden = !unreachable.size);

async function statusOf(url) {
  try {
    const answer = await fetch(url);
    await answer.arrayBuffer();
    return answer.status;
  } catch {
    return 0;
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
  const triedAt = tries;
  const status = await statusOf(url);
  fetching.delete(url);
  const ok = status === 200;
  const isFromBeforeTryAgain = !ok && triedAt !== tries;
  if (!isFromBeforeTryAgain) (ok ? fetched : failed).add(url);
  if (!isFromBeforeTryAgain && status === SITE_UNREACHABLE) unreachable.add(url);
  showFailures();
  if (ok) {
    for (const [spot, urls] of wanted) if (urls.still === url || urls.video === url) put(spot);
    arrived();
  }
  pump();
}

export const isSiteUnreachable = async (url) => (await statusOf(url)) === SITE_UNREACHABLE;
