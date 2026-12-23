import { $, ask, button, change, draw, el, why } from "./common.js";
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

export async function refresh() {
  const found = await ask("/api/status");
  if (!found) return false;
  prepareWhenNeeded(found);
  const failed = found.project.jobs
    .filter((job) => job.state === "failed" && why(job.reason) !== "stopped")
    .map((job) => ({ step: job.step, reason: why(job.reason).split(" Fix: ")[0] }));
  const short = SHORT_OF_MEMORY.includes(found.health.pressure);
  draw($("notices"), [found.requests, failed, short], () => [
    ...found.requests.map(request),
    ...failed.map(problem),
    short && told("Your Mac is low on memory, so things may be slow. Closing other apps helps."),
  ]);
  return true;
}

const told = (text, ...buttons) => el("div", { className: "told" }, el("p", {}, text), ...buttons);

function request({ id, words }) {
  const answer = (text, yes) =>
    button("plain", text, () => change("/api/approve", { id, yes }), { id: `${text}-${id}`, ariaLabel: `${text}: ${words}` });
  return told(words, answer("Yes", true), answer("No", false));
}

function problem({ step, reason }) {
  const doing = JOBS[step] ?? "Something";
  const fix = () => openTalk(`${doing} didn't work. Can you fix it?`);
  return told(`${doing} didn't work. ${reason}`, button("plain", "Ask Claude", fix, { id: `fix-${step}` }));
}
