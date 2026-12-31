import { $, ask, button, draw, el, picture } from "./common.js";

const NAMES = { warm_and_cool: "Warm and cool", soft_and_pale: "Soft and pale", one_bright_colour: "One bright colour" };
const LEFT_TO_CLAUDE = "claude_picks";
const FEWEST_CLIPS = 3;

const tinted = (file, choice, hue) => picture(`/tinted/${encodeURIComponent(file)}?choice=${choice}&hue=${hue}`);

export function colourPart({ save }) {
  const picked = el("span", { className: "soft" });
  const rows = el("div", { className: "colour-rows" });
  const hint = el("p", { className: "soft small" });
  const status = el("p", { className: "soft", role: "status" });
  const fold = el(
    "details",
    { id: "wish-colours" },
    el("summary", {}, el("span", {}, "Colours ", picked)),
    hint,
    rows,
    status,
  );
  let chosen = LEFT_TO_CLAUDE;
  let offered = null;
  let lookedAt = null;
  let clips = 0;

  function drawRows() {
    const found = offered ?? [];
    hint.hidden = !found.some(({ files }) => files.length);
    hint.textContent = `The pictures give a rough idea.${chosen === LEFT_TO_CLAUDE ? "" : " Tap again to undo."}`;
    status.textContent = found.length ? "" : offered ? "Claude picks what suits these clips." : "Looking at your clips…";
    draw(rows, [found, chosen], () => found.map(row));
  }

  function row({ choice, hue, files }) {
    const pressed = chosen === choice;
    const made = button("colour-row", "", () => save("colours", pressed ? LEFT_TO_CLAUDE : choice), {
      id: `colour-${choice}`,
      ariaPressed: String(pressed),
    });
    made.replaceChildren(
      el("span", { className: "colour-name" }, NAMES[choice]),
      el("span", { className: "colour-pictures" }, ...files.map((file) => tinted(file, choice, hue))),
    );
    return made;
  }

  async function look(clips) {
    lookedAt = clips;
    const found = await ask("/api/colour-choices");
    if (lookedAt !== clips) return;
    if (!found) {
      lookedAt = null;
      status.textContent = "";
      return;
    }
    offered = found.choices;
    drawRows();
  }

  fold.ontoggle = () => {
    if (!fold.open) return (lookedAt = null);
    drawRows();
    look(clips);
  };

  return {
    node: fold,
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
