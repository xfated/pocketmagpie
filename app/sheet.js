import { $, button, draw, el, focusShown, say } from "./common.js";

const sheet = $("sheet");
let shown = null;
let pressedOutside = false;
let opener = "";
let openedAt = 0;

const SECOND_CLICK_MILLISECONDS = 600;

export function openSheet(name, title, data, make) {
  if (!sheet.open) opener = document.activeElement?.id;
  if (!sheet.open || shown !== name) {
    sheet.replaceChildren(
      el("div", { className: "head" }, el("h2", { id: "sheet-title" }, title), button("arrow", "×", closeSheet, { ariaLabel: "Close" })),
      el("div", { className: "more" }),
      el("p", { id: "sheet-said", role: "status" }),
    );
    shown = name;
  }
  sheet.querySelector("h2").textContent = title;
  const changed = draw(sheet.querySelector(".more"), data, make);
  if (!sheet.open) {
    window.dispatchEvent(new Event("pmag:sheet"));
    sheet.showModal();
    openedAt = performance.now();
    keepThePointerOffTheContentForAWhile();
  }
  return changed;
}

// The second press of a double click would reach the part bar or the browser's own video buttons, which act before any click.
function keepThePointerOffTheContentForAWhile() {
  const { style } = sheet.querySelector(".more");
  style.pointerEvents = "none";
  setTimeout(() => (style.pointerEvents = ""), SECOND_CLICK_MILLISECONDS);
}

export const closeSheet = () => sheet.close();
export const openedSheet = () => (sheet.open ? shown : null);

const isOutside = ({ target, clientX, clientY }) => {
  const { left, right, top, bottom } = sheet.getBoundingClientRect();
  return target === sheet && (clientX < left || clientX > right || clientY < top || clientY > bottom);
};

function ignoreTheRestOfTheDoubleClick(event) {
  if (event.detail < 2 || performance.now() - openedAt > SECOND_CLICK_MILLISECONDS) return;
  event.preventDefault();
  event.stopImmediatePropagation();
}

sheet.addEventListener("click", ignoreTheRestOfTheDoubleClick, true);
sheet.addEventListener("mousedown", ignoreTheRestOfTheDoubleClick, true);
sheet.addEventListener("pointerdown", (event) => (pressedOutside = isOutside(event)));
sheet.addEventListener("click", (event) => pressedOutside && isOutside(event) && closeSheet());
function forgetWhatTheSheetSaid() {
  const said = $("sheet-said");
  if (said?.textContent && !said.classList.contains("failed") && $("message").textContent === said.textContent) say("");
}

function returnFocus() {
  if (document.activeElement !== document.body || !opener) return;
  const firstSceneOfSplitClip = () => document.querySelector(`[id^="${CSS.escape(opener)}@"]`);
  const instead = () => document.querySelector("main:not([hidden]) .focus-fallback");
  focusShown($(opener) ?? firstSceneOfSplitClip() ?? instead());
}

sheet.addEventListener("close", () => {
  if (sheet.open) return;
  forgetWhatTheSheetSaid();
  shown = null;
  sheet.replaceChildren();
  returnFocus();
});
window.addEventListener("hashchange", closeSheet);
