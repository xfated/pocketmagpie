import { button, change, count, el } from "./common.js";
import { openTalk } from "./talk.js";

export async function makeDraft({ target }) {
  target.disabled = true;
  if (await change("/api/draft/make")) openTalk();
  target.disabled = false;
}

export function changesBar({ has_cut, added, taken_out, open_notes, next_draft }) {
  const words = [
    added && `${added} added`,
    taken_out && `${taken_out} taken out`,
    open_notes && count(open_notes, "note"),
  ].filter(Boolean);
  if (!has_cut || !words.length) return null;
  return el(
    "div",
    { className: "changes" },
    el("p", {}, words.join(", ")),
    button("go", `Make draft ${next_draft}`, makeDraft),
  );
}
