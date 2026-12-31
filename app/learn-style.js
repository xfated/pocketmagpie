import { button, el } from "./common.js";
import { LEARN_STYLE, openTalk } from "./talk.js";

const WHAT_HAPPENS = "Answer a question or two and tick what you like. Claude remembers it for all your videos.";

export const learnStyle = () =>
  el(
    "div",
    { className: "learn-style" },
    el(
      "div",
      { className: "row with-trip" },
      button("plain", "Learn my style", () => openTalk(LEARN_STYLE)),
      el("span", { className: "soft" }, WHAT_HAPPENS),
    ),
    el("p", { className: "soft without-trip" }, el("a", { href: "#home" }, "Open a trip"), " first, then Claude can learn your style."),
  );
