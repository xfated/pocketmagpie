import { button, el } from "./common.js";

const GAP_PIXELS = 8;

const closeMenus = () => document.querySelectorAll(".menu-under-button:popover-open").forEach((menu) => menu.hidePopover());

function placeUnder(opener, menu) {
  // The menu has no size until the browser has shown it, which is after this event and before the next frame.
  requestAnimationFrame(() => {
    menu.style.maxHeight = "";
    const { top, bottom, right } = opener.getBoundingClientRect();
    const { offsetWidth, offsetHeight } = menu;
    const roomUnder = innerHeight - bottom - 2 * GAP_PIXELS;
    const roomOver = top - 2 * GAP_PIXELS;
    const isUnder = offsetHeight <= roomUnder || roomUnder >= roomOver;
    const height = Math.min(offsetHeight, isUnder ? roomUnder : roomOver);
    menu.style.maxHeight = `${height}px`;
    menu.style.top = `${scrollY + (isUnder ? bottom + GAP_PIXELS : top - GAP_PIXELS - height)}px`;
    menu.style.left = `${Math.max(GAP_PIXELS, right - offsetWidth)}px`;
  });
}

export function moreMenu(about, rows, id) {
  const menu = el("div", { className: "menu-under-button", popover: "auto" });
  const opener = button("more-button", "More", null, { id, popoverTargetElement: menu, ariaLabel: `More for ${about}` });
  const row = ([words, work], n) => {
    const run = () => {
      menu.hidePopover();
      work();
    };
    return el("li", {}, button("", words, run, { id: `${id}-${n}`, ariaLabel: `${words}: ${about}` }));
  };
  menu.append(el("ul", { className: "menu-rows" }, ...rows.map(row)));
  menu.addEventListener("beforetoggle", ({ newState }) => newState === "open" && placeUnder(opener, menu));
  menu.addEventListener("focusout", ({ relatedTarget }) => {
    if (relatedTarget && relatedTarget !== opener && !menu.contains(relatedTarget)) menu.hidePopover();
  });
  return [opener, menu];
}

window.addEventListener("hashchange", closeMenus);
window.addEventListener("resize", closeMenus);
