import { $, ask, say, shownFolder } from "./common.js";
import * as activity from "./activity.js";
import * as details from "./details.js";
import * as exports from "./exports.js";
import * as folders from "./folders.js";
import * as home from "./home.js";
import * as pitches from "./pitches.js";
import * as questions from "./questions.js";
import * as review from "./review.js";
import * as taste from "./taste.js";

const SCREENS = {
  home: { refresh: home.refresh, live: true },
  pitches: { refresh: pitches.refresh, live: true },
  ask: { refresh: questions.refresh, live: true },
  review: { refresh: review.refresh, live: true },
  exports: { refresh: exports.refresh, live: true },
  details: { refresh: details.refresh },
  taste: { refresh: taste.refresh, live: true, anyFolder: true },
  activity: { refresh: activity.refresh, live: true },
};
let turn = 0;
let lost = false;

const current = () => {
  const name = location.hash.slice(1).split("/")[0];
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
      if (shownFolder() && shownFolder() !== path) return location.reload();
      $("folder").textContent = path;
      folders.remember(folder, open);
    }
    if (folder && !folder.folder && current() !== "home" && !SCREENS[current()].anyFolder) {
      location.hash = "#home";
      return;
    }
    const found = folder && (await refresh(folder));
    if (found && lost) say("");
    lost = !found;
    await showAsked(folder);
    if (!live || document.hidden) return;
    // tests/test_server.py shortens exactly this 1000 ms wait; change both together.
    await new Promise((done) => setTimeout(done, 1000));
  }
}

async function showAsked(folder) {
  const elsewhere = current() !== "ask";
  if (elsewhere && folder?.folder) await questions.refresh();
  $("asked").hidden = !elsewhere || !questions.waiting();
}

function open() {
  const name = current();
  for (const screen of document.querySelectorAll("main")) screen.hidden = screen.id !== name;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  say("");
  $("asked").hidden = true;
  home.restart();
  refresh();
}

window.addEventListener("hashchange", open);
document.addEventListener("visibilitychange", () => {
  if (document.hidden || !SCREENS[current()].live) return;
  home.restart();
  refresh();
});

open();
