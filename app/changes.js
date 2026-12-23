import { button, change, count, draw, el } from "./common.js";
import { openTalk, talkIsWorking } from "./talk.js";

export async function makeDraft({ target }, ticksSaved) {
  target.disabled = true;
  await ticksSaved?.();
  if (await change("/api/draft/make")) openTalk();
  target.disabled = false;
}

function waiting({ has_cut, added, taken_out, open_notes }, ticked) {
  if (!has_cut) return [ticked && `${ticked} ticked`];
  return [added && `${added} added`, taken_out && `${taken_out} taken out`, open_notes && count(open_notes, "note")];
}

export const changesWaiting = (found, ticked = 0) => waiting(found, ticked).filter(Boolean).join(", ");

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
