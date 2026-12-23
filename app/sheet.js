import { $, button, draw, el } from "./common.js";

const sheet = $("sheet");
let shown = null;
let pressedOutside = false;

export function openSheet(name, title, data, make) {
  if (!sheet.open || shown !== name) {
    sheet.replaceChildren(
      el("div", { className: "head" }, el("h2", {}, title), button("arrow", "×", closeSheet, { ariaLabel: "Close" })),
      el("div", { className: "more" }),
    );
    shown = name;
  }
  sheet.querySelector("h2").textContent = title;
  const changed = draw(sheet.querySelector(".more"), data, make);
  if (!sheet.open) sheet.showModal();
  return changed;
}

export const closeSheet = () => sheet.close();
export const openedSheet = () => (sheet.open ? shown : null);

const isOutside = ({ target, clientX, clientY }) => {
  const { left, right, top, bottom } = sheet.getBoundingClientRect();
  return target === sheet && (clientX < left || clientX > right || clientY < top || clientY > bottom);
};

sheet.addEventListener("pointerdown", (event) => (pressedOutside = isOutside(event)));
sheet.addEventListener("click", (event) => pressedOutside && isOutside(event) && closeSheet());
sheet.addEventListener("close", () => {
  shown = null;
  sheet.replaceChildren();
});
window.addEventListener("hashchange", closeSheet);
