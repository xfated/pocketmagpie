import { $, answerAndWait, answerOf, ask, count, draw, el, icon, inShownPlace, named, refreshNow, say, whileBusy } from "./common.js";
import { closeSheet, openedSheet, openSheet } from "./sheet.js";

// FIRST_WORKFLOW_NAME in pocketmagpie/state.py: change both together.
const FIRST_NAME = "First workflow";
const NAME_LENGTH = 40;
const FIRST_TITLE = "Video 1";
const ONLY_TITLE = "Your video";
const TITLES_OF_THE_UNNAMED = [ONLY_TITLE.toLowerCase(), FIRST_TITLE.toLowerCase()];
const TAKEN = "Another video has that name already. Choose another name.";

export function videoTitle({ name, count: videos }) {
  if (name !== FIRST_NAME) return name;
  return videos === 1 ? ONLY_TITLE : FIRST_TITLE;
}

export function showWorkflow(workflow) {
  const name = workflow?.count > 1 ? videoTitle(workflow) : "";
  draw($("workflow"), name, () => [name && workflowButton(name)]);
}

const workflowButton = (name) =>
  el(
    "button",
    { id: "open-workflows", type: "button", className: "plain", onclick: () => openWorkflows(), ariaLabel: `Video: ${name}`, title: name },
    el("span", {}, name),
    icon("fold"),
  );

const about = ({ drafts, song, reference }) =>
  [
    drafts ? count(drafts, "draft") : "No draft yet",
    song && `song: ${named(song)}`,
    reference && `inspo: ${named(reference)}`,
  ]
    .filter(Boolean)
    .join(", ");

const row = (workflow, videos) =>
  el(
    "li",
    {},
    el(
      "button",
      { id: `workflow-${workflow.id}`, type: "button", ariaCurrent: workflow.current ? "true" : null, onclick: () => (workflow.current ? closeSheet() : switchTo(workflow)) },
      el("span", {}, el("b", {}, videoTitle({ name: workflow.name, count: videos })), el("small", {}, about(workflow))),
    ),
  );

const isTitleOfTheUnnamed = (name, videos, renamed) =>
  TITLES_OF_THE_UNNAMED.includes(name.trim().toLowerCase()) &&
  videos.some((each) => each.name === FIRST_NAME && each.id !== renamed);

function freeName(videos) {
  const taken = new Set(videos.flatMap(({ name, id }) => [name.toLowerCase(), id]));
  let number = videos.length + 1;
  while (taken.has(`video ${number}`)) number++;
  return `Video ${number}`;
}

// _checked_name in pocketmagpie/workflows.py: change both together.
const inPageWords = (error) => error.replace("Fix: choose another name", "Choose another name.");

const NOTE = "workflow-note";

async function changeWorkflow(path, change) {
  if (document.body.inert) return {};
  const answer = await answerAndWait(path, inShownPlace(change));
  if (answer.result?.note) sessionStorage.setItem(NOTE, answer.result.note.replace(FIRST_NAME, FIRST_TITLE));
  return answer;
}

export function sayWorkflowNote() {
  say(sessionStorage.getItem(NOTE) ?? "");
  sessionStorage.removeItem(NOTE);
}

export async function openVideo(workflow, hash) {
  const { result, error } = await changeWorkflow("/api/workflows/switch", { name: workflow.name });
  if (result) {
    location.hash = hash;
    refreshNow();
  }
  return error;
}

async function switchTo(workflow) {
  const problem = await openVideo(workflow, location.hash);
  if (!problem) return;
  say(problem, true);
  if (openedSheet() === "workflows") openWorkflows();
}

let refusedRename = "";

function refuseRename(words) {
  refusedRename = words;
  say(words, true);
}

$("sheet").addEventListener("close", () => {
  if (refusedRename && $("message").textContent === refusedRename) say("");
  refusedRename = "";
});

export function renameVideo(workflow) {
  const typed = videoTitle(workflow) === workflow.name ? workflow.name : "";
  const name = el("input", { id: "video-name", value: typed, maxLength: NAME_LENGTH, placeholder: "Like “By the sea”", ariaLabel: "Name of the video", autocomplete: "off", autofocus: true, required: true });
  const save = el("button", { className: "go" }, "Save");
  const onsubmit = (event) => {
    event.preventDefault();
    whileBusy([save], async () => {
      const found = await ask("/api/workflows");
      if (!found) return;
      if (isTitleOfTheUnnamed(name.value, found.workflows, workflow.id)) return refuseRename(TAKEN);
      const renaming = inShownPlace({ name: workflow.name, to: name.value });
      const { error } = await answerOf("/api/workflows/rename", renaming);
      if (error) return refuseRename(inPageWords(error));
      closeSheet();
      say("");
      window.dispatchEvent(new Event("pmag:renamed"));
      refreshNow();
    });
  };
  openSheet("rename", "What should we call it?", workflow.name, () => [el("form", { className: "say", onsubmit }, name, save)]);
}

async function start(nameBox, videos, copy) {
  if (isTitleOfTheUnnamed(nameBox.value, videos)) {
    say(TAKEN, true);
    return nameBox.focus();
  }
  say("Starting the new video.");
  const { result, error } = await changeWorkflow("/api/workflows/new", { name: nameBox.value, copy });
  if (error) say(inPageWords(error), true);
  if (!result) return nameBox.focus();
  location.hash = "#home";
  refreshNow();
}

function suggestedNameBox(videos) {
  const suggested = freeName(videos);
  const box = el("input", { id: "new-workflow", value: suggested, ariaLabel: "Name of the new video", autocomplete: "off", required: true });
  box.onfocus = box.onclick = () => box.value === suggested && box.select();
  return box;
}

function newVideoForm(videos, name, isCopy, heading, tickBox) {
  const onsubmit = (event) => {
    event.preventDefault();
    start(name, videos, isCopy());
  };
  const startRow = el("div", { className: "say" }, name, el("button", { className: "go" }, "Start"));
  return el("form", { className: "more", onsubmit }, heading, startRow, tickBox);
}

function openAnother(videos) {
  const { name: saved } = videos.find((each) => each.current);
  const isOnlyAndUnnamed = videos.length === 1 && saved === FIRST_NAME;
  const title = isOnlyAndUnnamed ? ONLY_TITLE.toLowerCase() : videoTitle({ name: saved, count: videos.length });
  const name = suggestedNameBox(videos);
  openSheet("another", `Another like ${title}`, videos, () => [newVideoForm(videos, name, () => true)]);
  name.focus();
}

export async function openWorkflows({ copy = false, naming = false } = {}) {
  const found = await ask("/api/workflows");
  if (!found) return;
  const videos = found.workflows;
  if (copy) return openAnother(videos);
  const name = suggestedNameBox(videos);
  const withCopy = el("input", { type: "checkbox" });
  openSheet("workflows", "Your videos", videos, () => [
    el("p", {}, "Each video has its own example, song, ideas and drafts, from the same clips."),
    el("ul", { className: "list workflows" }, ...videos.map((each) => row(each, videos.length))),
    newVideoForm(
      videos,
      name,
      () => withCopy.checked,
      el("h3", {}, "Make another video"),
      el("label", { className: "check-row" }, withCopy, "Begin with a copy of the one you’re on"),
    ),
    el("p", { className: "soft small" }, "To remove a video, ask Claude."),
  ]);
  if (naming) name.focus();
}
