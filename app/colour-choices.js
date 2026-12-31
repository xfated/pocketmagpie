import { answerOf, button, draw, el, picture } from "./common.js";

const NAMES = { warm_and_cool: "Warm and cool", soft_and_pale: "Soft and pale", one_bright_colour: "One bright colour" };
const LEFT_TO_CLAUDE = "claude_picks";
const FEWEST_CLIPS = 3;

const tinted = (file, choice, hue) => picture(`/tinted/${encodeURIComponent(file)}?choice=${choice}&hue=${hue}`);

export function colourPart({ save }) {
  const picked = el("span", { className: "soft" });
  const rows = el("div", { className: "colour-rows" });
  const hint = el("p", { className: "soft small" });
  const status = el("p", { className: "soft", role: "status" });
  const again = button("link", "Try again", () => {
    summary.focus();
    failed = false;
    drawRows();
    look(clips);
  });
  again.hidden = true;
  const summary = el("summary", {}, el("span", {}, "Colours ", picked));
  const fold = el("details", { id: "wish-colours" }, summary, hint, rows, status, again);
  let chosen = LEFT_TO_CLAUDE;
  let offered = null;
  let lookedAt = null;
  let failed = false;
  let clips = 0;
  let tapped = null;
  let refusal = null;

  function drawRows() {
    const found = offered ?? [];
    hint.hidden = !found.some(({ files }) => files.length);
    hint.textContent = `The pictures give a rough idea.${chosen === LEFT_TO_CLAUDE ? "" : " Tap again to undo."}`;
    again.hidden = !failed;
    status.textContent = found.length ? "" : withoutRows();
    draw(rows, [found, chosen, tapped], () => found.flatMap((each) => [row(each), each.choice === tapped && refusal]));
  }

  function withoutRows() {
    if (failed) return "PocketMagpie couldn’t look at your clips.";
    return offered ? "Claude picks what suits these clips." : "Looking at your clips…";
  }

  function row({ choice, hue, files }) {
    const pressed = chosen === choice;
    const tap = () => {
      tapped = choice;
      save("colours", pressed ? LEFT_TO_CLAUDE : choice);
    };
    const made = button("colour-row", "", tap, { id: `colour-${choice}`, ariaPressed: String(pressed) });
    made.replaceChildren(
      el("span", { className: "colour-name" }, NAMES[choice]),
      el("span", { className: "colour-pictures" }, ...files.map((file) => tinted(file, choice, hue))),
    );
    return made;
  }

  async function look(clips) {
    lookedAt = clips;
    const { result } = await answerOf("/api/colour-choices");
    if (lookedAt !== clips) return;
    failed = !result;
    if (result) offered = result.choices;
    else lookedAt = null;
    drawRows();
  }

  fold.ontoggle = () => {
    if (!fold.open) return (lookedAt = null);
    failed = false;
    drawRows();
    look(clips);
  };

  return {
    control: summary,
    node: fold,
    holdRefusal(element) {
      refusal = element;
    },
    show(shown) {
      chosen = shown.colours;
      clips = shown.clips;
      fold.hidden = clips < FEWEST_CLIPS && chosen === LEFT_TO_CLAUDE;
      picked.textContent = NAMES[chosen] ?? "Claude picks";
      if (!fold.open) return;
      drawRows();
      if (lookedAt !== null && lookedAt !== clips) look(clips);
    },
  };
}
