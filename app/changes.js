import { answerOf, button, change, count, draw, el, say, whileBusy } from "./common.js";
import { askClaude, openTalk, openWithProblem, talkIsWorking } from "./talk.js";

const NO_SCENES = { scenes: [], waiting: 0, added: 0, taken_out: 0, open_notes: 0, next_draft: 1, has_cut: false, new_song: false };

export async function readScenes() {
  const { result, error, unreachable } = await answerOf("/api/scenes");
  if (unreachable) return say(error, true);
  return { ...NO_SCENES, ...result, ...(error && { error }) };
}

export function makeDraft({ target }, ticksSaved) {
  return whileBusy([target], async () => {
    await ticksSaved?.();
    await askClaude(async () => ((await change("/api/draft/make")) ? openTalk() : openWithProblem()));
  });
}

function waiting({ has_cut, added, taken_out, open_notes, new_song }, ticked) {
  if (!has_cut) return [ticked && `${ticked} ticked`];
  return [
    added && `${added} added`,
    taken_out && `${taken_out} taken out`,
    open_notes && count(open_notes, "note"),
    new_song && "new song",
  ];
}

export function changesWaiting(found, ticked = 0) {
  const words = waiting(found, ticked).filter(Boolean).join(", ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function drawChanges(place, found, { ticked = 0, ticksSaved } = {}) {
  const words = changesWaiting(found, ticked);
  const working = talkIsWorking();
  draw(place, [words, found.next_draft, working], () => [
    words &&
      el(
        "div",
        { className: "changes" },
        el("p", { role: "status" }, words),
        button("go", `Make draft ${found.next_draft}`, (event) => makeDraft(event, ticksSaved), {
          id: "make-draft",
          disabled: working,
        }),
      ),
  ]);
}
