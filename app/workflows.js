import { $, ask, askAndWait, count, draw, el, icon, inShownPlace, named, post, refreshNow, say, whileBusy } from "./common.js";
import { closeSheet, openedSheet, openSheet } from "./sheet.js";

// FIRST_WORKFLOW_NAME in pocketmagpie/state.py: change both together.
const FIRST_NAME = "First workflow";
const NAME_LENGTH = 40;

export const videoTitle = ({ name, count: videos }) => (videos === 1 && name === FIRST_NAME ? "Your video" : name);

export function showWorkflow(workflow) {
  const name = workflow?.count > 1 ? workflow.name : "";
  draw($("workflow"), name, () => [name && workflowButton(name)]);
}

const workflowButton = (name) =>
  el(
    "button",
    { id: "open-workflows", type: "button", className: "plain", onclick: () => openWorkflows(), ariaLabel: `Workflow: ${name}`, title: name },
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

const row = (workflow) =>
  el(
    "li",
    {},
    el(
      "button",
      { id: `workflow-${workflow.id}`, type: "button", ariaCurrent: workflow.current ? "true" : null, onclick: () => (workflow.current ? closeSheet() : switchTo(workflow)) },
      el("span", {}, el("b", {}, workflow.name), el("small", {}, about(workflow))),
    ),
  );

const NOTE = "workflow-note";

async function changeWorkflow(path, change) {
  if (document.body.inert) return;
  const changed = await askAndWait(path, inShownPlace(change));
  if (changed?.note) sessionStorage.setItem(NOTE, changed.note);
  return changed;
}

export function sayWorkflowNote() {
  say(sessionStorage.getItem(NOTE) ?? "");
  sessionStorage.removeItem(NOTE);
}

export async function openVideo(workflow, hash) {
  if (!(await changeWorkflow("/api/workflows/switch", { name: workflow.name }))) return false;
  location.hash = hash;
  refreshNow();
  return true;
}

async function switchTo(workflow) {
  if (!(await openVideo(workflow, location.hash)) && openedSheet() === "workflows") openWorkflows();
}

export function renameVideo(workflow) {
  const typed = videoTitle(workflow) === workflow.name ? workflow.name : "";
  const name = el("input", { id: "video-name", value: typed, maxLength: NAME_LENGTH, placeholder: "Like “By the sea”", ariaLabel: "Name of the video", autocomplete: "off", autofocus: true, required: true });
  const save = el("button", { className: "go" }, "Save");
  const onsubmit = (event) => {
    event.preventDefault();
    whileBusy([save], async () => {
      if (!(await post("/api/workflows/rename", { name: workflow.name, to: name.value }))) return;
      closeSheet();
      window.dispatchEvent(new Event("pmag:renamed"));
      refreshNow();
    });
  };
  openSheet("rename", "What should we call it?", workflow.name, () => [el("form", { className: "say", onsubmit }, name, save)]);
}

async function start(nameBox, copy) {
  say("Starting the new workflow.");
  if (!(await changeWorkflow("/api/workflows/new", { name: nameBox.value, copy }))) return nameBox.focus();
  location.hash = "#home";
  refreshNow();
}

export async function openWorkflows({ copy: copied = false } = {}) {
  const found = await ask("/api/workflows");
  if (!found) return;
  const name = el("input", { id: "new-workflow", placeholder: "Like “Grand and scenic”", ariaLabel: "Name of the new workflow", autocomplete: "off", required: true });
  const copy = el("input", { type: "checkbox", checked: copied });
  const onsubmit = (event) => {
    event.preventDefault();
    start(name, copy.checked);
  };
  openSheet("workflows", "Workflows", found.workflows, () => [
    el("p", {}, "Each workflow is a video of its own from the same clips, with its own inspo, song, ideas and drafts."),
    el("ul", { className: "list workflows" }, ...found.workflows.map(row)),
    el(
      "form",
      { className: "more", onsubmit },
      el("h3", {}, "Make another video"),
      el("div", { className: "say" }, name, el("button", { className: "go" }, "Start")),
      el("label", { className: "check-row" }, copy, "Begin with a copy of the one you’re on"),
    ),
    el("p", { className: "soft small" }, "To remove a workflow, ask Claude."),
  ]);
}
