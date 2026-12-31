import * as clips from "./clips.js";
import { $, ask, folderName, say, showPlace, shownFolder, shownWorkflow, write } from "./common.js";
import * as effects from "./effects.js";
import * as finished from "./finished.js";
import * as home from "./home.js";
import * as ideas from "./ideas.js";
import * as notices from "./notices.js";
import * as questions from "./questions.js";
import * as scenes from "./scenes.js";
import * as style from "./mystyle.js";
import * as talk from "./talk.js";
import { sayWorkflowNote, showWorkflow } from "./workflows.js";
import * as watch from "./watch.js";
import * as wishes from "./wishes.js";

const PAGES = { home, clips, scenes, watch, wishes, ideas, finished, effects, style, ask: questions };
const NEEDS_NO_FOLDER = ["home", "effects", "style"];
let turn = 0;
let lost = false;

const current = () => {
  const name = location.hash.slice(1).split("/")[0];
  return Object.hasOwn(PAGES, name) ? name : "home";
};

async function refresh() {
  const mine = ++turn;
  while (mine === turn) {
    const folders = await ask("/api/folder");
    lost ||= !folders;
    if (mine !== turn) return;
    const found = folders && (await refreshPage(folders));
    lost ||= !found;
    if (mine !== turn) return;
    if (found && lost && $("message").classList.contains("failed")) say("");
    lost = !found;
    if (document.hidden) return;
    // tests/test_page.py shortens exactly this 1000 ms wait; change both together.
    await new Promise((done) => setTimeout(done, 1000));
  }
}

function reloadUnlessWaiting() {
  if (document.body.inert) return true;
  history.replaceState(null, "", `#${current()}`);
  location.reload();
}

async function refreshPage(folders) {
  const path = folders.folder ?? "";
  const workflow = folders.workflow?.id ?? null;
  if (shownFolder() && (shownFolder() !== path || shownWorkflow() !== workflow)) return reloadUnlessWaiting();
  showPlace(path, workflow);
  showWorkflow(folders.workflow);
  $("trip").textContent = folderName(path) || "PocketMagpie";
  document.body.classList.toggle("no-folder", !path);
  if (!path && !NEEDS_NO_FOLDER.includes(current())) return (location.hash = "#home");
  const shown = PAGES[current()];
  const around = path ? [talk.refresh(), notices.refresh()] : [];
  const told = path && shown !== questions ? await questions.refresh() : true;
  const found = await Promise.all([shown.refresh(folders), ...around]);
  pointToWhatWaits(path);
  return told && found.every(Boolean);
}

const pageShowsStoryLink = () =>
  [...$(current()).querySelectorAll(".story-first")].some((link) => link.getClientRects().length);

function pointToWhatWaits(path) {
  const question = current() !== "ask" && questions.waiting() > 0;
  const saidOnPage = ["home", "wishes"].includes(current()) || pageShowsStoryLink();
  const story = !question && questions.storyToPick() && !saidOnPage;
  const link = $("asked").firstElementChild;
  const toStory = questions.storyToPick() === 1 ? "See your story" : "Pick your story";
  write(link, story ? toStory : "Claude has a question");
  link.hash = story ? "#wishes" : "#ask";
  $("asked").hidden = !path || !(question || story);
}

function open() {
  const name = current();
  for (const page of document.querySelectorAll("main")) {
    page.hidden = page.id !== name;
    if (page.hidden) for (const video of page.querySelectorAll("video")) video.pause();
  }
  document.body.dataset.page = name;
  for (const link of document.querySelectorAll("#tabs a")) {
    if (link.hash === `#${name === "ideas" ? "watch" : name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  say("");
  $("asked").hidden = true;
  scrollTo(0, 0);
  refresh();
}

window.addEventListener("hashchange", open);
document.addEventListener("visibilitychange", () => document.hidden || refresh());
window.addEventListener("pmag:changed", refresh);

open();
sayWorkflowNote();
