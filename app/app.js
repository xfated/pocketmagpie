/** The frame around the screens: which one shows, and the folder. */

import { $, ask, askAndWait, say, shownFolder } from "./common.js";
import * as activity from "./activity.js";
import * as details from "./details.js";
import * as exports from "./exports.js";
import * as home from "./home.js";
import * as outings from "./outings.js";
import * as review from "./review.js";

// The live ones are asked for again and again, to show what other programs do.
const SCREENS = {
  home: { refresh: home.refresh, live: true },
  outings: { refresh: outings.refresh },
  review: { refresh: review.refresh, live: true },
  exports: { refresh: exports.refresh, live: true },
  details: { refresh: details.refresh },
  activity: { refresh: activity.refresh, live: true },
};
let turn = 0; // So that only the newest screen goes on asking.
let lost = false;

const current = () => {
  const name = location.hash.slice(1).split("/")[0]; // #review/<outing>
  return name in SCREENS ? name : "home";
};

async function refresh() {
  const { refresh, live } = SCREENS[current()];
  const mine = ++turn;
  while (mine === turn) {
    const folder = await ask("/api/folder");
    if (mine !== turn) return;
    if (folder) {
      const path = folder.folder ?? "";
      // Nothing of the old folder may stay, such as an open question.
      if (shownFolder() && shownFolder() !== path) return location.reload();
      $("folder").textContent = path;
    }
    if (folder && !folder.folder && current() !== "home") {
      location.hash = "#home"; // It says what to do without a folder.
      return;
    }
    const found = folder && (await refresh(folder));
    if (found && lost) say("");
    lost = !found;
    if (!live || document.hidden) return;
    // tests/test_server.py shortens exactly this 1000 ms wait; change both together.
    await new Promise((done) => setTimeout(done, 1000));
  }
}

function open() {
  const name = current();
  for (const screen of document.querySelectorAll("main")) screen.hidden = screen.id !== name;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  say("");
  refresh();
}

window.addEventListener("hashchange", open);
document.addEventListener("visibilitychange", () => {
  // Other screens can have a form open, which must stay.
  if (!document.hidden && SCREENS[current()].live) refresh();
});

$("choose").addEventListener("click", async () => {
  say("Choose a folder in the dialog.");
  if (await askAndWait("/api/folder/choose", {})) open();
});

open();
