import { el } from "./common.js";
import { capitalised, keyOf, openEffect, videoTypesLine } from "./effect-sheet.js";
import { idOf } from "./effect-tiles.js";

const FOLDS = [
  ["liked", "You love", "Claude can use these in any new video."],
  ["sometimes", "Only sometimes", "Claude uses these only where they fit what you said."],
  ["disliked", "You don’t want", "Claude leaves these out of your videos."],
];

export function effectRows(answers, listed) {
  const folds = FOLDS.map(([choice, title, words]) => {
    const rows = answers.filter((answer) => answer.choice === choice);
    if (!rows.length) return null;
    return el(
      "details",
      { id: `style-${choice}` },
      el("summary", {}, `${title} (${rows.length})`),
      el("p", { className: "soft" }, words),
      el("ul", { className: "list" }, ...rows.map((answer) => row(answer, listed.get(keyOf(answer.effect))))),
    );
  });
  if (answers.length) return folds;
  const link = el("a", { href: "#effects" }, "Effects page");
  return [el("p", { className: "soft" }, "Tap a heart on the ", link, ", or tell Claude.")];
}

function row(answer, effect) {
  const { effect: name, choice, condition, video_types: types, only_rules_out: onlyRulesOut } = answer;
  const isWhen = choice === "sometimes" && !onlyRulesOut;
  return el(
    "li",
    {},
    el(
      "button",
      { type: "button", id: `row-effect-${idOf(name)}`, onclick: () => openEffect(name) },
      still(effect),
      el(
        "span",
        {},
        el("b", {}, capitalised(name)),
        effect && el("small", {}, effect.plain),
        condition && el("small", {}, isWhen ? `When: ${condition}` : `“${condition}”`),
        types.length > 0 && el("small", {}, videoTypesLine(types, choice)),
      ),
    ),
  );
}

function still(effect) {
  if (!effect?.example) return null;
  const className = effect.kind === "text" ? "has-words" : "";
  const picture = el("img", { className, src: effect.example.still, alt: "", loading: "lazy", draggable: false });
  picture.onerror = () => picture.remove();
  return picture;
}
