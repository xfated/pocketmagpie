import { $, askAndWait, draw, el, openRecent, say } from "./common.js";

let others = [];
let after = () => {};

export function remember({ folder, recent }, reopen) {
  after = reopen;
  others = recent.filter((path) => path !== folder);
  if (others.length) $("choose").setAttribute("popovertarget", "folders");
  else $("choose").removeAttribute("popovertarget");
  draw($("folders"), others, () => [
    ...others.map((path) => el("button", { title: path, onclick: () => openRecent(path) }, path.split("/").pop())),
    el("button", { className: "another", onclick: another }, "Another folder…"),
  ]);
}

async function another() {
  $("folders").hidePopover?.();
  say("Choose a folder in the dialog.");
  if (await askAndWait("/api/folder/choose", {})) after();
}

$("choose").addEventListener("click", () => {
  if (!others.length) another();
});
