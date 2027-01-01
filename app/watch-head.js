import { ask, button, change, draw, el, post, refreshNow, say } from "./common.js";
import { countByHand, makingByHand } from "./by-hand.js";
import { makeDraft, storyLink, storyNotDone } from "./changes.js";
import { draftTitle, openSave } from "./drafts.js";
import { JOBS, noClips } from "./notices.js";
import { storyToPick, storyWaits } from "./questions.js";
import { ideasToPick } from "./steps.js";
import { talkIsWorking } from "./talk.js";

const LOOKS_SOFTER = "Parts of it look a little softer than your clips, because they are zoomed in.";

let saving = false;

export const isSavingDraft = () => saving;

export const askToSave = (redraw) => openSave((confirmed) => saveFinal(confirmed, redraw));

export function drawWarnings(told, { error, vetting }, shown) {
  const bad = shown?.current && vetting?.bad;
  draw(told, [error, bad], () => [
    error && el("p", { className: "warning" }, error),
    bad &&
      el(
        "p",
        { className: "warning" },
        `Claude checked this draft and ${bad === 1 ? "one place doesn’t" : `${bad} places don’t`} look right. Ask Claude to fix it.`,
      ),
  ]);
}

export function drawNoDraft(empty, found, ideas) {
  const none = !found.shown && !found.error;
  const working = found.clips?.working || found.jobs?.some(({ state }) => state === "running");
  const noneYet = found.clips?.total === 0 && !working && !found.ours;
  const toPick = ideasToPick(ideas?.pitches ?? []).length > 0;
  const held = storyWaits();
  empty.hidden = !none;
  draw(empty, [none, working, toPick, held, storyToPick(), talkIsWorking(), found.clips, found.ours, found.jobs], () => {
    if (!none) return [];
    if (noneYet) return noClips();
    return [
      el("h2", {}, "No draft yet"),
      working && el("p", {}, "Something is being made. It shows up here when it’s ready."),
      working && progress(found),
      !working && el("p", {}, nextWords(held, toPick)),
      !working && held && storyLink(),
      !working &&
        !held &&
        (toPick
          ? el("a", { className: "go", href: "#ideas" }, "See the ideas")
          : button("go", "Make the first draft", makeDraft, { id: "watch-first", disabled: talkIsWorking() })),
    ];
  });
}

function nextWords(held, toPick) {
  if (held === "pick") return storyToPick() === 1 ? "Claude has a story for you." : "Claude has stories for you.";
  if (held) return `${storyNotDone(held)}.`;
  return toPick ? "Pick the idea you like best first." : "Claude can put your scenes together now.";
}

function progress({ jobs, clips, ours }) {
  const job = jobs.find(({ state }) => state === "running");
  const copying = !job && clips.ready < clips.total;
  const text = job
    ? JOBS[job.step]
    : copying
      ? `${JOBS.proxies}: ${clips.ready} of ${clips.total}`
      : "Looking at your clips";
  const stop = () => post("/api/stop", { clips: !job });
  return el(
    "div",
    { className: "work" },
    el("label", {}, text, el("progress", copying ? { value: clips.ready, max: clips.total } : {})),
    job || ours ? button("plain", "Stop", stop, { id: "watch-stop" }) : el("span", { className: "soft" }, "Started somewhere else"),
  );
}

export function drawWork(work, found) {
  const { jobs, clips, ours } = found;
  const busy = clips.working || jobs.some(({ state }) => state === "running");
  draw(work, [busy && jobs, busy && clips, ours], () => [busy && progress(found)]);
}

export function drawTop(topRow, state, onPick) {
  const { shown, ofNewestCut, scenes } = state;
  const changed = scenes.has_cut && (scenes.added || scenes.taken_out || scenes.open_notes || countByHand());
  const making = Boolean(makingByHand());
  draw(topRow, [shown.name, shown.number, ofNewestCut, Boolean(changed), saving, making], () => {
    const pick = button("pick", draftTitle(shown), onPick, { id: "watch-pick", ariaHasPopup: "dialog" });
    pick.append(el("small", { ariaHidden: "true" }, " ▾"));
    const save = () => askToSave(() => drawTop(topRow, state, onPick));
    return [
      el("h2", {}, pick),
      ofNewestCut
        ? button(changed ? "plain" : "go", "Save this video", save, { id: "watch-save", disabled: saving || making })
        : button("plain", "Use this draft again", () => goBack(shown), { id: "watch-restore" }),
    ];
  });
}

async function goBack(shown) {
  const { alternative, revision } = shown;
  const title = draftTitle(shown).toLowerCase();
  if (await change("/api/draft/restore", { alternative, revision })) say(`Your video is back to ${title}.`);
}

async function saveFinal(confirmed, redraw) {
  say("");
  saving = true;
  redraw();
  const earlier = await lastFinalId();
  const result = await post("/api/render", { confirmed });
  saving = false;
  if (result) say(savedWords(result));
  else if (await wasStopped(earlier)) say("Stopped. Nothing was saved.");
  refreshNow();
}

function savedWords({ warnings = [], looks_softer = [] }) {
  const saved = document.body.dataset.page === "finished" ? "Saved. It’s here." : "Saved. You’ll find it under Export.";
  const others = warnings.filter((each) => !looks_softer.includes(each));
  return [saved, ...others, looks_softer.length ? LOOKS_SOFTER : ""].filter(Boolean).join(" ");
}

async function lastFinal() {
  const status = await ask("/api/status");
  return status?.project.jobs.find(({ step }) => step === "final");
}

export const lastFinalId = async () => (await lastFinal())?.id;

export async function wasStopped(earlier) {
  const job = await lastFinal();
  return job?.stopped && job.id !== earlier;
}

export function drawNewer(place, newer, onOpen) {
  draw(place, newer && [newer.name, newer.number], () => [
    newer &&
      el(
        "div",
        { className: "told" },
        el("p", { role: "status" }, `${draftTitle(newer)} is ready`),
        button("plain", "Open it", () => onOpen(newer.name), { id: "watch-newer" }),
      ),
  ]);
}
