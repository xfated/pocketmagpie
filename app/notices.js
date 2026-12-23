import { $, ask, button, change, draw, el, post, refreshNow, say, why } from "./common.js";
import { prepareWhenNeeded } from "./home.js";
import { openTalk } from "./talk.js";

const JOBS = {
  proxies: "Getting your clips ready",
  analyse: "Looking for good moments",
  song: "Reading the song",
  assemble: "Putting the video together",
  draft: "Making the draft",
  final: "Saving the video",
};
const SHORT_OF_MEMORY = ["warn", "critical"];
const BYTES_PER_GB = 1e9;

export async function refresh() {
  const found = await ask("/api/status");
  if (!found) return false;
  prepareWhenNeeded(found);
  const failed = found.project.jobs
    .filter((job) => job.state === "failed" && why(job.reason) !== "stopped")
    .map((job) => ({ step: job.step, reason: why(job.reason).split(" Fix: ")[0] }));
  const short = SHORT_OF_MEMORY.includes(found.health.pressure);
  const full = found.low_storage || null;
  draw($("notices"), [found.requests, failed, short, full?.can_free ?? Boolean(full)], () => [
    ...found.requests.map(request),
    full && disk(full),
    ...failed.map(problem),
    short && told("Your Mac is low on memory, so things may be slow. Closing other apps helps."),
  ]);
  return true;
}

const told = (text, ...buttons) => el("div", { className: "told" }, el("p", {}, text), ...buttons);

function request({ id, words, command }) {
  const answer = (text, yes) =>
    button("plain", text, () => change("/api/approve", { id, yes }), { id: `${text}-${id}`, ariaLabel: `${text}: ${words}` });
  const asked = told(words, answer("Yes", true), answer("No", false));
  if (command) asked.append(el("details", { id: `command-${id}` }, el("summary", {}, "Show the command"), el("code", {}, command)));
  return asked;
}

async function freeUp({ target }) {
  target.disabled = true;
  if (await post("/api/clean")) {
    say("Freed up space on your disk.");
    refreshNow();
  }
  target.disabled = false;
}

function disk({ can_free: bytes }) {
  const size = bytes === undefined ? "space" : `${Number((bytes / BYTES_PER_GB).toFixed(1))} GB`;
  const words = "Your disk is nearly full. Only copies that can be made again are removed.";
  return told(words, bytes !== 0 && button("plain", `Free up ${size}`, freeUp, { id: "free-up" }));
}

function problem({ step, reason }) {
  const doing = JOBS[step] ?? "Something";
  const fix = () => openTalk(`${doing} didn't work. Can you fix it?`);
  return told(`${doing} didn't work. ${reason}`, button("plain", "Ask Claude", fix, { id: `fix-${step}` }));
}
