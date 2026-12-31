import { answerOf, button, capitalised, change, count, draw, el, say, whileBusy } from "./common.js";
import { storyToPick } from "./questions.js";
import { askClaude, openTalk, openWithProblem, talkIsWorking } from "./talk.js";

const NO_SCENES = {
  scenes: [],
  waiting: 0,
  added: 0,
  taken_out: 0,
  open_notes: 0,
  next_draft: 1,
  has_cut: false,
  new_song: false,
  idea_changed: false,
};

export async function readScenes() {
  const { result, error, unreachable } = await answerOf("/api/scenes");
  if (unreachable) return say(error, true);
  return { ...NO_SCENES, ...result, ...(error && { error }) };
}

export function makeDraft({ target }, ticksSaved) {
  return whileBusy([target], async () => {
    if ((await ticksSaved?.()) === false) return;
    await askClaude(async () => ((await change("/api/draft/make")) ? openTalk() : openWithProblem()));
  });
}

function waiting({ has_cut, added, taken_out, open_notes, new_song, idea_changed }, ticked) {
  const idea = idea_changed && "your idea changed";
  if (!has_cut) return [ticked && `${ticked} ticked`, idea];
  return [
    added && `${added} added`,
    taken_out && `${taken_out} taken out`,
    open_notes && count(open_notes, "note"),
    new_song && "new song",
    idea,
  ];
}

export function changesWaiting(found, ticked = 0) {
  return capitalised(waiting(found, ticked).filter(Boolean).join(", "));
}

export const storyLink = () => el("a", { className: "go story-first", href: "#wishes" }, "Pick a story first");

export function drawChanges(place, found, { ticked = 0, ticksSaved } = {}) {
  const words = changesWaiting(found, ticked);
  const working = talkIsWorking();
  const toPick = storyToPick();
  draw(place, [words, found.next_draft, working, toPick], () => [
    words &&
      el(
        "div",
        { className: "changes" },
        el("p", { role: "status" }, words),
        toPick
          ? storyLink()
          : button("go", `Make draft ${found.next_draft}`, (event) => makeDraft(event, ticksSaved), {
              id: "make-draft",
              disabled: working,
            }),
      ),
  ]);
}
